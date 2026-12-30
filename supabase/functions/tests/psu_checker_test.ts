// Offline tests for the Edge Function psu-checker. The first groups run the SAME cases the Python reader made
// (code/tests/fixtures/psu_cases.json, by code/tests/fixtures/make_psu_cases.py), so the port must give exactly
// the rows the Python reader stores. Saved pages and PDFs (downloads/psu_fixtures, downloads/psu) exist only on
// King's PC; tests that need them are skipped elsewhere. Run from the project folder:
//   $env:DENO_DIR="downloads\deno_cache"; downloads\deno\deno.exe test --allow-read --allow-env supabase\functions\tests
import assert from "node:assert/strict";
import {
  checkCompany,
  CPU_BUDGET_MS,
  CPU_CEILING_MS,
  CPU_FACTOR,
  handleRequest,
  makePsuDeps,
  PDF_LIMIT_MS,
  type RunState,
  runChecker,
} from "../psu-checker/checker.ts";
import { type CheckerDb, type Company, inList, RestDb } from "../psu-checker/db.ts";
import { type Clock, download, isPublicAddress, MAX_BYTES } from "../psu-checker/download.ts";
import { HeavyPdfError, HttpError, OutOfTimeError } from "../psu-checker/errors.ts";
import { HtmlParser, unescape } from "../psu-checker/html_parser.ts";
import { HEAVY_PDF_BYTES, pdfText } from "../psu-checker/pdf_text.ts";
import {
  type Job,
  NO_NOTICES,
  NOTHING_FOUND,
  type NoticeText,
  type PsuDeps,
  readNotice,
  SCANNED,
  type StoredNotice,
} from "../psu-checker/psu.ts";
import { readPage } from "../psu-checker/psu_lists.ts";
import { findAdvertPdf, findNotices, isOld, pageText } from "../psu-checker/psu_page.ts";
import { hasPassed, readLastDate, summarise } from "../psu-checker/psu_rules.ts";
import { findAll, py } from "../psu-checker/pyre.ts";
import { hostname, port, unquote, urljoin, urlsplit } from "../psu-checker/urls.ts";

const root = new URL("../../../", import.meta.url);
const CASES = JSON.parse(await Deno.readTextFile(new URL("code/tests/fixtures/psu_cases.json", root)));
const FIXTURES = new URL("downloads/psu_fixtures/", root);
const PSU_PDFS = new URL("downloads/psu/", root);
const NOW = new Date(CASES.now);

async function exists(url: URL): Promise<boolean> {
  try {
    await Deno.stat(url);
    return true;
  } catch {
    return false;
  }
}
const HAVE_PAGES = await exists(new URL("index.json", FIXTURES));
const HAVE_PDFS = await exists(PSU_PDFS);
const decode = (bytes: Uint8Array) => new TextDecoder("utf-8", { ignoreBOM: true }).decode(bytes);

async function sha256(text: string): Promise<string> {
  const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text));
  return [...new Uint8Array(digest)].map((b) => b.toString(16).padStart(2, "0")).join("");
}

/** add_details' details for a PDF notice whose text is `text`. */
function detailsOf(text: string): string {
  return [summarise(text), text === "" ? SCANNED : ""].filter(Boolean).join(" | ") || NOTHING_FOUND;
}

// ---- Python's html.parser, html.unescape, urllib.parse --------------------------------------------------------
Deno.test("html parser: the same events and leftover text as Python's HTMLParser (442 cases)", () => {
  for (const c of CASES.parser) {
    const events: unknown[] = [];
    const parser = new HtmlParser({
      starttag: (t, a) => events.push(["S", t, a]),
      startendtag: (t, a) => events.push(["SE", t, a]),
      endtag: (t) => events.push(["E", t]),
      data: (d) => events.push(["D", d]),
    });
    parser.feed(c.html);
    assert.deepEqual(events, c.events, JSON.stringify(c.html));
    assert.equal(parser.pending, c.rest, JSON.stringify(c.html));
  }
  for (const [text, expected] of CASES.unescape) assert.equal(unescape(text), expected);
});

Deno.test("urls: urljoin, urlsplit, hostname, port and unquote like Python", () => {
  for (const c of CASES.urls) {
    let joined: string;
    try {
      joined = urljoin(c.base, c.href);
    } catch {
      joined = "error";
    }
    const name = JSON.stringify([c.base, c.href]);
    assert.equal(joined, c.join, name);
    if (joined === "error") continue;
    const s = urlsplit(joined);
    assert.deepEqual([s.scheme, s.netloc, s.path, s.query, s.fragment], c.split, name);
    assert.equal(hostname(s), c.hostname, name);
    let p: unknown;
    try {
      p = port(s);
    } catch {
      p = "error";
    }
    assert.equal(p, c.port, name);
  }
  for (const [text, expected] of CASES.unquote) assert.equal(unquote(text), expected);
});

// ---- rules and pages ------------------------------------------------------------------------------------------
Deno.test("rules: last date and summary like psu_rules.py", () => {
  for (const c of CASES.rules) {
    assert.equal(readLastDate(c.text), c.last_date, c.text);
    assert.equal(summarise(c.text), c.summary, c.text);
    assert.equal(summarise(c.text, "2026-12-10"), c.summary_with_date, c.text);
  }
});

Deno.test("pyre: ASCII, Hindi and other texts use other versions of a pattern, with the matches Python gives", () => {
  const all = Array.from({ length: 0x3000 }, (_, i) => String.fromCharCode(i));
  for (const [pattern, unicode] of [["\\w", /[\p{L}\p{N}_]/u], ["\\d", /\p{Nd}/u], ["\\W", /[^\p{L}\p{N}_]/u], ["\\D", /\P{Nd}/u],
    ["[\\w]", /[\p{L}\p{N}_]/u], ["[\\d]", /\p{Nd}/u]] as [string, RegExp][]) {
    const re = py(pattern);
    for (const ch of all) assert.equal(re.test(ch), unicode.test(ch), `${pattern} ${ch.charCodeAt(0).toString(16)}`);
  }
  // the same words among ASCII, Hindi and other neighbours: re.findall(r"\bposts?\b", text)
  const word = py(String.raw`\bposts?\b`, "ig");
  for (const [text, count] of [["posts, Post", 2], ["postal", 0], ["पद posts", 1], ["पदposts", 0], ["posts\u093e", 1], ["éposts", 0],
    ["é posts é", 1], ["posts – ₹ posts", 2]] as [string, number][]) assert.equal(findAll(word, text).length, count, text);
  // a match among other letters is cut out of the real text, also its groups; digits keep their value
  const [date] = findAll(py(String.raw`(\w+) (\d+)/(x)?`, "g"), "क âé ௧2/ b");
  assert.deepEqual([...date], ["âé ௧2/", "âé", "௧2", undefined]);
  assert.equal(date.index, 2);
  assert.equal("é posts, ô post".replace(word, "x"), "é x, ô x");
  assert.equal(findAll(word, "\u{10400} post\u017f \u212a").length, 1); // as Python: the long s is an s when the case is ignored
  assert.equal("a posts b पद post".replace(word, "x"), "a x b पद x"); // replace() goes through the same versions
});

Deno.test("page snippets: notices, advertisement PDF and page text like psu_page.py and psu_lists.py", () => {
  for (const c of CASES.snippets) {
    const name = c.html.slice(0, 80);
    assert.deepEqual(readPage(c.html, c.url, c.filter, NOW), [c.notices, c.readable], `${c.filter} ${name}`);
    assert.equal(findAdvertPdf(c.html, c.url), c.advert_pdf, name);
    assert.equal(pageText(c.html), c.page_text, name);
  }
});

Deno.test("old notices: the same answers as is_old in psu_page.py; a list that is not JSON fails", () => {
  for (const c of CASES.old) {
    assert.equal(isOld(c.title, c.around, new Date(c.now), c.last_date), c.old, JSON.stringify(c));
  }
  assert.throws(() => readPage("<html>", CASES.page, "json:title=t", NOW), /not JSON/);
});

Deno.test({
  name: "saved pages of step 25 with their hints: the same notices as Python",
  ignore: !(await exists(new URL("step25/index.json", FIXTURES))),
  fn: async () => {
    for (const c of CASES.hint_pages) {
      const html = decode(await Deno.readFile(new URL(c.file, FIXTURES)));
      assert.deepEqual(readPage(html, c.url, c.filter, new Date(c.now)), [c.notices, c.readable], c.name);
    }
  },
});

Deno.test({
  name: "saved PSU pages (15 real sites): the same notices and page text as Python",
  ignore: !HAVE_PAGES,
  fn: async () => {
    for (const c of CASES.pages) {
      const html = decode(await Deno.readFile(new URL(c.file, FIXTURES)));
      const started = performance.now();
      assert.deepEqual(findNotices(html, c.url, null, NOW), c.notices, c.name);
      const ms = performance.now() - started;
      assert.equal(await sha256(pageText(html)), c.page_text_sha256, c.name);
      console.log(`  ${c.name}: ${c.notices.length} notices, ${Math.round(ms)} ms`);
    }
  },
});

Deno.test({
  name: "saved PSU pages: no id the reader before step 25 did not give, on several days",
  ignore: !HAVE_PAGES,
  fn: async () => {
    const old = JSON.parse(await Deno.readTextFile(new URL("code/tests/fixtures/psu_old_ids.json", root))).pages;
    assert.equal(Object.keys(old).length, 15);
    for (const name of Object.keys(old)) {
      const html = decode(await Deno.readFile(new URL(old[name].file, FIXTURES)));
      for (const [day, ids] of Object.entries(old[name].ids as Record<string, string[]>)) {
        // NTPC: adverts of its second list have their number as id since 30 Dec 2026; the ones that passed never alert
        const now = findNotices(html, old[name].url, null, new Date(day))
          .filter((n) => !(name === "NTPC" && hasPassed(n.last_date, new Date(day)))).map((n) => n.external_id);
        assert.deepEqual(now.filter((id) => !ids.includes(id)), [], `${name} ${day}`);
      }
    }
  },
});

Deno.test({
  name: "PDF rules on pypdf's text (what King's PC reads): the same last date and details",
  ignore: !(await exists(new URL("pypdf_texts.json", FIXTURES))),
  fn: async () => {
    const texts = JSON.parse(await Deno.readTextFile(new URL("pypdf_texts.json", FIXTURES)));
    for (const c of CASES.pdfs) {
      const text = texts[c.file];
      assert.equal(await sha256(text), c.rules_text_sha256, c.file);
      assert.equal(readLastDate(text), c.last_date, c.file);
      assert.equal(detailsOf(text), c.details, c.file);
    }
  },
});

Deno.test({
  name: "PDFs read with pdf.js: the same facts as pypdf except the listed differences; time per PDF",
  ignore: !HAVE_PDFS,
  fn: async () => {
    const times: [number, string, number][] = [];
    let same = 0;
    let heavy = 0;
    for (const c of CASES.pdfs) {
      const bytes = await Deno.readFile(new URL(c.file, PSU_PDFS));
      const size = bytes.length; // pdf.js takes over (empties) the buffer
      if (size > HEAVY_PDF_BYTES) { // the Edge never opens these: the PC reads them
        heavy++;
        continue;
      }
      const started = performance.now();
      const text = await pdfText(bytes, 60_000);
      times.push([performance.now() - started, c.file, size]);
      const expected = c.pdfjs ?? c;
      assert.equal(readLastDate(text), expected.last_date, c.file);
      assert.equal(detailsOf(text), expected.details, c.file);
      if (!c.pdfjs) same++;
    }
    times.sort((a, b) => b[0] - a[0]);
    const total = times.reduce((sum, t) => sum + t[0], 0);
    console.log(`  ${same} of ${CASES.pdfs.length} PDFs give the same facts, ${heavy} are only for the PC; ${Math.round(total)} ms for all`);
    for (const [ms, file, size] of times.slice(0, 5)) {
      console.log(`  slowest: ${Math.round(ms)} ms  ${(size / 1e6).toFixed(1)} MB  ${file}`);
    }
  },
});

Deno.test({
  name: "notice pages end to end (page, then its advertisement PDF): like psu.read_notice",
  ignore: !HAVE_PAGES || !HAVE_PDFS,
  fn: async () => {
    const differences = Object.fromEntries(
      CASES.pdfs.filter((p: { pdfjs?: unknown }) => p.pdfjs).map((p: { file: string; pdfjs: unknown }) => [p.file, p.pdfjs]),
    );
    for (const c of CASES.notice_pages) {
      const deps = testDeps({
        download: async (url) => {
          if (url === c.url) return [c.final_url, await Deno.readFile(new URL(`notice_pages/${c.file}`, FIXTURES))];
          if (url === c.advert_pdf && c.pdf_file) return [url, await Deno.readFile(new URL(c.pdf_file, PSU_PDFS))];
          throw new Error(`not saved: ${url}`);
        },
        pdfText: (bytes) => pdfText(bytes, 60_000),
      });
      const [text, lastDate, scanned] = await readNotice(c.url, deps);
      const diff = c.pdf_file ? differences[c.pdf_file] : undefined;
      assert.equal(scanned, c.result.scanned, c.url);
      assert.equal(text !== null, c.result.has_text, c.url);
      if (diff) { // pdf.js reads this advertisement differently (listed in make_psu_cases.py)
        assert.equal(lastDate, c.result.last_date ?? diff.last_date, c.url);
        assert.equal(summarise(text ?? ""), diff.details, c.url);
      } else {
        assert.equal(lastDate, c.result.last_date, c.url);
        assert.equal(summarise(text ?? ""), c.result.summary, c.url);
      }
    }
  },
});

// ---- whole checks: the Python scenarios ------------------------------------------------------------------------
interface Row {
  title: string;
  url: string;
  details: string | null;
  last_date: string | null;
  is_open: boolean;
}

/** In-memory database like the Python generator's Repo, recording what the checker does. */
class FakeDb implements CheckerDb {
  rows = new Map<string, Row>();
  waiting = new Set<string>();
  queue: Company[] = [];
  calls: string[] = [];
  alerted: string[][] = [];
  failOn = "";

  constructor(public company: Company = { id: "c", name: "c", ats_slug: CASES.page, fetch_filter: null,
    last_checked_at: null }) {}

  secretOk(secret: string) {
    return Promise.resolve(secret === "s".repeat(40));
  }
  nextCompany(_minAgeMinutes: number) {
    this.calls.push("next");
    return Promise.resolve(this.queue.shift() ?? null);
  }
  getNotices(_companyId: string) {
    const stored = new Map<string, StoredNotice>();
    for (const [id, r] of this.rows) stored.set(id, { is_open: r.is_open, details: r.details, last_date: r.last_date });
    return Promise.resolve(stored);
  }
  saveNotices(companyId: string, jobs: Job[], alert: boolean) {
    if (jobs.length === 0) return Promise.resolve();
    this.calls.push(`save ${companyId} ${alert ? "alert" : "quiet"} ${jobs.map((j) => j.external_id).join(",")}`);
    for (const job of jobs) {
      this.rows.set(job.external_id, { title: job.title, url: job.url, details: job.details, last_date: job.last_date,
        is_open: true });
      if (alert) this.waiting.add(job.external_id);
    }
    if (alert) this.alerted.push(jobs.map((j) => j.external_id));
    return Promise.resolve();
  }
  markClosed(_companyId: string, ids: Iterable<string>) {
    for (const id of ids) this.rows.get(id)!.is_open = false;
    return Promise.resolve();
  }
  markChecked(companyId: string, edgeChecked: boolean) {
    if (this.failOn === "markChecked") return Promise.reject(new Error("database down"));
    this.calls.push(`checked ${companyId} ${edgeChecked ? "edge" : "not-edge"}`);
    if (companyId === this.company.id) this.company.last_checked_at = "now";
    return Promise.resolve();
  }
  freeCompany(companyId: string) {
    this.calls.push(`free ${companyId}`);
    return Promise.resolve();
  }
}

function testDeps(overrides: Partial<PsuDeps> = {}): PsuDeps & { logs: string[] } {
  const logs: string[] = [];
  return {
    download: () => Promise.reject(new Error("no download in this test")),
    pdfText: () => Promise.reject(new Error("no PDF in this test")),
    sleep: () => Promise.resolve(),
    log: (m) => logs.push(m),
    mayOpen: () => true,
    work: (task) => task(),
    now: NOW,
    logs,
    ...overrides,
  };
}

Deno.test("scenarios: whole checks give the same rows, alerts and opened notices as Python", async () => {
  for (const scenario of CASES.scenarios) {
    const db = new FakeDb({ id: "c", name: "c", ats_slug: CASES.page, fetch_filter: scenario.filter, last_checked_at: null });
    for (const [n, step] of scenario.steps.entries()) {
      const name = `${scenario.name}, step ${n + 1}`;
      const jobs: Job[] = step.fetched.map(([id, lastDate, url, details, dated]: (string | null)[]) => ({
        external_id: id, title: `Notice ${id}`, location: "", url: url ?? `https://psu.test/${id}.pdf`, posted_at: null,
        details, last_date: lastDate, dated, unverified: id === NO_NOTICES,
      }));
      const reads = [...(step.reads ?? [])];
      let opened = 0;
      const deps = testDeps({
        readNotice: () => {
          opened++;
          const read = reads.shift();
          if (read === undefined) return Promise.reject(new Error("no more reads")); // Python: StopIteration
          if (read === "error") return Promise.reject(new Error("down"));
          return Promise.resolve(read as NoticeText);
        },
      });
      db.alerted = [];
      const report = await checkCompany(db.company, db, deps, step.now ? new Date(step.now) : NOW,
        () => Promise.resolve(jobs));
      const expect = step.expect;
      assert.deepEqual(db.alerted.flat(), expect.notified, name);
      assert.equal(opened, expect.opened, name);
      assert.equal(report.status === "suspicious_empty", expect.suspicious, name);
      assert.deepEqual(Object.fromEntries([...db.rows].sort()), expect.rows, name);
      assert.deepEqual([...db.waiting].sort(), expect.waiting, name);
      assert.equal(db.company.last_checked_at === "now", expect.checked, name);
    }
  }
});

// ---- the Edge-only rules: budgets, deferral, heavy PDFs ---------------------------------------------------------
const PAGE_HTML = new TextEncoder().encode(CASES.snippets[0].html); // a table with one notice and its PDFs

function company(id: string, lastChecked: string | null = "2026-12-01T00:00:00+00:00"): Company {
  return { id, name: `PSU ${id}`, ats_slug: CASES.page, fetch_filter: null, last_checked_at: lastChecked };
}

function manyNotices(count: number): Uint8Array {
  const items = Array.from({ length: count }, (_, i) =>
    `<li><a href="n${i}.pdf">Recruitment of Engineers notice ${i}</a></li>`).join("");
  return new TextEncoder().encode(`<ul>${items}</ul>`);
}

const fakeClock = (): Clock & { t: number } => {
  const clock = {
    t: 0,
    now: () => clock.t,
    sleep: (ms: number) => {
      clock.t += ms;
      return Promise.resolve();
    },
  };
  return clock;
};

Deno.test("checker: a full check is marked as checked by the Edge; new notices wait in the alert queue", async () => {
  const db = new FakeDb(company("a"));
  db.rows.set("old", { title: "Old", url: "u", details: "x", last_date: null, is_open: true });
  const deps = testDeps({
    download: () => Promise.resolve([CASES.page, PAGE_HTML]),
    readNotice: () => Promise.resolve(["Diploma", "2026-12-20", false]),
  });
  const report = await checkCompany(db.company, db, deps, NOW);
  assert.equal(report.status, "checked");
  assert.equal(report.closed, 1); // "old" left the page
  assert.equal(db.rows.get("old")!.is_open, false);
  assert.equal(report.new_jobs, 1);
  assert.ok(!("old_news" in report));
  assert.deepEqual(db.calls.filter((c) => c.startsWith("checked")), ["checked a edge"]);
  const [id] = [...db.waiting];
  // the page's own date (13-Dec-2026) wins over the document's, as in Python
  assert.equal(db.rows.get(id)!.details, "Last date to apply: 13 Dec 2026 | Qualification mentioned: Diploma");
});

Deno.test("checker: the first check stores without alerts", async () => {
  const db = new FakeDb(company("a", null));
  const deps = testDeps({
    download: () => Promise.resolve([CASES.page, PAGE_HTML]),
    readNotice: () => Promise.resolve([null, null, false]),
  });
  await checkCompany(db.company, db, deps, NOW);
  assert.equal(db.waiting.size, 0);
  assert.equal(db.rows.size, 1);
  assert.ok(db.calls.some((c) => c.startsWith("save a quiet")));
});

Deno.test("checker: new notices with no time to open them are NOT stored and the company is freed", async () => {
  const db = new FakeDb(company("a"));
  db.rows.set("known", { title: "Known", url: "u", details: "x", last_date: null, is_open: true }); // else: an old list
  let allowed = 2;
  const deps = testDeps({
    download: () => Promise.resolve([CASES.page, manyNotices(5)]),
    readNotice: () => Promise.resolve(["Diploma", null, false]),
    mayOpen: () => allowed-- > 0,
  });
  const report = await checkCompany(db.company, db, deps, NOW);
  assert.equal(report.status, "partial");
  assert.equal(report.deferred, 3);
  assert.equal(db.rows.size, 3); // the known one and the two opened ones
  assert.ok(db.calls.includes("free a"));
  assert.ok(!db.calls.some((c) => c.startsWith("checked")), "not marked as checked");
  // the next call finds the other three as new and stores them
  allowed = 10;
  const next = await checkCompany(db.company, db, deps, NOW);
  assert.equal(next.status, "checked");
  assert.equal(db.rows.size, 6);
  assert.equal(db.waiting.size, 5);
});

Deno.test("checker: a whole old list where none was open before is stored at once, also without time; never announced", async () => {
  for (const problem of ["no time", "too heavy", "stopped by the deadline"]) {
    const db = new FakeDb(company("a")); // checked before, never a notice stored
    let allowed = problem === "no time" ? 1 : 10;
    let bad = problem !== "no time";
    const logs: string[] = [];
    const deps = testDeps({
      log: (message) => logs.push(message),
      download: () => Promise.resolve([CASES.page, manyNotices(5)]),
      readNotice: () => {
        if (!bad) return Promise.resolve(["Diploma", null, false]);
        return Promise.reject(problem === "too heavy" ? new HeavyPdfError("x") : new OutOfTimeError("x"));
      },
      mayOpen: () => allowed-- > 0,
    });
    const report = await checkCompany(db.company, db, deps, NOW);
    assert.equal(report.status, problem === "too heavy" ? "heavy" : "checked", problem);
    assert.equal(db.rows.size, 5, problem);
    assert.equal(report.old_news, 5, problem);
    assert.ok(logs.includes(`5 notices stored quietly as old news (${db.company.name})`), problem);
    allowed = 100;
    bad = false;
    await checkCompany(db.company, db, deps, NOW);
    await checkCompany(db.company, db, deps, NOW);
    assert.equal(db.waiting.size, 0, problem);
    assert.ok([...db.rows.values()].every((row) => row.details?.includes("Diploma")), "the details are filled in later");
  }
});

Deno.test("checker: a PDF too heavy for the Edge leaves the details to the PC (not marked as Edge-checked)", async () => {
  const db = new FakeDb(company("a"));
  const deps = testDeps({
    download: () => Promise.resolve([CASES.page, PAGE_HTML]),
    readNotice: () => Promise.reject(new HeavyPdfError("too heavy")),
  });
  const report = await checkCompany(db.company, db, deps, NOW);
  assert.equal(report.status, "heavy");
  assert.deepEqual(db.calls.filter((c) => c.startsWith("checked")), ["checked a not-edge"]);
  const [row] = [...db.rows.values()];
  assert.ok(!row.details || !row.details.includes(NOTHING_FOUND), "never NOTHING_FOUND: the PC opens it again");
  assert.equal(db.waiting.size, 1, "still announced");
  // a later Edge call (the PC has not filled it in yet) does not give up on it either
  const again = await checkCompany(db.company, db, deps, NOW);
  assert.equal(again.status, "heavy");
  assert.ok(![...db.rows.values()][0].details?.includes(NOTHING_FOUND));
});

Deno.test("readNotice: a heavy advertisement PDF behind a notice page is not summarised from the page alone", async () => {
  const page = new TextEncoder().encode(
    '<html><p>Last date 20.12.2026</p><a href="advt.pdf">Detailed Advertisement</a></html>');
  const deps = testDeps({
    download: (url) => Promise.resolve([url, url.endsWith(".pdf") ? new TextEncoder().encode("%PDF-1.4") : page]),
    pdfText: () => Promise.reject(new HeavyPdfError("too heavy")),
  });
  await assert.rejects(readNotice("https://psu.test/notice.html", deps), HeavyPdfError);
  // an ordinary unreadable PDF: the page is kept, as in Python
  const broken = testDeps({ ...deps, pdfText: () => Promise.reject(new Error("broken")) });
  const [text, lastDate] = await readNotice("https://psu.test/notice.html", broken);
  assert.ok(text?.includes("Last date"));
  assert.equal(lastDate, "2026-12-20");
});

Deno.test("runChecker: BEL (certificate refused) fails, is not marked, the next company is checked", async () => {
  const db = new FakeDb();
  const bel = { ...company("bel"), ats_slug: "https://bel-india.in/job-notifications/" };
  db.queue = [bel, company("ok")];
  const summary = await runChecker(db, fakeClock(), () =>
    testDeps({
      download: (url) => url.includes("bel-india") ? Promise.reject(new TypeError("invalid peer certificate")) :
        Promise.resolve([CASES.page, PAGE_HTML]),
      readNotice: () => Promise.resolve(["Diploma", null, false]),
    }));
  assert.deepEqual(summary.companies.map((c) => c.status), ["failed", "checked"]);
  assert.match(summary.companies[0].error ?? "", /invalid peer/);
  assert.ok(!db.calls.includes("checked bel edge") && !db.calls.includes("free bel"));
  assert.deepEqual([summary.checked, summary.failed], [1, 1]);
});

Deno.test("runChecker: no new company once the computing budget for starting one is used", async () => {
  const db = new FakeDb();
  db.queue = [company("a"), company("b"), company("c")];
  const summary = await runChecker(db, fakeClock(), (state: RunState) =>
    testDeps({
      download: () => Promise.resolve([CASES.page, manyNotices(1)]),
      readNotice: () => Promise.resolve(["Diploma", null, false]),
      work: (task) => {
        state.cpu.used += 500; // every piece of parsing "costs" 500 ms here
        return task();
      },
    }));
  assert.equal(summary.companies.length, 1);
  assert.ok(summary.cpu_ms >= 900);
  assert.equal(db.queue.length, 2, "the others stay due for the next call");
});

Deno.test("runChecker: no new company after the start limit; a page cut off by the deadline frees the company", async () => {
  const db = new FakeDb();
  db.queue = [company("a"), company("b")];
  const clock = fakeClock();
  const summary = await runChecker(db, clock, () =>
    testDeps({
      download: () => {
        clock.t += 95_000;
        return Promise.reject(new OutOfTimeError());
      },
    }));
  assert.deepEqual(summary.companies.map((c) => c.status), ["out_of_time"]);
  assert.ok(db.calls.includes("free a"));
  assert.equal(summary.failed, 0);
});

Deno.test("runChecker: stops when nothing is due; database errors count as a failed company", async () => {
  const db = new FakeDb();
  db.queue = [company("a")];
  db.failOn = "markChecked";
  const summary = await runChecker(db, fakeClock(), () =>
    testDeps({ download: () => Promise.resolve([CASES.page, PAGE_HTML]), readNotice: () => Promise.resolve(["x", null, false]) }));
  assert.deepEqual(summary.companies.map((c) => c.status), ["failed"]);
  assert.equal(db.calls.filter((c) => c === "next").length, 2);
});

Deno.test("makePsuDeps: CPU meter, PDF limits and when a notice may be opened", async () => {
  const clock = fakeClock();
  let cpuClock = 0;
  const state: RunState = { deadline: 90_000, cpu: { used: 0, opened: 0, now: () => cpuClock } };
  const calls: number[] = [];
  const deps = makePsuDeps(state, () => Promise.reject(new Error("no network")), clock, () => {}, (_bytes, limit) => {
    calls.push(limit);
    cpuClock += 100;
    return Promise.resolve("text");
  });
  assert.equal(deps.work(() => {
    cpuClock += 50;
    return 7;
  }), 7);
  assert.equal(state.cpu.used, 50 * CPU_FACTOR); // measured time x CPU_FACTOR (a careful CPU estimate)
  assert.equal(await deps.pdfText(new Uint8Array()), "text");
  assert.deepEqual(calls, [PDF_LIMIT_MS / CPU_FACTOR]); // pdfText itself counts wall time
  assert.equal(state.cpu.used, 150 * CPU_FACTOR);
  assert.equal(deps.mayOpen(), true);
  state.cpu.used = CPU_BUDGET_MS - 100; // too little left for another notice...
  assert.equal(deps.mayOpen(), false);
  state.cpu.opened = 0; // ...but the first notice of a call is always opened, so a backlog moves on
  assert.equal(deps.mayOpen(), true);
  // the first notice of a call gets what is left below the ceiling when the page used much of the budget
  calls.length = 0;
  await deps.pdfText(new Uint8Array());
  assert.deepEqual(calls, [(CPU_CEILING_MS - (CPU_BUDGET_MS - 100)) / CPU_FACTOR]);
  // later ones: the PDF limit shrinks to what is left; hitting THAT limit means "no time", not "too heavy"
  state.cpu.opened = 2;
  state.cpu.used = CPU_BUDGET_MS - 300;
  const capped = makePsuDeps(state, fetch, clock, () => {}, (_b, limit) => {
    calls.push(limit);
    return Promise.reject(new HeavyPdfError("slow"));
  });
  calls.length = 0;
  await assert.rejects(capped.pdfText(new Uint8Array()), OutOfTimeError);
  assert.deepEqual(calls, [300 / CPU_FACTOR]);
  state.cpu.used = 0;
  await assert.rejects(capped.pdfText(new Uint8Array()), HeavyPdfError);
  state.cpu.used = CPU_BUDGET_MS - 10;
  await assert.rejects(deps.pdfText(new Uint8Array()), OutOfTimeError);
  clock.t = 88_000; // too close to the deadline for another download
  state.cpu.used = 0;
  assert.equal(deps.mayOpen(), false);
});

Deno.test("makePsuDeps: after other companies the first notice of a call stays below the ceiling or is put off", async () => {
  const state: RunState = { deadline: 90_000, companies: 3, cpu: { used: CPU_CEILING_MS - 400, opened: 0, now: () => 0 } };
  const limits: number[] = [];
  const deps = makePsuDeps(state, fetch, fakeClock(), () => {}, (_b, limit) => {
    limits.push(limit);
    return Promise.reject(new HeavyPdfError("slow"));
  });
  assert.equal(deps.mayOpen(), false); // 400 ms are not enough: the notice waits for the next call
  state.companies = 1;
  assert.equal(deps.mayOpen(), true); // there its company is the first, which always goes on
  state.companies = 2;
  state.cpu.used = CPU_CEILING_MS - 600;
  state.cpu.opened = 0;
  assert.equal(deps.mayOpen(), true);
  await assert.rejects(deps.pdfText(new Uint8Array()), OutOfTimeError); // too slow for 600 ms is not "heavy"
  assert.deepEqual(limits, [600 / CPU_FACTOR]);
  // the first company of a call: the same ceiling, but "heavy" (for the PC), or it would be put off again and again
  state.companies = 1;
  await assert.rejects(deps.pdfText(new Uint8Array()), HeavyPdfError);
  assert.deepEqual(limits, [600 / CPU_FACTOR, 600 / CPU_FACTOR]);
  state.cpu.used = CPU_CEILING_MS + 10; // nothing left at all: not even started
  await assert.rejects(deps.pdfText(new Uint8Array()), HeavyPdfError);
  state.companies = 2;
  await assert.rejects(deps.pdfText(new Uint8Array()), OutOfTimeError);
  assert.equal(limits.length, 2);
});

Deno.test("makePsuDeps: one second between requests to the same site, also from one company to the next", async () => {
  const clock = fakeClock();
  const seen: [string, number][] = [];
  const fetchFn = ((url: string | URL | Request) => {
    seen.push([new URL(String(url)).pathname, clock.t]);
    return Promise.resolve(new Response("x"));
  }) as typeof fetch;
  const deps = makePsuDeps({ deadline: 90_000, cpu: { used: 0, opened: 0, now: () => 0 } }, fetchFn, clock, () => {});
  await deps.download("https://93.184.216.34/a");
  await deps.download("https://93.184.216.34/b");
  await deps.download("https://93.184.216.35/c");
  assert.deepEqual(seen, [["/a", 0], ["/b", 1000], ["/c", 1000]]);
});

Deno.test("a call Supabase stops (546) at any moment loses no notice and announces none twice", async () => {
  // a date of these days: the first notices of a site that had none (undated, so many at once would be an old list)
  const pageHtml = new TextEncoder().encode(new TextDecoder().decode(manyNotices(4)).replaceAll("</li>", " dated 01.12.2026</li>"));
  const deps = testDeps({
    download: () => Promise.resolve([CASES.page, pageHtml]),
    readNotice: (url) => Promise.resolve(["Diploma", url.includes("n3") ? "2026-12-01" : null, false]), // n3 is closed
  });
  for (const first of [true, false]) {
    for (let stopAt = 0; stopAt < 5; stopAt++) {
      const db = new FakeDb(company("a", first ? null : "2026-12-01T00:00:00+00:00"));
      db.rows.set("gone", { title: "Gone", url: "u", details: "x", last_date: null, is_open: true });
      // The stopped call: from its stopAt-th database step on nothing happens any more.
      const stopped = Object.create(db) as FakeDb;
      let step = 0;
      for (const name of ["saveNotices", "markClosed", "markChecked"] as const) {
        // deno-lint-ignore no-explicit-any
        (stopped as any)[name] = (...args: any[]) => step++ < stopAt ? (db as any)[name](...args) : Promise.reject(new Error("stopped"));
      }
      await checkCompany(db.company, stopped, deps, NOW).catch(() => {});
      await checkCompany(db.company, db, deps, NOW); // the next call
      await checkCompany(db.company, db, deps, NOW);
      const name = `first check ${first}, stopped at step ${stopAt}`;
      assert.equal(db.rows.size, 5, name);
      assert.equal(db.rows.get("gone")!.is_open, false, name);
      const alerts = db.alerted.flat().map((id) => id.slice(-6)).sort();
      assert.deepEqual(alerts, first ? [] : ["n0.pdf", "n1.pdf", "n2.pdf"], name);
    }
  }
});

Deno.test("PDFs bigger than HEAVY_PDF_BYTES are never opened: heavy (for the PC), never put off", async () => {
  const big = new Uint8Array(HEAVY_PDF_BYTES + 1);
  await assert.rejects(pdfText(big, 60_000), HeavyPdfError); // before pdf.js reads anything
  let opened = 0;
  const state: RunState = { deadline: 90_000, cpu: { used: 0, opened: 1, now: () => 0 } };
  const deps = makePsuDeps(state, fetch, fakeClock(), () => {}, () => {
    opened++;
    return Promise.resolve("text");
  });
  await assert.rejects(deps.pdfText(big), HeavyPdfError); // first notice of the call
  state.cpu.opened = 3;
  state.cpu.used = CPU_BUDGET_MS - 100; // also when little budget is left: heavy, not "out of time"
  await assert.rejects(deps.pdfText(big), HeavyPdfError);
  assert.equal(opened, 0);
  assert.equal(await deps.pdfText(new Uint8Array(HEAVY_PDF_BYTES)), "text"); // exactly the limit still opens
  assert.ok(HEAVY_PDF_BYTES > 7_200_000, "the biggest saved notice (HPCL, 7.2 MB) still fits");
  // the whole check: the notice is stored and announced without details; the PC is left to read it
  const db = new FakeDb(company("a"));
  const page = new TextEncoder().encode('<ul><li><a href="big.pdf">Recruitment of Engineers 2026</a></li></ul>');
  const checkDeps = makePsuDeps({ deadline: 90_000, cpu: { used: 0, opened: 0, now: () => 0 } }, fetch, fakeClock(),
    () => {});
  const report = await checkCompany(db.company, db, {
    ...checkDeps,
    download: (url) => Promise.resolve([url, url.endsWith(".pdf") ? withPdfMark(big) : page]),
    now: NOW,
  }, NOW);
  assert.equal(report.status, "heavy");
  assert.deepEqual(db.calls.filter((c) => c.startsWith("checked")), ["checked a not-edge"]);
  assert.equal([...db.rows.values()][0].details, null);
});

function withPdfMark(bytes: Uint8Array): Uint8Array {
  bytes.set(new TextEncoder().encode("%PDF-1.4"));
  return bytes;
}

Deno.test({
  name: "pdfText: a PDF that takes longer than its limit is HeavyPdfError",
  ignore: !HAVE_PDFS,
  fn: async () => {
    const file = CASES.pdfs[0].file;
    let t = 0;
    await assert.rejects(pdfText(await Deno.readFile(new URL(file, PSU_PDFS)), 500, () => (t += 1000)), HeavyPdfError);
    await assert.rejects(pdfText(new TextEncoder().encode("%PDF-1.4 broken"), 1000));
  },
});

// ---- downloads ---------------------------------------------------------------------------------------------------
const publicResolver = (host: string) => Promise.resolve(host.startsWith("internal") ? ["10.0.0.5"] : ["93.184.216.34"]);

function fakeFetch(answers: (Response | Error)[], seen: string[] = []): typeof fetch {
  return ((input: string | URL | Request) => {
    seen.push(String(input));
    const answer = answers.shift();
    if (!answer) return Promise.reject(new Error("no more answers"));
    return answer instanceof Error ? Promise.reject(answer) : Promise.resolve(answer);
  }) as typeof fetch;
}

Deno.test("download: redirects are followed by hand and each address is checked", async () => {
  const seen: string[] = [];
  const clock = fakeClock();
  const [url, body] = await download("https://psu.test/a", {
    fetchFn: fakeFetch([new Response(null, { status: 302, headers: { Location: "/b?x=1" } }), new Response("hello")], seen),
    clock, deadline: 90_000, resolver: publicResolver,
  });
  assert.deepEqual(seen, ["https://psu.test/a", "https://psu.test/b?x=1"]);
  assert.equal(url, "https://psu.test/b?x=1");
  assert.equal(decode(body), "hello");
  await assert.rejects(download("https://psu.test/a", {
    fetchFn: fakeFetch([new Response(null, { status: 301, headers: { Location: "http://internal.test/x" } })]),
    clock, deadline: 90_000, resolver: publicResolver,
  }), /not a public address/);
  for (const bad of ["file:///etc/passwd", "http://127.0.0.1/", "http://localhost/x", "ftp://psu.test/x", "http://[::1]/"]) {
    await assert.rejects(download(bad, { fetchFn: fakeFetch([]), clock, deadline: 90_000, resolver: publicResolver }),
      /not a web link|not a public address/, bad);
  }
});

Deno.test("download: 429 is tried again politely, a long Retry-After gives up; errors and limits", async () => {
  const clock = fakeClock();
  const options = { clock, deadline: 90_000, resolver: publicResolver };
  const [, body] = await download("https://psu.test/a", {
    ...options, fetchFn: fakeFetch([new Response("", { status: 429, headers: { "Retry-After": "2" } }), new Response("ok")]),
  });
  assert.equal(decode(body), "ok");
  assert.equal(clock.t, 2000);
  await assert.rejects(download("https://psu.test/a", {
    ...options, fetchFn: fakeFetch([new Response("", { status: 429, headers: { "Retry-After": "60" } })]),
  }), (e) => e instanceof HttpError && e.status === 429);
  await assert.rejects(download("https://psu.test/a", { ...options, fetchFn: fakeFetch([new Response("", { status: 404 })]) }),
    HttpError);
  const big = new ReadableStream({
    pull(controller) {
      controller.enqueue(new Uint8Array(1024 * 1024));
    },
  });
  await assert.rejects(download("https://psu.test/a", { ...options, fetchFn: fakeFetch([new Response(big)]) }),
    /too big/);
  assert.ok(MAX_BYTES === 15 * 1024 * 1024);
  clock.t = 89_000; // the run's deadline is near: the notice is left for the next call
  await assert.rejects(download("https://psu.test/a", { ...options, fetchFn: fakeFetch([new Response("x")]) }),
    OutOfTimeError);
});

Deno.test("isPublicAddress: like Python's ipaddress is_global", () => {
  const cases: [string, boolean][] = [
    ["93.184.216.34", true], ["10.1.2.3", false], ["127.0.0.1", false], ["169.254.1.1", false], ["172.20.0.1", false],
    ["192.168.1.1", false], ["100.64.0.1", false], ["0.0.0.0", false], ["::1", false], ["fe80::1", false],
    ["fc00::1", false], ["2001:db8::1", false], ["::ffff:10.0.0.1", false], ["::ffff:8.8.8.8", true],
    ["2606:4700::1111", true], ["not an address", false],
  ];
  for (const [address, expected] of cases) assert.equal(isPublicAddress(address), expected, address);
});

// ---- database requests and the HTTP entry ------------------------------------------------------------------------
Deno.test("RestDb: the same columns as repository.save_jobs(with_details=True), paging, marks", async () => {
  const requests: { url: string; method: string; body: unknown; prefer: string | null }[] = [];
  const pages = [Array.from({ length: 1000 }, (_, i) => ({ external_id: `n${i}`, is_open: true, details: null,
    last_date: null })), [{ external_id: "last", is_open: false, details: "d", last_date: "2026-12-01" }]];
  const fetchFn = ((url: string, init: RequestInit) => {
    requests.push({ url, method: init.method ?? "GET", body: init.body ? JSON.parse(String(init.body)) : undefined,
      prefer: new Headers(init.headers).get("Prefer") });
    if (url.includes("rpc/psu_edge_next_company")) return Promise.resolve(Response.json([company("x")]));
    if (url.includes("rpc/psu_checker_secret_ok")) return Promise.resolve(Response.json(true));
    if (init.method === "GET") return Promise.resolve(Response.json(pages.shift()));
    return Promise.resolve(new Response(""));
  }) as typeof fetch;
  const db = new RestDb("https://db.test/", "sb_secret_x", fetchFn);
  const job = (id: string): Job => ({ external_id: id, title: "T", location: "", url: "u", posted_at: null,
    details: "", last_date: "" });
  await db.saveNotices("c1", [job("1"), job("1"), job("2")], true);
  await db.saveNotices("c1", [job("3")], false);
  await db.saveNotices("c1", [], false);
  const [alert, quiet] = requests.splice(0);
  assert.equal(alert.url, "https://db.test/rest/v1/jobs?on_conflict=company_id,external_id");
  assert.deepEqual(alert.body, [1, 2].map((n) => ({ company_id: "c1", external_id: String(n), title: "T", location: "",
    apply_url: "u", posted_at: null, is_open: true, details: null, last_date: null, notified_at: null })));
  assert.equal(alert.prefer, "resolution=merge-duplicates,return=minimal");
  assert.ok(!("notified_at" in (quiet.body as Record<string, unknown>[])[0]), "default now() = already announced");
  const notices = await db.getNotices("c1");
  assert.equal(notices.size, 1001);
  assert.deepEqual(notices.get("last"), { is_open: false, details: "d", last_date: "2026-12-01" });
  assert.match(requests[1].url, /offset=1000&limit=1000/);
  requests.length = 0;
  await db.markChecked("c1", true);
  await db.markChecked("c1", false);
  await db.freeCompany("c1");
  assert.deepEqual(Object.keys(requests[0].body as object).sort(), ["edge_checked_at", "last_checked_at"]);
  assert.deepEqual(Object.keys(requests[1].body as object), ["last_checked_at"]);
  assert.deepEqual(requests[2].body, { edge_tried_at: null });
  await db.markClosed("c1", Array.from({ length: 30 }, (_, i) => `https://psu.test/"${i}".pdf`));
  assert.equal(requests.filter((r) => r.method === "PATCH" && r.url.includes("jobs?")).length, 2); // 25 per request
  assert.equal((await db.nextCompany(25))?.id, "x");
  assert.equal(await db.secretOk("s"), true);
  assert.equal(inList(['a"b', "c\\d"]), '("a\\"b","c\\\\d")');
});

Deno.test("handleRequest: only POST with the timer's secret starts a run", async () => {
  const env = new Map([["SUPABASE_URL", "https://db.test"], ["SUPABASE_SERVICE_ROLE_KEY", "k"]]);
  const db = new FakeDb();
  const call = (init: RequestInit, environment = env) =>
    handleRequest(new Request("https://f.test/psu-checker", init), environment, () => db, fakeClock(), () => testDeps());
  assert.equal((await call({ method: "GET" })).status, 405);
  assert.equal((await call({ method: "POST", headers: { "x-checker-secret": "short" } })).status, 401);
  assert.equal((await call({ method: "POST", headers: { "x-checker-secret": "t".repeat(40) } })).status, 401);
  assert.equal((await call({ method: "POST", headers: { "x-checker-secret": "s".repeat(40) } }, new Map())).status, 500);
  const ok = await call({ method: "POST", headers: { "x-checker-secret": "s".repeat(40) } });
  assert.equal(ok.status, 200);
  const summary = await ok.json();
  assert.deepEqual(summary.companies, []); // nothing due
});

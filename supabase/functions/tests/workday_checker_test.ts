// Offline tests for the Edge Function workday-checker. The first group runs the SAME shared cases as the
// Python tests (code/tests/fixtures/workday_cases.json), so the port must decide exactly like fetchers.py.
// Run from the project folder (Deno is in downloads\deno, its cache in downloads\deno_cache):
//   $env:DENO_DIR="downloads\deno_cache"; downloads\deno\deno.exe test --allow-read supabase\functions\tests
import assert from "node:assert/strict";
import { compare } from "../workday-checker/detector.ts";
import {
  type CheckerDb,
  type Company,
  type CompanyEdgeFields,
  inList,
  type PassFinish,
  RestDb,
} from "../workday-checker/db.ts";
import { checkCompany, handleRequest, runChecker } from "../workday-checker/checker.ts";
import { type Clock, makeWorkdayDeps, type RunState } from "../workday-checker/http.ts";
import {
  cityFromPath,
  fetchWorkday,
  filterRecent,
  isIndianPlace,
  isManyPlaces,
  type Job,
  OutOfTimeError,
  RateLimitedError,
  type WorkdayDeps,
  workdayPostedAt,
} from "../workday-checker/workday.ts";

const CASES = JSON.parse(
  await Deno.readTextFile(new URL("../../../code/tests/fixtures/workday_cases.json", import.meta.url)),
);
const NOW = new Date();

function daysAgo(days: number | null): string | null {
  if (days === null) return null;
  const today = Date.UTC(NOW.getUTCFullYear(), NOW.getUTCMonth(), NOW.getUTCDate());
  return new Date(today - days * 86_400_000).toISOString().replace(".000Z", "+00:00");
}

interface FakeOptions {
  pages?: unknown[];
  details?: Record<string, { json?: unknown; fail?: boolean }>;
  siteApi?: string;
  maxDetails?: number;
  postError?: (call: number) => Error | null;
}

/** WorkdayDeps that answer from a list of pages and job pages, and record every call. */
function fakeDeps(options: FakeOptions) {
  const calls = { posts: [] as { url: string; payload: Record<string, unknown> }[], gets: [] as string[],
    headers: [] as Record<string, string>[], sleeps: [] as number[], logs: [] as string[] };
  const pages = [...(options.pages ?? [])];
  const deps: WorkdayDeps = {
    postJson: (url, payload) => {
      calls.posts.push({ url, payload: payload as Record<string, unknown> });
      const error = options.postError?.(calls.posts.length);
      if (error) return Promise.reject(error);
      if (pages.length === 0) return Promise.reject(new Error("no more pages"));
      return Promise.resolve(pages.shift());
    },
    getJson: (url, headers) => {
      const path = options.siteApi ? url.slice(options.siteApi.length) : url;
      calls.gets.push(path);
      calls.headers.push(headers);
      const answer = options.details?.[path];
      if (!answer || answer.fail) return Promise.reject(new TypeError("network down"));
      return Promise.resolve(answer.json);
    },
    sleep: (ms) => {
      calls.sleeps.push(ms);
      return Promise.resolve();
    },
    now: () => NOW,
    log: (message) => calls.logs.push(message),
    maxDetails: options.maxDetails,
  };
  return { deps, calls };
}

// ---- shared cases (same as code/tests/test_workday_port.py) ---------------------------------------------

Deno.test("shared: India places", () => {
  for (const [text, expected] of CASES.india_places) assert.equal(isIndianPlace(text), expected, text);
});

Deno.test("shared: N Locations", () => {
  for (const [text, expected] of CASES.many_places) assert.equal(isManyPlaces(text), expected, JSON.stringify(text));
});

Deno.test("shared: posted on", () => {
  for (const [text, expected] of CASES.posted_on) assert.equal(workdayPostedAt(text, NOW), daysAgo(expected), text);
});

Deno.test("shared: city from link", () => {
  for (const [path, expected] of CASES.city_from_path) assert.equal(cityFromPath(path), expected, path);
});

Deno.test("shared: 2-day window", () => {
  const { now, max_age_days, cases } = CASES.window;
  for (const [posted, kept] of cases) {
    const job: Job = { external_id: "1", title: "T", location: "L", url: "u", posted_at: posted, unverified: false };
    assert.equal(filterRecent([job], max_age_days, new Date(now)).length === 1, kept, String(posted));
  }
});

Deno.test("shared: Workday reader", async (t) => {
  for (const testCase of CASES.fetch) {
    await t.step(testCase.name, async () => {
      const [tenant, server, site] = testCase.slug.split("/");
      const siteApi = `https://${tenant}.${server}.myworkdayjobs.com/wday/cxs/${tenant}/${site}`;
      const { deps, calls } = fakeDeps({
        pages: testCase.pages, details: testCase.details, siteApi, maxDetails: testCase.max_details,
      });
      const scan = await fetchWorkday(testCase.slug, testCase.filter, null, new Set(testCase.known_ids ?? []), deps);
      assert.equal(scan.complete, true);
      assert.deepEqual(calls.gets, testCase.expected_detail_paths);
      if (testCase.expected_ids) { // long lists: only the ids are compared
        assert.deepEqual(scan.jobs.map((j) => j.external_id), testCase.expected_ids);
        return;
      }
      const expected = testCase.expected.map((e: Record<string, unknown>) => ({
        external_id: e.external_id, title: e.title, location: e.location, url: e.url,
        posted_at: daysAgo(e.posted_days_ago as number | null), unverified: e.unverified,
      }));
      assert.deepEqual(scan.jobs, expected);
    });
  }
});

Deno.test("shared: detector", async (t) => {
  for (const testCase of CASES.detector) {
    await t.step(testCase.name, () => {
      const fetched = testCase.fetched.map(([id, unverified]: [string, boolean]) => (
        { external_id: id, title: "T", location: "L", url: "u", posted_at: null, unverified }));
      const result = compare(new Set(testCase.previous), fetched, testCase.first, testCase.allow_empty);
      const e = testCase.expected;
      assert.deepEqual(result.toStore.map((j) => j.external_id), e.to_store);
      assert.deepEqual(result.toNotify.map((j) => j.external_id), e.to_notify);
      assert.deepEqual([...result.closedIds].sort(), e.closed);
      assert.equal(result.isBaseline, e.baseline);
      assert.equal(result.suspiciousEmpty, e.suspicious);
    });
  }
});

// ---- reader details --------------------------------------------------------------------------------------

function posting(i: number) {
  return { title: `Job ${i}`, externalPath: `/job/India/Job-${i}_R${i}`, locationsText: "India" };
}

Deno.test("reader pages through results like the Python reader", async () => {
  const pages = [{ total: 25, jobPostings: Array.from({ length: 20 }, (_, i) => posting(i)) },
    { jobPostings: Array.from({ length: 5 }, (_, i) => posting(i + 20)) }];
  const { deps, calls } = fakeDeps({ pages });
  const scan = await fetchWorkday("qualcomm/wd12/External", "India", null, new Set(), deps);
  assert.equal(scan.jobs.length, 25);
  assert.equal(scan.jobs[0].url, "https://qualcomm.wd12.myworkdayjobs.com/External/job/India/Job-0_R0");
  assert.equal(calls.posts[0].url, "https://qualcomm.wd12.myworkdayjobs.com/wday/cxs/qualcomm/External/jobs");
  assert.deepEqual(calls.posts[0].payload, { appliedFacets: {}, limit: 20, offset: 0, searchText: "India" });
  assert.equal(calls.posts[1].payload.offset, 20);
  assert.deepEqual(calls.sleeps, [1000]); // 1 s between pages, none after the last
});

Deno.test("job pages are read with the browser headers, 1 s apart", async () => {
  const testCase = CASES.fetch.find((c: { name: string }) => c.name.startsWith("N Locations job with Indian"));
  const siteApi = "https://cisco.wd5.myworkdayjobs.com/wday/cxs/cisco/Cisco_Careers";
  const { deps, calls } = fakeDeps({ pages: testCase.pages, details: testCase.details, siteApi });
  await fetchWorkday(testCase.slug, "India", null, new Set(), deps);
  assert.equal(calls.headers[0]["Origin"], "https://cisco.wd5.myworkdayjobs.com");
  assert.equal(calls.headers[0]["Referer"], "https://cisco.wd5.myworkdayjobs.com/Cisco_Careers");
  assert.deepEqual(calls.sleeps, [1000]);
});

Deno.test("out of time: the scan stops at a page boundary and says where to go on", async () => {
  const pages = [{ total: 60, jobPostings: Array.from({ length: 20 }, (_, i) => posting(i)) }];
  const { deps, calls } = fakeDeps({ pages, postError: (call) => call === 2 ? new OutOfTimeError() : null });
  const scan = await fetchWorkday("acme/wd1/External", "India", null, new Set(), deps, 20);
  assert.equal(calls.posts[0].payload.offset, 20); // started where the last scan stopped
  assert.deepEqual(scan, { jobs: scan.jobs, complete: false, nextOffset: 40 });
  assert.equal(scan.jobs.length, 20);
});

Deno.test("out of time while reading a job page drops that page", async () => {
  const pages = [{ total: 2, jobPostings: [posting(1), { title: "M", locationsText: "3 Locations",
    postedOn: "Posted Today", externalPath: "/job/x/M" }] }];
  const { deps } = fakeDeps({ pages });
  deps.getJson = () => Promise.reject(new OutOfTimeError());
  const scan = await fetchWorkday("acme/wd1/External", "India", null, new Set(), deps);
  assert.deepEqual(scan, { jobs: [], complete: false, nextOffset: 0 });
});

Deno.test("a broken answer fails the company like in Python", async () => {
  for (const page of [[], { total: null, jobPostings: [posting(1)] }, { total: 1, jobPostings: null }]) {
    const { deps } = fakeDeps({ pages: [page] });
    await assert.rejects(fetchWorkday("acme/wd1/External", "India", null, new Set(), deps));
  }
  const { deps } = fakeDeps({ pages: [] });
  await assert.rejects(fetchWorkday("acme/External", "India", null, new Set(), deps), /tenant\/wdN\/Site/);
});

Deno.test("an empty answer with total null ends the list (no crash, as in Python)", async () => {
  const { deps } = fakeDeps({ pages: [{ total: null, jobPostings: [] }] });
  const scan = await fetchWorkday("acme/wd1/External", "India", null, new Set(), deps);
  assert.deepEqual(scan, { jobs: [], complete: true, nextOffset: 0 });
});

// ---- network layer ----------------------------------------------------------------------------------------

function fakeClock(start = 0): Clock & { time: number; slept: number[] } {
  const clock = {
    time: start,
    slept: [] as number[],
    now: () => clock.time,
    sleep: (ms: number) => {
      clock.slept.push(ms);
      clock.time += ms;
      return Promise.resolve();
    },
  };
  return clock;
}

function answers(...responses: (() => Response)[]) {
  const seen: RequestInit[] = [];
  const fetchFn = ((_url: string, init: RequestInit) => {
    seen.push(init);
    const next = responses.shift();
    if (!next) throw new Error("no more answers");
    return Promise.resolve(next());
  }) as unknown as typeof fetch;
  return { fetchFn, seen };
}

const ok = (body: unknown) => () => new Response(JSON.stringify(body), { status: 200 });
const limited = (retryAfter?: string) => () =>
  new Response("slow down", { status: 429, headers: retryAfter ? { "Retry-After": retryAfter } : {} });

Deno.test("429 is retried after Retry-After, then succeeds", async () => {
  const clock = fakeClock();
  const state: RunState = { deadline: 90_000, rateLimited: false };
  const { fetchFn, seen } = answers(limited("1"), ok({ total: 0 }));
  const deps = makeWorkdayDeps(state, fetchFn, clock, () => {});
  assert.deepEqual(await deps.postJson("https://x.test", { a: 1 }, {}), { total: 0 });
  assert.equal(seen.length, 2);
  assert.deepEqual(clock.slept, [1000]);
  assert.equal(state.rateLimited, false);
  assert.equal((seen[0].headers as Record<string, string>)["Content-Type"], "application/json");
  assert.equal(seen[0].body, '{"a":1}');
});

Deno.test("429 asking for a long wait stops at once (no long sleeps on the Edge)", async () => {
  const clock = fakeClock();
  const state: RunState = { deadline: 90_000, rateLimited: false };
  const { fetchFn, seen } = answers(limited("60"));
  const deps = makeWorkdayDeps(state, fetchFn, clock, () => {});
  await assert.rejects(deps.getJson("https://x.test", {}), RateLimitedError);
  assert.equal(seen.length, 1);
  assert.deepEqual(clock.slept, []);
  assert.equal(state.rateLimited, true);
});

Deno.test("429 three times gives up after 5 s and 10 s waits", async () => {
  const clock = fakeClock();
  const state: RunState = { deadline: 90_000, rateLimited: false };
  const { fetchFn, seen } = answers(limited(), limited(), limited());
  await assert.rejects(makeWorkdayDeps(state, fetchFn, clock, () => {}).getJson("https://x.test", {}),
    RateLimitedError);
  assert.equal(seen.length, 3);
  assert.deepEqual(clock.slept, [5000, 10000]);
});

Deno.test("429 whose wait would pass the deadline stops at once", async () => {
  const clock = fakeClock(80_000);
  const state: RunState = { deadline: 90_000, rateLimited: false };
  const { fetchFn } = answers(limited("9"));
  await assert.rejects(makeWorkdayDeps(state, fetchFn, clock, () => {}).getJson("https://x.test", {}),
    RateLimitedError);
  assert.deepEqual(clock.slept, []);
});

Deno.test("other HTTP errors and non-JSON pages raise", async () => {
  const state: RunState = { deadline: 90_000, rateLimited: false };
  const { fetchFn } = answers(() => new Response("gone", { status: 404 }), () => new Response("<html>"));
  const deps = makeWorkdayDeps(state, fetchFn, fakeClock(), () => {});
  await assert.rejects(deps.getJson("https://x.test", {}), /HTTP 404/);
  await assert.rejects(deps.getJson("https://x.test", {}), SyntaxError);
  assert.equal(state.rateLimited, false);
});

Deno.test("no request starts when the deadline is near", async () => {
  const state: RunState = { deadline: 90_000, rateLimited: false };
  const { fetchFn, seen } = answers(ok({}));
  await assert.rejects(makeWorkdayDeps(state, fetchFn, fakeClock(89_000), () => {}).getJson("https://x", {}),
    OutOfTimeError);
  assert.equal(seen.length, 0);
});

Deno.test("a request cut short by the run's deadline is 'out of time' (takes 2 s)", async () => {
  const hang = ((_url: string, init: RequestInit) =>
    new Promise((_, reject) => init.signal!.addEventListener("abort", () => reject(new DOMException("aborted")))
    )) as unknown as typeof fetch;
  const clock = { now: () => Date.now(), sleep: () => Promise.resolve() };
  const near: RunState = { deadline: Date.now() + 2_050, rateLimited: false };
  await assert.rejects(makeWorkdayDeps(near, hang, clock, () => {}).getJson("https://x", {}), OutOfTimeError);
});

// ---- the run ---------------------------------------------------------------------------------------------

class FakeDb implements CheckerDb {
  open = new Map<string, Set<string>>();
  saved: { companyId: string; ids: string[]; alert: boolean }[] = [];
  closed: { companyId: string; ids: string[] }[] = [];
  checked: string[] = [];
  updates: { companyId: string; fields: CompanyEdgeFields }[] = [];
  passSaves: { companyId: string; newPass: boolean; seen: string[]; raw: number; nextOffset: number }[] = [];
  passEnds: { companyId: string; seen: string[]; raw: number }[] = [];
  passAnswer: PassFinish = { ok: true, status: "checked", closed: 2, missing_once: 1 };
  queue: Company[];
  secret = "s".repeat(40);
  constructor(companies: Company[]) {
    this.queue = [...companies];
  }
  secretOk(secret: string) {
    return Promise.resolve(secret === this.secret);
  }
  nextCompany() {
    return Promise.resolve(this.queue.shift() ?? null);
  }
  openJobIds(companyId: string) {
    return Promise.resolve(new Set(this.open.get(companyId) ?? []));
  }
  saveJobs(companyId: string, jobs: Job[], alert: boolean) {
    if (jobs.length === 0) return Promise.resolve(); // like RestDb: nothing is sent
    this.saved.push({ companyId, ids: jobs.map((j) => j.external_id), alert });
    const open = this.open.get(companyId) ?? new Set();
    jobs.forEach((j) => open.add(j.external_id));
    this.open.set(companyId, open);
    return Promise.resolve();
  }
  markClosed(companyId: string, ids: Iterable<string>) {
    const list = [...ids];
    this.closed.push({ companyId, ids: list });
    list.forEach((id) => this.open.get(companyId)?.delete(id));
    return Promise.resolve();
  }
  markChecked(companyId: string) {
    this.checked.push(companyId);
    return Promise.resolve();
  }
  updateCompany(companyId: string, fields: CompanyEdgeFields) {
    this.updates.push({ companyId, fields });
    return Promise.resolve();
  }
  savePass(companyId: string, _triedAt: string | null, newPass: boolean, seen: string[], raw: number, nextOffset: number) {
    this.passSaves.push({ companyId, newPass, seen, raw, nextOffset });
    return Promise.resolve(true);
  }
  finishPass(companyId: string, _triedAt: string | null, seen: string[], raw: number) {
    this.passEnds.push({ companyId, seen, raw });
    return Promise.resolve(this.passAnswer);
  }
}

function company(id: string, lastChecked: string | null = "2026-12-01T00:00:00Z", offset: number | null = null): Company {
  return { id, name: `Company ${id}`, ats_slug: `${id}/wd1/External`, fetch_filter: "India",
    last_checked_at: lastChecked, edge_resume_offset: offset };
}

function today(i: number) {
  return { ...posting(i), postedOn: "Posted Today" };
}

Deno.test("first check stores without alerting; later new jobs alert and gone ones close", async () => {
  const db = new FakeDb([]);
  const c = company("a", null);
  let { deps } = fakeDeps({ pages: [{ total: 2, jobPostings: [today(1), today(2)] }] });
  assert.equal((await checkCompany(c, db, deps)).status, "checked");
  assert.deepEqual(db.saved, [{ companyId: "a", ids: ["/job/India/Job-1_R1", "/job/India/Job-2_R2"], alert: false }]);
  assert.deepEqual(db.checked, ["a"]);

  ({ deps } = fakeDeps({ pages: [{ total: 2, jobPostings: [today(2), today(3)] }] }));
  const second = await checkCompany({ ...c, last_checked_at: "2026-12-07T00:00:00Z" }, db, deps);
  assert.deepEqual(second, { status: "checked", new_jobs: 1, closed: 1 });
  assert.deepEqual(db.saved[1], { companyId: "a", ids: ["/job/India/Job-3_R3"], alert: true });
  assert.deepEqual(db.closed[1], { companyId: "a", ids: ["/job/India/Job-1_R1"] });
});

Deno.test("a completely empty feed changes nothing and is not marked checked", async () => {
  const db = new FakeDb([]);
  db.open.set("a", new Set(["/job/India/Job-1_R1"]));
  const { deps } = fakeDeps({ pages: [{ total: 0, jobPostings: [] }] });
  assert.equal((await checkCompany(company("a"), db, deps)).status, "suspicious_empty");
  assert.deepEqual([db.saved, db.closed, db.checked], [[], [], []]);
});

function twentyJobs(from: number) {
  return Array.from({ length: 20 }, (_, i) => today(from + i));
}

Deno.test("too big (whole budget, cut short): saves new jobs for alerting, closes nothing, starts a pass", async () => {
  const db = new FakeDb([]);
  db.open.set("a", new Set(["/job/India/Job-1_R1", "/job/India/Job-old_R0"]));
  const pages = [{ total: 100, jobPostings: [today(1), today(2), ...Array.from({ length: 18 }, (_, i) => today(i + 10))] }];
  const { deps } = fakeDeps({ pages, postError: (call) => call === 2 ? new OutOfTimeError() : null });
  const report = await checkCompany(company("a"), db, deps, 2, true);
  assert.deepEqual(report, { status: "partial", new_jobs: 19, closed: 0, next_offset: 20 });
  assert.equal(db.saved[0].alert, true);
  assert.ok(!db.saved[0].ids.includes("/job/India/Job-1_R1"));
  assert.deepEqual([db.closed, db.checked, db.updates, db.passEnds], [[], [], [], []]);
  assert.equal(db.passSaves.length, 1);
  const save = db.passSaves[0];
  assert.deepEqual([save.newPass, save.raw, save.nextOffset, save.seen.length], [true, 20, 20, 20]);
  assert.ok(save.seen.includes("/job/India/Job-1_R1")); // known jobs count as seen too
});

Deno.test("a pass: seen ids include unverified jobs and are after the 2-day window, like the Python compare", async () => {
  const db = new FakeDb([]);
  const old = { ...posting(7), postedOn: "Posted 30+ Days Ago" };
  const many = { title: "M", locationsText: "3 Locations", postedOn: "Posted Today", externalPath: "/job/x/M" };
  const pages = [{ total: 100, jobPostings: [today(1), old, many] }];
  const { deps } = fakeDeps({ pages, postError: (call) => call === 2 ? new OutOfTimeError() : null });
  deps.maxDetails = 0; // the "N Locations" job stays unverified
  await checkCompany(company("a"), db, deps, 2, true);
  assert.deepEqual(db.passSaves[0].seen, ["/job/India/Job-1_R1", "/job/x/M"]);
  assert.equal(db.passSaves[0].raw, 3); // the empty-feed rule counts jobs of any date
  assert.deepEqual(db.saved[0].ids, ["/job/India/Job-1_R1"]); // unverified jobs are never stored
});

Deno.test("a small company cut short only because it started late is freed, not marked too big", async () => {
  const db = new FakeDb([]);
  const pages = [{ total: 40, jobPostings: twentyJobs(1) }];
  const { deps } = fakeDeps({ pages, postError: (call) => call === 2 ? new OutOfTimeError() : null });
  const report = await checkCompany(company("a"), db, deps, 2, false);
  assert.deepEqual(report, { status: "cut_short", new_jobs: 20, closed: 0 });
  assert.equal(db.saved[0].alert, true); // the new jobs it saw are still announced
  assert.deepEqual(db.updates, [{ companyId: "a", fields: { edge_tried_at: null } }]); // no offset, no too-big
  assert.deepEqual([db.closed, db.checked], [[], []]);
});

function inPass(id: string, offset: number, lastChecked: string | null = "2026-12-01T00:00:00Z"): Company {
  return { ...company(id, lastChecked, offset), edge_too_big: true, edge_pass_started_at: "2026-12-08T10:00:00Z",
    edge_tried_at: "2026-12-08T10:02:00.123456+00:00" };
}

Deno.test("a pass goes on one page before where it stopped and ends at the end of the list", async () => {
  const db = new FakeDb([]);
  const { deps, calls } = fakeDeps({ pages: [{ total: 0, jobPostings: twentyJobs(20) }, { jobPostings: [today(40)] }] });
  const report = await checkCompany(inPass("a", 40), db, deps);
  assert.deepEqual(calls.posts.map((p) => p.payload.offset), [20, 40]);
  assert.deepEqual(report, { status: "checked", new_jobs: 21, closed: 2, missing_once: 1 }); // from the database
  assert.equal(db.passEnds.length, 1);
  assert.deepEqual([db.passEnds[0].seen.length, db.passEnds[0].raw], [21, 21]);
  assert.deepEqual([db.checked, db.closed, db.passSaves], [[], [], []]); // closing is the database's job here
});

Deno.test("a pass that is not at the end yet saves its part (not a new pass)", async () => {
  const db = new FakeDb([]);
  const { deps } = fakeDeps({ pages: [{ jobPostings: twentyJobs(20) }],
    postError: (call) => call === 2 ? new OutOfTimeError() : null });
  const report = await checkCompany(inPass("a", 40), db, deps, 2, false); // also when taken late in a call
  assert.deepEqual(report, { status: "partial", new_jobs: 20, closed: 0, next_offset: 40 });
  assert.deepEqual(db.passSaves.map((s) => [s.newPass, s.nextOffset, s.raw]), [[false, 40, 20]]);
});

Deno.test("a pass call that gets no page read keeps its position (the overlap never moves it back)", async () => {
  const db = new FakeDb([]);
  const { deps } = fakeDeps({ postError: () => new OutOfTimeError() });
  const report = await checkCompany(inPass("a", 60), db, deps, 2, false);
  assert.deepEqual(report, { status: "partial", new_jobs: 0, closed: 0, next_offset: 60 });
  assert.deepEqual(db.passSaves.map((s) => [s.newPass, s.nextOffset, s.raw]), [[false, 60, 0]]);
});

Deno.test("a pass end the database calls suspicious, or that another call took over, is reported as such", async () => {
  const db = new FakeDb([]);
  db.passAnswer = { ok: true, status: "suspicious_empty", closed: 0, missing_once: 0 };
  let { deps } = fakeDeps({ pages: [{ jobPostings: [] }] });
  assert.deepEqual(await checkCompany(inPass("a", 60), db, deps), { status: "suspicious_empty", new_jobs: 0, closed: 0 });
  db.passAnswer = { ok: false };
  ({ deps } = fakeDeps({ pages: [{ jobPostings: [] }] }));
  const lost = await checkCompany(inPass("a", 60), db, deps);
  assert.equal(lost.error, "taken by another call");
});

Deno.test("a pass whose overlap brings it back to the top and reads everything is a one-call full check", async () => {
  const db = new FakeDb([]);
  db.open.set("a", new Set(["/job/India/Job-gone_R0"]));
  const { deps } = fakeDeps({ pages: [{ total: 1, jobPostings: [today(1)] }] });
  assert.deepEqual(await checkCompany(inPass("a", 20), db, deps), { status: "checked", new_jobs: 1, closed: 1 });
  assert.deepEqual([db.checked, db.passEnds], [["a"], []]);
});

Deno.test("a resumed scan never reads past the Python reader's 50 pages (1000 jobs)", async () => {
  const { deps, calls } = fakeDeps({ pages: [{ jobPostings: twentyJobs(980) }, { jobPostings: twentyJobs(1000) }] });
  const scan = await fetchWorkday("acme/wd1/External", "India", null, new Set(), deps, 980);
  assert.deepEqual([calls.posts.length, scan.jobs.length, scan.complete], [1, 20, true]);
  const none = fakeDeps({ pages: [] });
  assert.deepEqual(await fetchWorkday("acme/wd1/External", "India", null, new Set(), none.deps, 1000),
    { jobs: [], complete: true, nextOffset: 0 });
});

Deno.test("a resumed scan does not trust total (Workday may say 0 after the first page)", async () => {
  // total 0 on every page of a resumed scan: it still reads on until a short page
  const pages = [{ total: 0, jobPostings: twentyJobs(20) }, { total: 0, jobPostings: twentyJobs(40) },
    { total: 0, jobPostings: [today(60), today(61)] }];
  const { deps, calls } = fakeDeps({ pages });
  const scan = await fetchWorkday("acme/wd1/External", "India", null, new Set(), deps, 20);
  assert.deepEqual(calls.posts.map((p) => p.payload.offset), [20, 40, 60]);
  assert.deepEqual([scan.jobs.length, scan.complete], [42, true]);

  // a full page followed by an empty page also ends it
  const again = fakeDeps({ pages: [{ jobPostings: twentyJobs(20) }, { jobPostings: [] }] });
  const second = await fetchWorkday("acme/wd1/External", "India", null, new Set(), again.deps, 20);
  assert.deepEqual([again.calls.posts.length, second.jobs.length, second.complete], [2, 20, true]);
});

Deno.test("once Workday limited us (429, also on a job page) no further list page is asked for", async () => {
  const pages = [{ total: 60, jobPostings: twentyJobs(0) }, { total: 60, jobPostings: twentyJobs(20) }];
  const { deps, calls } = fakeDeps({ pages });
  let limited = false;
  deps.stopped = () => limited;
  const original = deps.postJson;
  deps.postJson = (url, payload, headers) => {
    limited = true; // e.g. a job page of this first page answered 429 three times
    return original(url, payload, headers);
  };
  await assert.rejects(fetchWorkday("acme/wd1/External", "India", null, new Set(), deps), RateLimitedError);
  assert.equal(calls.posts.length, 1);
});

Deno.test("a first check that does not fit starts a pass and stores its jobs as a baseline (no alerts)", async () => {
  const db = new FakeDb([]);
  const pages = [{ total: 100, jobPostings: [today(1)] }];
  const { deps } = fakeDeps({ pages, postError: (call) => call === 2 ? new OutOfTimeError() : null });
  assert.deepEqual(await checkCompany(company("a", null), db, deps),
    { status: "partial", new_jobs: 0, closed: 0, next_offset: 20 });
  assert.deepEqual(db.saved, [{ companyId: "a", ids: ["/job/India/Job-1_R1"], alert: false }]);
  assert.deepEqual([db.checked, db.updates], [[], []]);
  assert.deepEqual(db.passSaves.map((s) => s.newPass), [true]);
});

Deno.test("a too-big company taken late in a call still goes on with its pass (no 'cut short')", async () => {
  const db = new FakeDb([]);
  const pages = [{ total: 100, jobPostings: [today(1)] }];
  const { deps } = fakeDeps({ pages, postError: (call) => call === 2 ? new OutOfTimeError() : null });
  const report = await checkCompany({ ...company("a"), edge_too_big: true }, db, deps, 2, false);
  assert.equal(report.status, "partial");
  assert.deepEqual([db.updates, db.passSaves.map((s) => s.newPass)], [[], [true]]);
});

function runDeps(byCompany: Record<string, () => unknown>, clock: ReturnType<typeof fakeClock>, perRequestMs = 0) {
  return (state: RunState): WorkdayDeps => ({
    postJson: (url) => {
      if (clock.time + perRequestMs > state.deadline) return Promise.reject(new OutOfTimeError());
      clock.time += perRequestMs;
      const tenant = new URL(url).hostname.split(".")[0];
      try {
        return Promise.resolve(byCompany[tenant]());
      } catch (error) {
        if (error instanceof RateLimitedError) state.rateLimited = true;
        return Promise.reject(error);
      }
    },
    getJson: () => Promise.reject(new Error("not used")),
    sleep: (ms) => clock.sleep(ms),
    now: () => new Date(clock.time),
    log: () => {},
  });
}

Deno.test("run: a failing company does not stop the others; summary counts", async () => {
  const db = new FakeDb([company("bad"), company("good")]);
  const clock = fakeClock();
  const summary = await runChecker(db, clock, runDeps({
    bad: () => { throw new Error("HTTP 500"); },
    good: () => ({ total: 1, jobPostings: [today(1)] }),
  }, clock));
  assert.deepEqual([summary.checked, summary.failed, summary.new_jobs, summary.rate_limited], [1, 1, 1, false]);
  assert.deepEqual(summary.companies.map((c) => c.status), ["failed", "checked"]);
  assert.match(summary.companies[0].error!, /HTTP 500/);
});

Deno.test("run: a 429 stops the run before the next company", async () => {
  const db = new FakeDb([company("a"), company("b")]);
  const clock = fakeClock();
  const summary = await runChecker(db, clock, runDeps({
    a: () => { throw new RateLimitedError("429"); },
    b: () => ({ total: 0, jobPostings: [] }),
  }, clock));
  assert.equal(summary.rate_limited, true);
  assert.equal(summary.companies.length, 1);
  assert.equal(db.queue.length, 1); // company b was not even taken
});

Deno.test("run: no new company starts after the start limit; a long one is cut at the deadline", async () => {
  const db = new FakeDb([company("a"), company("b"), company("c")]);
  const clock = fakeClock();
  // Every request takes 30 s. a ends at 30 s, b at 60 s (< 70 s, so c still starts). c's first page ends at
  // 90 s = the fetch deadline, its second page is not started. c started late (60 s), so it is only "cut short":
  // freed for the next call, not marked too big. Then the run ends.
  const onePage = () => ({ total: 1, jobPostings: [today(5)] });
  const big = () => ({ total: 100, jobPostings: [today(1)] });
  const summary = await runChecker(db, clock, runDeps({ a: onePage, b: onePage, c: big }, clock, 30_000));
  assert.deepEqual(summary.companies.map((c) => c.status), ["checked", "checked", "cut_short"]);
  assert.equal(db.queue.length, 0);
  assert.equal(summary.seconds, 91); // 90 s of requests + the 1 s pause after c's first page
  assert.deepEqual(db.updates, [{ companyId: "c", fields: { edge_tried_at: null } }]);

  // A fourth company would not have been started after 70 s
  const later = new FakeDb([company("d"), company("e")]);
  const clock2 = fakeClock();
  const summary2 = await runChecker(later, clock2, runDeps({ d: onePage, e: onePage }, clock2, 75_000));
  assert.deepEqual([summary2.companies.length, later.queue.length], [1, 1]);
});

Deno.test("run: the first company of a call that cannot finish is marked too big", async () => {
  const db = new FakeDb([company("c")]);
  const clock = fakeClock();
  const big = () => ({ total: 1000, jobPostings: [today(1)] });
  const summary = await runChecker(db, clock, runDeps({ c: big }, clock, 30_000));
  assert.deepEqual(summary.companies.map((c) => c.status), ["partial"]);
  // pages at offset 0 (ends 30 s) and 20 (ends 61 s) are read; the one at 40 would end after 90 s
  assert.deepEqual(db.passSaves.map((s) => [s.companyId, s.newPass, s.nextOffset]), [["c", true, 40]]);
  assert.deepEqual(db.updates, []);
});

Deno.test("run: nothing due gives an empty summary", async () => {
  const summary = await runChecker(new FakeDb([]), fakeClock(), runDeps({}, fakeClock()));
  assert.deepEqual([summary.checked, summary.companies.length], [0, 0]);
});

// ---- HTTP entry --------------------------------------------------------------------------------------------

const env = (values: Record<string, string>) => ({ get: (name: string) => values[name] });
const goodEnv = env({ SUPABASE_URL: "https://p.supabase.co", SUPABASE_SERVICE_ROLE_KEY: "k" });

Deno.test("handler: only POST with the right secret starts a run", async () => {
  const db = new FakeDb([company("a")]);
  let made = 0;
  const makeDb = () => {
    made += 1;
    return db;
  };
  const clock = fakeClock();
  const deps = runDeps({ a: () => ({ total: 1, jobPostings: [today(1)] }) }, clock);
  const post = (headers: Record<string, string>) =>
    new Request("https://f.test/workday-checker", { method: "POST", headers });

  assert.equal((await handleRequest(new Request("https://f.test"), goodEnv, makeDb, clock, deps)).status, 405);
  assert.equal((await handleRequest(post({}), goodEnv, makeDb, clock, deps)).status, 401);
  assert.equal(made, 0); // no secret: the database is not even asked
  assert.equal((await handleRequest(post({ "x-checker-secret": "w".repeat(40) }), goodEnv, makeDb, clock, deps))
    .status, 401);
  assert.equal(db.queue.length, 1); // wrong secret: nothing checked
  assert.equal((await handleRequest(post({ "x-checker-secret": db.secret }), env({}), makeDb, clock, deps)).status,
    500);

  const response = await handleRequest(post({ "x-checker-secret": db.secret }), goodEnv, makeDb, clock, deps);
  assert.equal(response.status, 200);
  const summary = await response.json();
  assert.deepEqual([summary.checked, summary.new_jobs], [1, 1]); // last_checked_at set: not a first check, job new
});

Deno.test("handler: a database error while checking the secret is a 500, not a run", async () => {
  const db = new FakeDb([company("a")]);
  db.secretOk = () => Promise.reject(new Error("db down"));
  const clock = fakeClock();
  const request = new Request("https://f.test", { method: "POST", headers: { "x-checker-secret": db.secret } });
  const originalError = console.error;
  console.error = () => {};
  try {
    assert.equal((await handleRequest(request, goodEnv, () => db, clock, runDeps({}, clock))).status, 500);
  } finally {
    console.error = originalError;
  }
  assert.equal(db.queue.length, 1);
});

// ---- database layer ------------------------------------------------------------------------------------------

function recordingFetch(reply: (url: string) => unknown = () => null) {
  const seen: { url: string; init: RequestInit }[] = [];
  const fetchFn = ((url: string, init: RequestInit) => {
    seen.push({ url, init });
    const body = reply(url);
    return Promise.resolve(new Response(body === null ? "" : JSON.stringify(body), { status: 200 }));
  }) as unknown as typeof fetch;
  return { fetchFn, seen };
}

Deno.test("db: in.() lists quote every id", () => {
  assert.equal(inList(['/job/a,b/T_1', 'say "hi"', "back\\slash"]), '("/job/a,b/T_1","say \\"hi\\"","back\\\\slash")');
});

Deno.test("db: new jobs go into the alert queue, first-check jobs do not", async () => {
  const { fetchFn, seen } = recordingFetch();
  const db = new RestDb("https://p.supabase.co/", "sb_secret_x", fetchFn);
  const job: Job = { external_id: "/job/1", title: "T", location: "Pune", url: "u", posted_at: null, unverified: false };
  await db.saveJobs("c", [job, job], true);
  await db.saveJobs("c", [job], false);
  await db.saveJobs("c", [], true); // nothing to send
  assert.equal(seen.length, 2);
  assert.equal(seen[0].url, "https://p.supabase.co/rest/v1/jobs?on_conflict=company_id,external_id");
  const alertRows = JSON.parse(seen[0].init.body as string);
  assert.equal(alertRows.length, 1); // the repeated job is sent once
  assert.equal(alertRows[0].notified_at, null);
  assert.ok("notified_at" in alertRows[0]);
  assert.ok(!("notified_at" in JSON.parse(seen[1].init.body as string)[0]));
  const headers = seen[0].init.headers as Record<string, string>;
  assert.equal(headers["apikey"], "sb_secret_x");
  assert.equal(headers["Authorization"], undefined); // new-style keys go in apikey only
  assert.match(headers["Prefer"], /merge-duplicates/);
});

Deno.test("db: an old-style service_role key is also sent as a Bearer token", async () => {
  const { fetchFn, seen } = recordingFetch(() => true);
  assert.equal(await new RestDb("https://p.supabase.co", "eyJhbGciOi", fetchFn).secretOk("x"), true);
  assert.equal((seen[0].init.headers as Record<string, string>)["Authorization"], "Bearer eyJhbGciOi");
  assert.equal(seen[0].url, "https://p.supabase.co/rest/v1/rpc/workday_checker_secret_ok");
});

Deno.test("db: open job ids are read 1000 at a time; closing goes in chunks of 25", async () => {
  const { fetchFn, seen } = recordingFetch((url) => {
    if (!url.includes("select=external_id")) return null;
    const offset = Number(new URL(url).searchParams.get("offset"));
    return Array.from({ length: offset === 0 ? 1000 : 3 }, (_, i) => ({ external_id: `${offset}-${i}` }));
  });
  const db = new RestDb("https://p.supabase.co", "sb_secret_x", fetchFn);
  assert.equal((await db.openJobIds("c")).size, 1003);
  await db.markClosed("c", Array.from({ length: 30 }, (_, i) => `id${i}`));
  const patches = seen.filter((s) => s.init.method === "PATCH");
  assert.equal(patches.length, 2);
  assert.match(decodeURIComponent(patches[1].url), /external_id=in\.\("id25","id26","id27","id28","id29"\)/);
});

Deno.test("db: the next company comes from the function, or none", async () => {
  let rows: unknown = [company("a")];
  const { fetchFn, seen } = recordingFetch(() => rows);
  const db = new RestDb("https://p.supabase.co", "sb_secret_x", fetchFn);
  assert.equal((await db.nextCompany(25, 100, 60))?.id, "a");
  assert.equal(seen[0].url, "https://p.supabase.co/rest/v1/rpc/workday_edge_next_company");
  assert.deepEqual(JSON.parse(seen[0].init.body as string),
    { p_min_age_minutes: 25, p_pass_gap_seconds: 100, p_pass_max_minutes: 60 });
  rows = [];
  assert.equal(await db.nextCompany(25, 100, 60), null);
});

Deno.test("db: full check and pass parts go through the step-16 functions", async () => {
  let answer: unknown = null;
  const { fetchFn, seen } = recordingFetch(() => answer);
  const db = new RestDb("https://p.supabase.co", "sb_secret_x", fetchFn);
  await db.markChecked("c");
  assert.equal(seen[0].url, "https://p.supabase.co/rest/v1/rpc/workday_edge_mark_checked");
  assert.deepEqual(JSON.parse(seen[0].init.body as string), { p_company_id: "c" });

  answer = true;
  assert.equal(await db.savePass("c", "2026-12-08T10:00:00.123456+00:00", true, ["a", "a", "b"], 3, 40), true);
  assert.equal(seen[1].url, "https://p.supabase.co/rest/v1/rpc/workday_edge_pass_save");
  assert.deepEqual(JSON.parse(seen[1].init.body as string), { p_company_id: "c",
    p_tried_at: "2026-12-08T10:00:00.123456+00:00", p_new_pass: true, p_seen: ["a", "b"], p_raw_jobs: 3,
    p_next_offset: 40 });
  answer = false;
  assert.equal(await db.savePass("c", null, false, [], 0, 0), false);

  answer = { ok: true, status: "checked", closed: 1, missing_once: 2 };
  assert.deepEqual(await db.finishPass("c", "t", ["x"], 1), answer);
  assert.equal(seen[3].url, "https://p.supabase.co/rest/v1/rpc/workday_edge_pass_finish");
  assert.deepEqual(JSON.parse(seen[3].init.body as string),
    { p_company_id: "c", p_tried_at: "t", p_seen: ["x"], p_raw_jobs: 1 });
  answer = null;
  await assert.rejects(db.finishPass("c", "t", [], 0), /odd answer/);
});

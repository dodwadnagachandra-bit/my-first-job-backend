// Multi-call passes over a too-big Workday company: checker.ts against the real SQL of migrations 14 + 16 on
// PGlite (pg_test_db.ts), with a fake Workday list that can change between calls (jobs added or removed, so
// pages shift). Each "call" = the picker hands out a company, then checkCompany reads as many pages as the call's
// budget allows. Run:
//   $env:DENO_DIR="downloads\deno_cache"; downloads\deno\deno.exe test --allow-read --allow-env supabase\functions\tests
import assert from "node:assert/strict";
import { checkCompany, PASS_GAP_SECONDS, PASS_MAX_MINUTES } from "../workday-checker/checker.ts";
import { OutOfTimeError, type WorkdayDeps } from "../workday-checker/workday.ts";
import { advanceMinutes, migratedDb, PgDb, type Rows } from "./pg_test_db.ts";

const BIG = "00000000-0000-0000-0000-0000000000b1";

type Posting = { title: string; externalPath: string; locationsText: string; postedOn: string };
const job = (name: string, place = "Bengaluru, India"): Posting =>
  ({ title: name, externalPath: `/job/x/${name}`, locationsText: place, postedOn: "Posted Today" });
const id = (name: string) => `/job/x/${name}`;
const names = (prefix: string, from: number, to: number) =>
  Array.from({ length: to - from }, (_, i) => `${prefix}${from + i}`);

/** A Workday site whose list can change between calls; each call may read `pages` list pages. */
function fakeSite(list: Posting[]) {
  let budget = Infinity;
  const offsets: number[] = [];
  const deps: WorkdayDeps = {
    postJson: (_url, payload) => {
      if (budget <= 0) return Promise.reject(new OutOfTimeError());
      budget -= 1;
      const offset = (payload as { offset: number }).offset;
      offsets.push(offset);
      return Promise.resolve({ total: list.length, jobPostings: list.slice(offset, offset + 20) });
    },
    getJson: () => Promise.reject(new Error("no job pages here")),
    sleep: () => Promise.resolve(),
    now: () => new Date(),
    log: () => {},
  };
  return {
    list,
    offsets,
    deps,
    budget(pages: number) {
      budget = pages;
      offsets.length = 0;
    },
  };
}

async function setup(lastChecked: string, stored: string[], list: Posting[]) {
  const t = await migratedDb();
  await t.exec(`insert into companies (id, name, ats_type, ats_slug, fetch_filter, last_checked_at)
                values ('${BIG}', 'Big', 'workday', 'big/wd1/Ext', 'India', ${lastChecked})`);
  for (const name of stored) {
    await t.rows("insert into jobs (company_id, external_id, title, apply_url) values ($1, $2, $3, 'u')",
      [BIG, id(name), name]);
  }
  const db = new PgDb(t.rows);
  const site = fakeSite(list);
  /** One Edge call that reads at most `pages` list pages of this company. */
  const call = async (pages: number) => {
    const company = await db.nextCompany(25, PASS_GAP_SECONDS, PASS_MAX_MINUTES);
    assert.ok(company, "the company is due");
    site.budget(pages);
    return await checkCompany(company, db, site.deps, 2, true);
  };
  return { ...t, db, site, call };
}

async function missingList(rows: Rows) {
  return (await rows("select external_id from workday_edge_pass_ids where kind = 'missing' order by 1"))
    .map((r) => r.external_id);
}

async function isOpen(rows: Rows, name: string) {
  return (await rows("select is_open from jobs where external_id = $1", [id(name)]))[0]?.is_open;
}

Deno.test("pass: pages shift between calls, new jobs alert at once, a job closes after two passes", async () => {
  // 70 listed jobs (J60..J69 new), plus GONE stored but no longer listed
  const t = await setup("now() - interval '2 hours'", [...names("J", 0, 60), "GONE"], names("J", 0, 70).map((n) => job(n)));

  // pass 1, call 1: two pages (offsets 0, 20), then out of time: a pass starts
  assert.deepEqual(await t.call(2), { status: "partial", new_jobs: 0, closed: 0, next_offset: 40 });
  assert.deepEqual(await t.rows("select edge_too_big, edge_resume_offset, edge_pass_raw_jobs from companies"),
    [{ edge_too_big: true, edge_resume_offset: 40, edge_pass_raw_jobs: 40 }]);
  // meanwhile 3 jobs of the first page are removed: J40..J42 move up to positions 37..39 (the last page read)
  t.site.list.splice(5, 3);
  await advanceMinutes(t.rows, 2);

  // call 2 goes on one page earlier (20), reads to the end and finishes the pass
  const end1 = await t.call(10);
  assert.deepEqual(t.site.offsets, [20, 40, 60]);
  assert.deepEqual(end1, { status: "checked", new_jobs: 10, closed: 0, missing_once: 1 });
  assert.deepEqual(await missingList(t.rows), [id("GONE")]); // J40..J42 were not skipped thanks to the overlap
  assert.equal((await t.rows("select count(*)::int as n from jobs where notified_at is null"))[0].n, 10); // J60..J69
  const marks = await t.rows(`select last_checked_at > now() - interval '1 minute' as fresh,
                              edge_checked_at = last_checked_at as same, edge_too_big from companies`);
  assert.deepEqual(marks, [{ fresh: true, same: true, edge_too_big: true }]); // the PC now skips it for 45 min

  // not due again right away (normal 25 minutes)
  assert.equal(await t.db.nextCompany(25, PASS_GAP_SECONDS, PASS_MAX_MINUTES), null);

  // pass 2 (30 min later): GONE missing again -> closed; J5..J7 (removed during pass 1) missing once
  await advanceMinutes(t.rows, 30);
  assert.equal((await t.call(2)).status, "partial");
  await advanceMinutes(t.rows, 2);
  assert.deepEqual(await t.call(10), { status: "checked", new_jobs: 0, closed: 1, missing_once: 3 });
  assert.equal(await isOpen(t.rows, "GONE"), false);
  assert.deepEqual(await missingList(t.rows), ["J5", "J6", "J7"].map(id));

  // pass 3: after call 1, 25 jobs ahead of the boundary are removed, more than the overlap: J43..J47 slip from
  // positions 40..44 to 15..19, before where call 2 starts, so this pass misses them. They are NOT closed.
  await advanceMinutes(t.rows, 30);
  assert.equal((await t.call(2)).status, "partial");
  const removed = t.site.list.slice(0, 40).filter((p) => !["J28", "J29", "J30", "J31", "J32", "J33", "J34", "J35",
    "J36", "J37", "J38", "J39", "J40", "J41", "J42"].includes(p.title)).map((p) => p.title);
  assert.equal(removed.length, 25);
  t.site.list.splice(0, t.site.list.length, ...t.site.list.filter((p) => !removed.includes(p.title)));
  await advanceMinutes(t.rows, 2);
  const end3 = await t.call(10);
  assert.deepEqual(end3, { status: "checked", new_jobs: 0, closed: 3, missing_once: 5 }); // J5..J7 closed now
  assert.deepEqual(await missingList(t.rows), ["J43", "J44", "J45", "J46", "J47"].map(id));
  for (const n of ["J43", "J47"]) assert.equal(await isOpen(t.rows, n), true);

  // pass 4 reads them again: they stay open and leave the missing list; the 25 removed ones are missing once
  await advanceMinutes(t.rows, 30);
  assert.equal((await t.call(2)).status, "partial");
  await advanceMinutes(t.rows, 2);
  assert.deepEqual(await t.call(10), { status: "checked", new_jobs: 0, closed: 0, missing_once: 25 });
  for (const n of ["J43", "J47"]) assert.equal(await isOpen(t.rows, n), true);
  assert.ok(!(await missingList(t.rows)).includes(id("J43")));
});

Deno.test("pass: a first check spread over calls stores a baseline without alerts and closes nothing", async () => {
  const t = await setup("null", [], names("F", 0, 50).map((n) => job(n)));
  assert.deepEqual(await t.call(2), { status: "partial", new_jobs: 0, closed: 0, next_offset: 40 });
  assert.equal((await t.rows("select count(*)::int as n from jobs"))[0].n, 40); // stored at once, announced
  await advanceMinutes(t.rows, 2);
  assert.deepEqual(await t.call(10), { status: "checked", new_jobs: 0, closed: 0, missing_once: 0 });
  assert.deepEqual(await t.rows(`select count(*)::int as n, count(*) filter (where notified_at is null)::int as waiting
                                 from jobs where is_open`), [{ n: 50, waiting: 0 }]);
  assert.equal((await t.rows("select last_checked_at is not null as c from companies"))[0].c, true);
});

Deno.test("pass: a pass older than 60 minutes starts again from the top with a fresh seen list", async () => {
  const t = await setup("now() - interval '2 hours'", names("J", 0, 60), names("J", 0, 60).map((n) => job(n)));
  assert.equal((await t.call(2)).status, "partial");
  t.site.list.shift(); // J0 is gone before the restart
  await advanceMinutes(t.rows, 61); // e.g. calls kept failing; the 2-day window may have moved
  assert.equal((await t.call(2)).status, "partial");
  assert.deepEqual(t.site.offsets, [0, 20]); // from the top again
  const seen = (await t.rows("select external_id from workday_edge_pass_ids where kind = 'seen'")).map((r) => r.external_id);
  assert.equal(seen.length, 40);
  assert.ok(!seen.includes(id("J0")));
  await advanceMinutes(t.rows, 2);
  assert.deepEqual(await t.call(10), { status: "checked", new_jobs: 0, closed: 0, missing_once: 1 }); // J0
});

Deno.test("pass: a whole pass with no job (all outside India) is suspicious; nothing closes", async () => {
  const t = await setup("now() - interval '2 hours'", ["OLD"], names("D", 0, 50).map((n) => job(n, "Berlin, Germany")));
  assert.equal((await t.call(2)).status, "partial");
  await advanceMinutes(t.rows, 2);
  assert.deepEqual(await t.call(10), { status: "suspicious_empty", new_jobs: 0, closed: 0 });
  assert.equal(await isOpen(t.rows, "OLD"), true);
  assert.deepEqual(await t.rows(`select last_checked_at < now() - interval '1 hour' as old, edge_pass_started_at,
                                 edge_resume_offset from companies`),
    [{ old: true, edge_pass_started_at: null, edge_resume_offset: null }]);
});

Deno.test("pass: a PC check in the middle does not stop the pass, but voids the last pass's missing list", async () => {
  const t = await setup("now() - interval '2 hours'", [...names("J", 0, 50), "GONE"], names("J", 0, 50).map((n) => job(n)));
  // an earlier Edge pass found GONE missing once
  await t.exec(`update companies set edge_checked_at = last_checked_at;
                insert into workday_edge_pass_ids values ('${BIG}', 'missing', '${id("GONE")}')`);
  assert.equal((await t.call(2)).status, "partial");
  await t.exec("update companies set last_checked_at = now()"); // the PC checked it fully meanwhile
  await advanceMinutes(t.rows, 2);
  const end = await t.call(10);
  assert.deepEqual(t.site.offsets, [20, 40]); // the pass went on where it was
  assert.deepEqual(end, { status: "checked", new_jobs: 0, closed: 0, missing_once: 1 });
  assert.equal(await isOpen(t.rows, "GONE"), true); // only once missing since the PC's check

  // the next pass misses it again (no PC check in between): closed
  await advanceMinutes(t.rows, 30);
  await t.call(2);
  await advanceMinutes(t.rows, 2);
  assert.equal((await t.call(10)).closed, 1);
  assert.equal(await isOpen(t.rows, "GONE"), false);
});

Deno.test("pass: a company read whole in one call is a normal full check (closes at once, not too big)", async () => {
  const t = await setup("now() - interval '2 hours'", ["J0", "GONE"], names("J", 0, 30).map((n) => job(n)));
  await t.exec("update companies set edge_too_big = true");
  assert.deepEqual(await t.call(10), { status: "checked", new_jobs: 29, closed: 1 });
  assert.equal(await isOpen(t.rows, "GONE"), false);
  assert.deepEqual(await t.rows("select edge_too_big from companies"), [{ edge_too_big: false }]);
});

Deno.test("pass: a call that lost the company to a later call changes nothing in the pass", async () => {
  const t = await setup("now() - interval '2 hours'", names("J", 0, 60), names("J", 0, 60).map((n) => job(n)));
  const company = await t.db.nextCompany(25, PASS_GAP_SECONDS, PASS_MAX_MINUTES);
  await t.exec("update companies set edge_tried_at = now() + interval '1 second'"); // another call took it
  t.site.budget(2);
  const report = await checkCompany(company!, t.db, t.site.deps, 2, true);
  assert.equal(report.error, "taken by another call");
  assert.deepEqual(await t.rows("select edge_pass_started_at, edge_resume_offset from companies"),
    [{ edge_pass_started_at: null, edge_resume_offset: null }]);
  assert.equal((await t.rows("select count(*)::int as n from workday_edge_pass_ids"))[0].n, 0);
});

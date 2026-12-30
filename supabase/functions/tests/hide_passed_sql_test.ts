// Runs database/migration_step26_hide_passed.sql on PGlite (Postgres in WebAssembly) after the older migrations it needs.
// Checks: the app (anon, authenticated) no longer reads a notice from midnight IST after its last date, on the last date
// it still does; jobs without a last date and the old conditions stay; service_role reads everything; safe twice; the
// rollback lines; today's date is worked out once per query; BSF's hint; what the alert functions do with such a notice.
import assert from "node:assert/strict";
import { migratedDb, readMigration, type Rows } from "./pg_test_db.ts";

const STEP26 = "migration_step26_hide_passed.sql";
const BSF = "https://rectt.bsf.gov.in/recruitment";
const JOBS = ["closed", "day after", "day before", "no date", "of a company switched off", "on the day", "private"];

/** Reads job titles (or whatever the query gives) as one of the app's roles. */
async function readAs(rows: Rows, role: string, sql = "select title from public.jobs order by title") {
  await rows(`set role ${role}`);
  try {
    return (await rows(sql)).map((row) => Object.values(row)[0]);
  } finally {
    await rows("reset role");
  }
}

/** Two government companies (one switched off) and a private one; last dates count from `today` (an SQL date). */
async function jobsDb(today: string) {
  const t = await migratedDb();
  await t.exec(await readMigration("migration_step8_app_read.sql"));
  await t.exec(`alter role service_role bypassrls; -- as on Supabase
    insert into companies (name, ats_type, ats_slug, active) values
      ('PSU', 'psu', 'https://psu.test/', true), ('Off', 'psu', 'https://off.test/', false), ('Private', 'lever', 'private', true),
      ('BSF', 'psu', '${BSF}', true);
    insert into jobs (company_id, external_id, title, apply_url, last_date, is_open)
      select c.id, v.title, v.title, 'https://psu.test/x.pdf', v.last_date, v.is_open
        from (values ('PSU', 'day before', ${today} - 1, true), ('PSU', 'on the day', ${today}, true),
                     ('PSU', 'day after', ${today} + 1, true), ('PSU', 'no date', null, true),
                     ('PSU', 'closed', ${today} + 1, false), ('Off', 'of a company switched off', ${today} + 1, true),
                     ('Private', 'private', null, true)) as v(company, title, last_date, is_open)
        join companies c on c.name = v.company`);
  return t;
}

const INDIA_TODAY = "(now() at time zone 'Asia/Kolkata')::date";
const ANON_BEFORE = ["day after", "day before", "no date", "on the day", "private"];
const without = (list: string[], title: string) => list.filter((one) => one !== title);

Deno.test("step 26: the app no longer reads a notice after its last date; everything else stays; safe twice; rollback", async () => {
  const { rows, exec } = await jobsDb(INDIA_TODAY);
  const sql = await readMigration(STEP26);
  const see = async () => [await readAs(rows, "anon"), await readAs(rows, "authenticated"), await readAs(rows, "service_role")];
  const before = await see();
  assert.deepEqual(before, [ANON_BEFORE, JOBS, JOBS]);
  const stored = await rows("select * from jobs order by id");
  const rules = "select policyname, roles::text, cmd, qual from pg_policies where tablename = 'jobs' order by policyname";

  await exec(sql);
  const after = [without(ANON_BEFORE, "day before"), without(JOBS, "day before"), JOBS];
  assert.deepEqual(await see(), after);
  const once = await rows(rules);
  await exec(sql);
  assert.deepEqual(await see(), after);
  assert.deepEqual(await rows(rules), once);
  assert.deepEqual(once.map((rule) => [rule.policyname, rule.roles, rule.cmd]),
    [["App can read open jobs", "{anon}", "SELECT"], ["Signed-in users can read jobs", "{authenticated}", "SELECT"]]);
  assert.deepEqual(await rows("select * from jobs order by id"), stored, "no row is changed or deleted");

  await rows(`update jobs set last_date = ${INDIA_TODAY} + 10 where title = 'day before'`); // the last date was extended
  assert.deepEqual(await see(), before);
  await rows(`update jobs set last_date = ${INDIA_TODAY} - 1 where title = 'day before'`);

  const rollback = sql.slice(sql.indexOf("-- ROLLBACK"), sql.indexOf("-- 1. Signed-out")).split("\n").slice(1)
    .map((line) => line.replace(/^--/, "")).join("\n");
  assert.equal(rollback.match(/alter policy/g)?.length, 2);
  await exec(rollback);
  assert.deepEqual(await see(), before);
});

Deno.test("step 26: the day changes at midnight in India, not in UTC and not in the connection's time zone", async () => {
  const { rows, exec } = await jobsDb("date '2026-12-28'");
  await exec(`create function public.test_now() returns timestamptz language sql stable
                as $$ select current_setting('test.now')::timestamptz $$;`);
  const sql = await readMigration(STEP26);
  const rule = "(select (now() at time zone 'Asia/Kolkata')::date)";
  assert.equal(sql.split(rule).length, 3, "both rules use the same day");
  await exec(sql.replaceAll(rule, rule.replace("now()", "public.test_now()")));
  const visible: [string, string[]][] = [
    ["2026-12-27T18:29:59Z", ["day after", "day before", "on the day"]], // 27 Dec, 23:59:59 in India
    ["2026-12-27T18:30:00Z", ["day after", "on the day"]], // 28 Dec, 00:00 in India (UTC: still the 27th)
    ["2026-12-28T18:29:59Z", ["day after", "on the day"]], // 28 Dec, 23:59:59 in India
    ["2026-12-28T18:30:00Z", ["day after"]], // 29 Dec, 00:00 in India
    ["2026-12-29T18:30:00Z", []],
  ];
  for (const zone of ["UTC", "Asia/Kolkata", "America/Los_Angeles"]) {
    await rows(`set time zone '${zone}'`);
    for (const [now, titles] of visible) {
      await rows(`set test.now = '${now}'`);
      for (const role of ["anon", "authenticated"]) {
        const seen = await readAs(rows, role, `select title from public.jobs where is_open and last_date is not null
          and title <> 'of a company switched off' order by title`);
        assert.deepEqual(seen, titles, `${now} ${zone} ${role}`);
      }
    }
  }
});

Deno.test("step 26: today's date is worked out once per query, not once per job", async () => {
  const { rows, exec } = await jobsDb(INDIA_TODAY);
  await exec(await readMigration(STEP26));
  const plan = (await readAs(rows, "authenticated", `explain select j.* from public.jobs j join public.companies c
    on c.id = j.company_id where j.is_open and c.active order by first_seen_at desc, j.id desc limit 20`)).join("\n");
  assert.equal(plan.match(/InitPlan/g)?.length, 1, plan);
  assert.ok(!plan.includes("SubPlan"), plan);
  const filter = plan.split("\n").find((line) => line.includes("last_date")) ?? "";
  assert.ok(!/now\(\)|timezone/i.test(filter), filter);
});

Deno.test("step 26: BSF gets its hint only when it has none", async () => {
  const { rows, exec } = await jobsDb(INDIA_TODAY);
  const hint = async () => (await rows("select fetch_filter from companies where ats_slug = $1", [BSF]))[0].fetch_filter;
  await exec(await readMigration(STEP26));
  assert.equal(await hint(), "not:recruitment portal");
  assert.equal((await rows("select count(*)::int as n from companies where fetch_filter is not null"))[0].n, 1);
  await rows("update companies set fetch_filter = 'mine' where ats_slug = $1", [BSF]);
  await exec(await readMigration(STEP26));
  assert.equal(await hint(), "mine");
  assert.ok((await readMigration("migration_step25_more_psus.sql")).includes(`'${BSF}',\n   'not:recruitment portal',`));
});

// Fixed by migration step 27 (no_passed_alerts_sql_test.ts). With step 26 alone: claim_job_alerts (step 14) does not look at last_date. The checkers never queue a
// notice whose last date has passed, so this only happens when midnight IST lies between finding and announcing it.
Deno.test("step 26: known gap: a notice that waited past midnight of its last date is still handed out for alerts", async () => {
  const { rows, exec } = await jobsDb(INDIA_TODAY);
  await exec(await readMigration(STEP26));
  await rows("update jobs set notified_at = now()");
  await rows("update jobs set notified_at = null where title in ('day before', 'on the day')");
  const claimed = (await rows("select title from public.claim_job_alerts()")).map((row) => row.title);
  assert.deepEqual(claimed.sort(), ["day before", "on the day"]);
  assert.ok(!(await readAs(rows, "authenticated")).includes("day before"));
});

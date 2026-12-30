// Runs database/migration_step27_no_passed_alerts.sql and database/fix_step27_live_rows.sql on PGlite (Postgres in
// WebAssembly) after the older migrations they need. Checks: a notice whose last date has passed (India's day) is not
// handed out for phone alerts or emails, but marked as announced; on its last date and without a date it still is; the
// day changes at midnight IST; the rest of both functions is the old text; rights stay; the corrections announce nothing.
import assert from "node:assert/strict";
import { migratedDb, readMigration, type Rows } from "./pg_test_db.ts";

const STEP27 = "migration_step27_no_passed_alerts.sql";
const FIX = "fix_step27_live_rows.sql";
const C = "00000000-0000-0000-0000-0000000000c1";
const A = "00000000-0000-0000-0000-00000000000a"; // a made-up user
const TODAY = "(now() at time zone 'Asia/Kolkata')::date";
const GOOD = ["no date", "today", "tomorrow"];

async function alertDb(sql?: string, today = TODAY) {
  const t = await migratedDb();
  await t.exec(`create schema auth;
    create table auth.users (id uuid primary key, email text, email_confirmed_at timestamptz);
    create function auth.uid() returns uuid language sql stable as $$ select null::uuid $$;
    insert into auth.users values ('${A}', 'a@x.test', now());`);
  await t.exec(await readMigration("migration_step18_user_emails.sql"));
  sql ??= await readMigration(STEP27);
  await t.exec(sql);
  await t.exec(sql); // safe to run twice
  await t.exec(`insert into companies (id, name, ats_type, ats_slug) values ('${C}', 'PSU', 'psu', 'https://psu.test/');
    insert into jobs (company_id, external_id, title, apply_url, last_date, notified_at)
      select '${C}', v.title, v.title, 'https://psu.test/x.pdf', v.day, null
        from (values ('yesterday', ${today} - 1), ('today', ${today}), ('tomorrow', ${today} + 1), ('no date', null)) v(title, day)`);
  return t;
}

const queueAll = (rows: Rows) =>
  rows(`select public.queue_email_alerts((select jsonb_agg(jsonb_build_object('user_id', '${A}', 'company_id', company_id,
          'external_id', external_id)) from jobs)) as n`);
const mailed = async (rows: Rows) =>
  (await rows(`select e->>'title' as title from public.claim_user_email_batches() b, jsonb_array_elements(b.jobs) e order by 1`))
    .map((row) => row.title);

Deno.test("step 27: a notice that has passed is not handed out for alerts, only marked; the others are, once", async () => {
  for (const call of ["select title from public.claim_job_alerts()",
    "select e->>'title' as title from jsonb_array_elements(public.claim_job_alerts_json()) e"]) {
    const { rows } = await alertDb();
    assert.deepEqual((await rows(call)).map((row) => row.title).sort(), GOOD, call);
    assert.equal((await rows("select count(*)::int as n from jobs where notified_at is null"))[0].n, 0);
    assert.deepEqual(await rows(call), []);
  }
});

Deno.test("step 27: emails leave out a notice that passed while it waited; nothing left = no email", async () => {
  const { rows } = await alertDb();
  assert.equal((await queueAll(rows))[0].n, 4);
  assert.deepEqual(await mailed(rows), GOOD);
  assert.equal((await rows("select count(*)::int as n from email_alert_queue where external_id = 'yesterday'"))[0].n, 0);

  await rows("delete from email_alert_queue");
  await rows("delete from email_batches");
  await rows("delete from jobs where title <> 'yesterday'");
  await queueAll(rows);
  assert.deepEqual(await mailed(rows), []);
  assert.equal((await rows("select count(*)::int as n from email_batches"))[0].n, 0, "it costs no place of the daily cap");
});

Deno.test("step 27: the day changes at midnight in India", async () => {
  const sql = await readMigration(STEP27);
  assert.equal(sql.split(TODAY).length, 3, "both functions use the day rule of step 26");
  assert.ok((await readMigration("migration_step26_hide_passed.sql")).includes(`(select ${TODAY})`));
  for (const [now, titles] of [
    ["2026-12-28T18:29:59Z", GOOD], // 23:59:59 IST on the last date
    ["2026-12-28T18:30:00Z", ["no date", "tomorrow"]], // 00:00 IST
  ] as [string, string[]][]) {
    const clock = TODAY.replace("now()", `timestamptz '${now}'`);
    const { rows } = await alertDb(sql.replaceAll(TODAY, clock), "date '2026-12-28'");
    await queueAll(rows);
    assert.deepEqual(await mailed(rows), titles, now);
    assert.deepEqual((await rows("select title from public.claim_job_alerts()")).map((r) => r.title).sort(), titles, now);
  }
});

Deno.test("step 27: apart from the marked line both functions are the old text; only service_role may call them", async () => {
  const body = (sql: string, name: string) =>
    new RegExp(`create or replace function public\\.${name}\\([\\s\\S]*?\\n\\$\\$;`).exec(sql.replaceAll("\r\n", "\n"))![0];
  const step27 = await readMigration(STEP27);
  const claim = body(step27, "claim_job_alerts");
  assert.equal(claim.split("\n").filter((line) => !line.includes("-- step 27")).join("\n"),
    body(await readMigration("migration_step14_workday_edge.sql"), "claim_job_alerts"));
  const batches = body(step27, "claim_user_email_batches");
  assert.equal(batches.replace(/\n[^\n]*-- step 27/, ")"),
    body(await readMigration("migration_step18_user_emails.sql"), "claim_user_email_batches"));
  const { rows } = await alertDb();
  const grants = await rows(`select p.proname, r.rolname, has_function_privilege(r.rolname, p.oid, 'execute') as can
    from pg_proc p cross join pg_roles r where p.proname like 'claim_%' and r.rolname in ('anon', 'authenticated', 'service_role')`);
  assert.equal(grants.length, 9);
  for (const g of grants) assert.equal(g.can, g.rolname === "service_role", `${g.proname} ${g.rolname}`);
});

Deno.test("fix_step27_live_rows: SSC's dates, NTPC's copies closed, nothing announced, safe twice", async () => {
  const { rows, exec } = await alertDb();
  const base = "https://ssc.gov.in/api/attachment/uploads/masterData/NoticeBoards/";
  const ntpc = "https://careers.ntpc.co.in/recruitment/";
  await exec(`delete from jobs; delete from companies;
    insert into companies (name, ats_type, ats_slug) values ('SSC', 'psu', 'https://ssc.test/'), ('NTPC', 'psu', '${ntpc}');
    insert into jobs (company_id, external_id, title, apply_url, last_date, details, notified_at)
      select c.id, v.ext, v.ext, 'https://x.test', v.day::date, v.details, now() - interval '1 day'
        from (values ('SSC', '${base}advertisement_06102026.pdf', '2027-12-31', 'Last date to apply: 31 Dec 2027 | Qualification mentioned: Diploma'),
                     ('SSC', '${base}Notice_of_adv_je_2026.pdf', null, 'Age limit: 30, 32 years (depends on the post)'),
                     ('SSC', '${base}notice_16092026.pdf', null, null), ('SSC', '${base}other.pdf', null, 'x'),
                     ('NTPC', '${ntpc}#20-26', '2027-01-12', 'Last date to apply: 12 Jan 2027'),
                     ('NTPC', '${ntpc}#advertisement-text-assistant-officer-corporate-communication', '2027-01-12', null),
                     ('NTPC', '${ntpc}login.php', '2027-01-07', null)) as v(company, ext, day, details)
        join companies c on c.name = v.company`);
  await exec(await readMigration(FIX));
  const look = "select external_id, title, last_date::text, details, is_open, notified_at from jobs order by external_id collate \"C\"";
  const once = await rows(look);
  assert.deepEqual(once.map((r) => [String(r.external_id).split("/").pop(), r.last_date, r.details, r.is_open]), [
    ["#20-26", "2027-01-12", "Last date to apply: 12 Jan 2027", true],
    ["#advertisement-text-assistant-officer-corporate-communication", "2027-01-12", null, false],
    ["login.php", "2027-01-07", null, false],
    ["Notice_of_adv_je_2026.pdf", "2026-09-22", "Last date to apply: 22 Sep 2026 | Age limit: 30, 32 years (depends on the post)", true],
    ["advertisement_06102026.pdf", "2026-10-21", "Last date to apply: 21 Oct 2026 | Qualification mentioned: Diploma", true],
    ["notice_16092026.pdf", "2026-09-22", "Last date to apply: 22 Sep 2026", true],
    ["other.pdf", null, "x", true],
  ]);
  await exec(await readMigration(FIX));
  assert.deepEqual(await rows(look), once);
  assert.deepEqual(await rows("select * from public.claim_job_alerts()"), []);
});

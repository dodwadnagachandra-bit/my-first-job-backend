// Runs database/schema.sql + migration_step14_workday_edge.sql on PGlite (Postgres compiled to WebAssembly) with
// small stand-ins for Supabase's roles and Vault, and checks the alert queue and the company-picking rules.
// PGlite comes from npm once (cached in downloads\deno_cache), then this runs offline:
//   $env:DENO_DIR="downloads\deno_cache"; downloads\deno\deno.exe test --allow-read --allow-env supabase\functions\tests
// (pg_cron, pg_net and the real Vault are not available here: migration step 15 is not tested.)
import { PGlite } from "npm:@electric-sql/pglite@0.2.17";
import assert from "node:assert/strict";

const root = new URL("../../../", import.meta.url);
const C = "00000000-0000-0000-0000-000000000001";

async function freshDb() {
  const db = new PGlite();
  await db.exec(`
    create role anon; create role authenticated; create role service_role;
    create schema vault;
    create table vault.secrets (id uuid primary key default gen_random_uuid(), name text unique, secret text,
                                description text);
    create view vault.decrypted_secrets as select id, name, secret as decrypted_secret from vault.secrets;
    create function vault.create_secret(new_secret text, new_name text, new_description text) returns uuid
      language sql as $$ insert into vault.secrets (name, secret, description)
                         values (new_name, new_secret, new_description) returning id $$;`);
  await db.exec(await Deno.readTextFile(new URL("database/schema.sql", root)));
  await db.exec(`alter table jobs add column if not exists details text;
                 alter table jobs add column if not exists last_date date;
                 alter table companies drop constraint companies_ats_type_check;`);
  // rows that exist before the migration
  await db.exec(`insert into companies (id, name, ats_type, ats_slug, last_checked_at)
                 values ('${C}', 'Old Co', 'workday', 'a/wd1/A', now() - interval '1 hour');
                 insert into jobs (company_id, external_id, title, apply_url) values ('${C}', 'old', 'Old job', 'u');`);
  const migration = await Deno.readTextFile(new URL("database/migration_step14_workday_edge.sql", root));
  await db.exec(migration);
  await db.exec(migration); // safe to run twice
  const rows = async (sql: string, params: unknown[] = []) =>
    (await db.query(sql, params)).rows as Record<string, unknown>[];
  return { db, rows, exec: (sql: string) => db.exec(sql) };
}

Deno.test("migration: safe twice, one secret, old rows count as announced, only service_role may call", async () => {
  const { rows } = await freshDb();
  assert.equal((await rows("select count(*)::int as n from vault.secrets"))[0].n, 1);
  const secret = (await rows("select secret from vault.secrets"))[0].secret as string;
  assert.equal(secret.length, 64);
  assert.equal((await rows("select notified_at is not null as done from jobs where external_id = 'old'"))[0].done, true);
  assert.equal((await rows("select public.workday_checker_secret_ok($1) as ok", [secret]))[0].ok, true);
  assert.equal((await rows("select public.workday_checker_secret_ok($1) as ok", ["x".repeat(64)]))[0].ok, false);
  assert.equal((await rows("select public.workday_checker_secret_ok(null) as ok"))[0].ok, false);
  const grants = await rows(`select p.proname, r.rolname, has_function_privilege(r.rolname, p.oid, 'execute') as can
    from pg_proc p cross join pg_roles r
    where p.proname in ('claim_job_alerts', 'workday_edge_next_company', 'workday_checker_secret_ok')
      and r.rolname in ('anon', 'authenticated', 'service_role')`);
  assert.equal(grants.length, 9);
  for (const g of grants) assert.equal(g.can, g.rolname === "service_role", `${g.proname} ${g.rolname}`);
});

Deno.test("alert queue: each waiting job is handed out once; closed and very old ones silently", async () => {
  const { rows, exec } = await freshDb();
  await exec(`insert into jobs (company_id, external_id, title, apply_url) values ('${C}', 'baseline', 'B', 'u');`);
  await exec(`insert into jobs (company_id, external_id, title, apply_url, notified_at)
              values ('${C}', 'new1', 'New 1', 'u', null), ('${C}', 'new2', 'New 2', 'u', null);
              insert into jobs (company_id, external_id, title, apply_url, notified_at, is_open)
              values ('${C}', 'closed', 'C', 'u', null, false);
              insert into jobs (company_id, external_id, title, apply_url, notified_at)
              values ('${C}', 'stale', 'S', 'u', null);
              update jobs set alert_queued_at = now() - interval '3 days' where external_id = 'stale';`);
  assert.deepEqual((await rows("select external_id from public.claim_job_alerts()")).map((r) => r.external_id),
    ["new1", "new2"]);
  assert.equal((await rows("select count(*)::int as n from jobs where notified_at is null"))[0].n, 0);
  assert.deepEqual(await rows("select * from public.claim_job_alerts()"), []); // never twice
  // saved again WITHOUT notified_at (like the PC's upsert of a known row): stays announced
  await exec(`insert into jobs (company_id, external_id, title, apply_url) values ('${C}', 'new1', 'New 1b', 'u')
              on conflict (company_id, external_id) do update set title = excluded.title`);
  assert.deepEqual(await rows("select * from public.claim_job_alerts()"), []);
});

Deno.test("alert queue: a job that closed long ago and is open again is announced again", async () => {
  const { rows, exec } = await freshDb();
  // first seen 5 days ago, announced then, closed later
  await exec(`insert into jobs (company_id, external_id, title, apply_url, first_seen_at, notified_at, is_open)
              values ('${C}', 'back', 'Back again', 'u', now() - interval '5 days', now() - interval '5 days', false)`);
  // a checker finds it again: upsert with is_open = true and notified_at = NULL (as the Python and Edge do)
  await exec(`insert into jobs (company_id, external_id, title, apply_url, notified_at)
              values ('${C}', 'back', 'Back again', 'u', null)
              on conflict (company_id, external_id) do update set is_open = true, notified_at = excluded.notified_at`);
  assert.equal((await rows("select alert_queued_at > now() - interval '1 minute' as fresh from jobs where external_id = 'back'"))[0].fresh, true);
  assert.deepEqual((await rows("select external_id from public.claim_job_alerts()")).map((r) => r.external_id), ["back"]);
});

async function pickerDb() {
  const t = await freshDb();
  await t.exec(`delete from companies; insert into companies (name, ats_type, ats_slug, last_checked_at) values
    ('Never', 'workday', 'n/wd1/N', null), ('Fresh', 'workday', 'f/wd1/F', now() - interval '5 minutes'),
    ('Green', 'greenhouse', 'g', null)`);
  const pick = async () => (await t.rows(
    "select name, edge_resume_offset from public.workday_edge_next_company(25, 40)"));
  return { ...t, pick };
}

Deno.test("picker: overdue first, marks it started, skips fresh and non-Workday companies", async () => {
  const { pick, rows } = await pickerDb();
  assert.deepEqual((await pick()).map((r) => r.name), ["Never"]);
  assert.equal((await rows("select edge_tried_at is not null as t from companies where name = 'Never'"))[0].t, true);
  assert.deepEqual(await pick(), []); // Never was just tried, Fresh checked 5 min ago, Green is not Workday
  let failed = false;
  try {
    await rows("update companies set edge_resume_offset = -1 where name = 'Fresh'");
  } catch {
    failed = true;
  }
  assert.ok(failed, "a negative offset is refused");
});

Deno.test("picker: a small company that failed or was cut short once comes back to the Edge after one PC check", async () => {
  const { pick, exec } = await pickerDb();
  // the Edge tried 60 min ago and did not finish (failed / cut short), never checked fully; the PC checked it
  // 30 min ago. Not too big, so the normal 25 minutes apply.
  await exec(`update companies set edge_tried_at = now() - interval '60 minutes', edge_checked_at = null,
              edge_too_big = false, last_checked_at = now() - interval '30 minutes' where name = 'Fresh';
              update companies set active = false where name = 'Never'`);
  assert.deepEqual((await pick()).map((r) => r.name), ["Fresh"]);
});

Deno.test("picker: a too-big company the PC checked last waits 40 minutes", async () => {
  const { pick, exec } = await pickerDb();
  await exec(`update companies set active = false where name = 'Never';
              update companies set edge_too_big = true, edge_tried_at = now() - interval '60 minutes',
              edge_checked_at = null, last_checked_at = now() - interval '30 minutes' where name = 'Fresh'`);
  assert.deepEqual(await pick(), []);
  await exec(`update companies set last_checked_at = now() - interval '41 minutes' where name = 'Fresh'`);
  assert.deepEqual((await pick()).map((r) => r.name), ["Fresh"]);
});

Deno.test("picker: the saved position is kept, unless the PC did a full check after the Edge's last try", async () => {
  const { pick, exec } = await pickerDb();
  await exec(`update companies set active = false where name = 'Never';
              update companies set edge_too_big = true, edge_resume_offset = 60,
              edge_tried_at = now() - interval '30 minutes', last_checked_at = now() - interval '5 hours'
              where name = 'Fresh'`);
  assert.deepEqual(await pick(), [{ name: "Fresh", edge_resume_offset: 60 }]); // PC off: go on where it stopped
  await exec(`update companies set edge_tried_at = now() - interval '2 hours', last_checked_at = now() - interval '50 minutes'
              where name = 'Fresh'`);
  assert.deepEqual(await pick(), [{ name: "Fresh", edge_resume_offset: null }]); // PC checked since: from the top
});

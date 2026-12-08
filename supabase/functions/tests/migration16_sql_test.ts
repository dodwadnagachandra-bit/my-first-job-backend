// Runs database/migration_step16_workday_big.sql (after schema.sql and step 14) on PGlite and checks its SQL on
// its own: rights, the timer in Mumbai, the picker's pass rules and the end-of-pass rules. How checker.ts uses
// these functions over several calls is tested in workday_pass_test.ts. Run (offline once PGlite is cached):
//   $env:DENO_DIR="downloads\deno_cache"; downloads\deno\deno.exe test --allow-read --allow-env supabase\functions\tests
import assert from "node:assert/strict";
import { advanceMinutes, migratedDb, readMigration } from "./pg_test_db.ts";

const A = "00000000-0000-0000-0000-00000000000a";
const B = "00000000-0000-0000-0000-00000000000b";

async function twoCompanies() {
  const t = await migratedDb();
  await t.exec(`insert into companies (id, name, ats_type, ats_slug, last_checked_at) values
    ('${A}', 'Big', 'workday', 'big/wd1/B', now() - interval '2 hours'),
    ('${B}', 'Small', 'workday', 'small/wd1/S', now() - interval '3 hours')`);
  const pick = async () => (await t.rows(
    `select name, edge_resume_offset, edge_pass_started_at is not null as pass,
            to_jsonb(c)->>'edge_tried_at' as tried
     from public.workday_edge_next_company(25, 40, 100, 60) c`));
  return { ...t, pick };
}

Deno.test("migration 16: safe twice, only service_role may call the functions or touch the pass table", async () => {
  const { rows } = await migratedDb();
  const grants = await rows(`select p.proname, r.rolname, has_function_privilege(r.rolname, p.oid, 'execute') as can
    from pg_proc p cross join pg_roles r
    where p.proname in ('workday_edge_next_company', 'workday_edge_pass_save', 'workday_edge_pass_finish',
                        'workday_edge_mark_checked')
      and r.rolname in ('anon', 'authenticated', 'service_role')`);
  assert.equal(grants.length, 12); // one picker only: the old two-argument version is gone
  for (const g of grants) assert.equal(g.can, g.rolname === "service_role", `${g.proname} ${g.rolname}`);
  const table = await rows(`select r.rolname, has_table_privilege(r.rolname, 'public.workday_edge_pass_ids', 'select') as can
    from pg_roles r where r.rolname in ('anon', 'authenticated', 'service_role')`);
  for (const g of table) assert.equal(g.can, g.rolname === "service_role", String(g.rolname));
  assert.equal((await rows(`select relrowsecurity as rls from pg_class where relname = 'workday_edge_pass_ids'`))[0].rls,
    true);
});

Deno.test("migration 16: the timer runs in Mumbai with the Vault secret, once, 150 s timeout", async () => {
  const { rows, exec } = await migratedDb();
  const jobs = await rows("select jobname, schedule, command from cron.job");
  assert.equal(jobs.length, 1); // the file ran twice: still one job
  assert.equal(jobs[0].jobname, "workday-checker");
  assert.equal(jobs[0].schedule, "*/2 * * * *");
  await exec(jobs[0].command as string); // what pg_cron runs every 2 minutes
  const call = (await rows("select url, headers, timeout_milliseconds from net.calls"))[0];
  const secret = (await rows("select secret from vault.secrets where name = 'workday_checker_secret'"))[0].secret;
  const headers = call.headers as Record<string, string>;
  assert.equal(headers["x-region"], "ap-south-1");
  assert.equal(headers["x-checker-secret"], secret);
  assert.equal(headers["Content-Type"], "application/json");
  assert.equal(call.url,
    "https://jycbjzjclojsciozgitd.supabase.co/functions/v1/workday-checker?forceFunctionRegion=ap-south-1");
  assert.equal(call.timeout_milliseconds, 150000);
});

Deno.test("migration 16 on a database with an old resumed scan: the offset is dropped, flags kept", async () => {
  const t = await migratedDb(false);
  await t.exec(`insert into companies (id, name, ats_type, ats_slug, last_checked_at, edge_too_big, edge_resume_offset)
                values ('${A}', 'Big', 'workday', 'big/wd1/B', now(), true, 60)`);
  await t.exec(await readMigration("migration_step16_workday_big.sql"));
  assert.deepEqual(await t.rows("select edge_too_big, edge_resume_offset, edge_pass_started_at from companies"),
    [{ edge_too_big: true, edge_resume_offset: null, edge_pass_started_at: null }]);
  // the older function version calls the picker with its two named arguments: still works
  const old = await t.rows(
    "select name from public.workday_edge_next_company(p_min_age_minutes => 0, p_pc_wait_minutes => 40)");
  assert.equal(old.length, 0); // checked just now (0 -> at least 1 minute)
});

Deno.test("picker: a live pass comes first and goes on after 100 s; then normal companies", async () => {
  const { pick, rows } = await twoCompanies();
  // Big is in a pass started 3 min ago, last tried 2 min ago; Small is more overdue but waits.
  await rows(`update companies set edge_pass_started_at = now() - interval '3 minutes', edge_resume_offset = 120,
              edge_tried_at = now() - interval '2 minutes', edge_too_big = true where id = '${A}'`);
  assert.deepEqual((await pick()).map((r) => [r.name, r.edge_resume_offset, r.pass]), [["Big", 120, true]]);
  assert.deepEqual((await pick()).map((r) => r.name), ["Small"]); // Big just tried
  assert.deepEqual(await pick(), []);
  await rows(`update companies set edge_tried_at = now() - interval '90 seconds' where id = '${A}'`);
  assert.deepEqual(await pick(), []); // 90 s < 100 s: a call that took it late may still be reading it
  await rows(`update companies set edge_tried_at = now() - interval '101 seconds' where id = '${A}'`);
  assert.deepEqual((await pick()).map((r) => r.name), ["Big"]);
});

Deno.test("picker: a live pass goes on even right after a PC check; a pass older than 60 min is dropped", async () => {
  const { pick, rows, exec } = await twoCompanies();
  await exec(`update companies set active = false where id = '${B}';
              update companies set edge_pass_started_at = now() - interval '10 minutes', edge_resume_offset = 80,
              edge_pass_raw_jobs = 50, edge_tried_at = now() - interval '2 minutes', edge_too_big = true,
              last_checked_at = now() - interval '1 minute' where id = '${A}'`);
  assert.deepEqual((await pick()).map((r) => [r.name, r.edge_resume_offset]), [["Big", 80]]);
  // a pass started 61 min ago: dropped by the picker; the company is overdue, so it starts again from the top
  await rows(`update companies set edge_pass_started_at = now() - interval '61 minutes',
              edge_tried_at = now() - interval '30 minutes', last_checked_at = now() - interval '2 hours'
              where id = '${A}'`);
  assert.deepEqual((await pick()).map((r) => [r.name, r.edge_resume_offset, r.pass]), [["Big", null, false]]);
  assert.deepEqual(await rows("select edge_pass_raw_jobs, edge_too_big from companies where id = $1", [A]),
    [{ edge_pass_raw_jobs: null, edge_too_big: true }]);
});

Deno.test("picker: a too-big company the PC checked last no longer waits 40 minutes (Edge takes it over)", async () => {
  const { pick, exec } = await twoCompanies();
  await exec(`update companies set active = false where id = '${B}';
              update companies set edge_too_big = true, edge_checked_at = null, edge_tried_at = now() - interval '1 hour',
              last_checked_at = now() - interval '26 minutes' where id = '${A}'`);
  assert.deepEqual((await pick()).map((r) => r.name), ["Big"]);
});

async function passOn(t: Awaited<ReturnType<typeof twoCompanies>>, lastChecked: string | null) {
  await t.exec(`update companies set active = false where id = '${B}';
                update companies set last_checked_at = ${lastChecked} where id = '${A}'`);
  const tried = (await t.pick())[0].tried as string;
  const save = (newPass: boolean, seen: string[], raw: number, offset: number, ticket = tried) =>
    t.rows(`select public.workday_edge_pass_save($1, $2::timestamptz, $3, $4::text[], $5, $6) as ok`,
      [A, ticket, newPass, seen, raw, offset]).then((r) => r[0].ok);
  const finish = (seen: string[], raw: number, ticket = tried) =>
    t.rows(`select public.workday_edge_pass_finish($1, $2::timestamptz, $3::text[], $4) as a`,
      [A, ticket, seen, raw]).then((r) => r[0].a as Record<string, unknown>);
  return { tried, save, finish };
}

async function openIds(t: { rows: (s: string, p?: unknown[]) => Promise<Record<string, unknown>[]> }) {
  return (await t.rows("select external_id from jobs where company_id = $1 and is_open order by 1", [A]))
    .map((r) => r.external_id);
}

Deno.test("pass functions: a stale ticket changes nothing; a new pass replaces old seen ids", async () => {
  const t = await twoCompanies();
  const { save, finish } = await passOn(t, "now() - interval '2 hours'");
  assert.equal(await save(true, ["x"], 1, 40, "2020-01-01T00:00:00Z"), false);
  assert.equal(await save(false, ["x"], 1, 40), false); // no pass yet: it must start as a new pass
  assert.deepEqual(await finish(["x"], 1), { ok: false }); // no pass to finish
  assert.equal(await save(true, ["x", "y"], 30, 40), true);
  assert.equal(await save(true, ["z"], 5, 20), true); // starting over drops x and y
  assert.deepEqual(await t.rows("select external_id from workday_edge_pass_ids where kind = 'seen'"), [{ external_id: "z" }]);
  assert.deepEqual(await t.rows("select edge_pass_raw_jobs, edge_resume_offset, edge_too_big from companies where id = $1", [A]),
    [{ edge_pass_raw_jobs: 5, edge_resume_offset: 20, edge_too_big: true }]);
});

Deno.test("pass end: closes only jobs missing in two passes in a row, then the company counts as checked", async () => {
  const t = await twoCompanies();
  await t.exec(`insert into jobs (company_id, external_id, title, apply_url) values
    ('${A}', 'keep', 'K', 'u'), ('${A}', 'gone', 'G', 'u'), ('${A}', 'blip', 'B', 'u')`);
  // pass 1 misses 'gone' and 'blip'
  let p = await passOn(t, "now() - interval '2 hours'");
  assert.equal(await p.save(true, ["keep"], 20, 40), true);
  assert.deepEqual(await p.finish([], 3), { ok: true, status: "checked", closed: 0, missing_once: 2 });
  assert.deepEqual(await openIds(t), ["blip", "gone", "keep"]);
  const marks = await t.rows("select last_checked_at = edge_checked_at as same, edge_pass_started_at, edge_resume_offset from companies where id = $1", [A]);
  assert.deepEqual(marks, [{ same: true, edge_pass_started_at: null, edge_resume_offset: null }]);
  assert.equal((await t.rows("select count(*)::int as n from workday_edge_pass_ids where kind = 'seen'"))[0].n, 0);
  // pass 2 sees 'blip' again but still misses 'gone': only 'gone' closes
  await advanceMinutes(t.rows, 30);
  p = await passOn(t, "last_checked_at");
  assert.equal(await p.save(true, ["keep", "blip"], 20, 40), true);
  assert.deepEqual(await p.finish([], 1), { ok: true, status: "checked", closed: 1, missing_once: 0 });
  assert.deepEqual(await openIds(t), ["blip", "keep"]);
});

Deno.test("pass end: a PC check after the last pass makes its missing list void", async () => {
  const t = await twoCompanies();
  await t.exec(`insert into jobs (company_id, external_id, title, apply_url) values ('${A}', 'gone', 'G', 'u')`);
  let p = await passOn(t, "now() - interval '2 hours'");
  await p.save(true, ["other"], 20, 40);
  assert.equal((await p.finish([], 0)).missing_once, 1);
  await advanceMinutes(t.rows, 30);
  await t.rows("update companies set last_checked_at = now() - interval '26 minutes' where id = $1", [A]); // the PC
  p = await passOn(t, "last_checked_at");
  await p.save(true, ["other"], 20, 40);
  assert.deepEqual(await p.finish([], 0), { ok: true, status: "checked", closed: 0, missing_once: 1 });
  assert.deepEqual(await openIds(t), ["gone"]);
});

Deno.test("pass end: first check closes nothing; a pass that saw no job at all is suspicious", async () => {
  const t = await twoCompanies();
  await t.exec(`insert into jobs (company_id, external_id, title, apply_url) values ('${A}', 'stored', 'S', 'u')`);
  let p = await passOn(t, "null");
  await p.save(true, [], 0, 40);
  assert.deepEqual(await p.finish([], 0), { ok: true, status: "checked", closed: 0, missing_once: 0 });
  assert.equal((await t.rows("select last_checked_at is not null as c from companies where id = $1", [A]))[0].c, true);

  await advanceMinutes(t.rows, 30);
  p = await passOn(t, "last_checked_at");
  await p.save(true, [], 0, 40);
  assert.deepEqual(await p.finish([], 0), { ok: true, status: "suspicious_empty", closed: 0, missing_once: 0 });
  const after = await t.rows(`select last_checked_at < now() - interval '29 minutes' as old, edge_pass_started_at,
                              edge_resume_offset from companies where id = $1`, [A]);
  assert.deepEqual(after, [{ old: true, edge_pass_started_at: null, edge_resume_offset: null }]);
  assert.deepEqual(await openIds(t), ["stored"]);
});

Deno.test("one-call full check drops the pass and both id lists", async () => {
  const t = await twoCompanies();
  const p = await passOn(t, "now() - interval '2 hours'");
  await p.save(true, ["a"], 1, 40);
  await t.exec(`insert into workday_edge_pass_ids values ('${A}', 'missing', 'm')`);
  await t.rows("select public.workday_edge_mark_checked($1)", [A]);
  assert.equal((await t.rows("select count(*)::int as n from workday_edge_pass_ids"))[0].n, 0);
  assert.deepEqual(await t.rows(`select edge_too_big, edge_pass_started_at, edge_resume_offset,
                                 edge_checked_at = last_checked_at as same from companies where id = $1`, [A]),
    [{ edge_too_big: false, edge_pass_started_at: null, edge_resume_offset: null, same: true }]);
});

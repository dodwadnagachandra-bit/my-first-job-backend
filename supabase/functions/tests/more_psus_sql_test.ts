// Runs database/migration_step25_more_psus.sql on PGlite (Postgres in WebAssembly) after the older migrations it needs
// (helper pg_test_db.ts, with stand-ins for Vault, pg_cron and pg_net).
// Checks: the new government sources arrive switched off, in three groups, with a website and a hint the reader
// understands; running it twice changes nothing and an existing row keeps its settings; the groups can be switched on and
// off; the new picker (psu_runner, 55 minutes, never-checked companies do not push the others back); the timer; the CSV
// names the same sources; the rollback through step 17.
import assert from "node:assert/strict";
import { MIN_AGE_MINUTES } from "../psu-checker/checker.ts";
import { readHint, readPage } from "../psu-checker/psu_lists.ts";
import { migratedDb, readMigration } from "./pg_test_db.ts";

const STEP25 = "migration_step25_more_psus.sql";
const COUNT = 125;
const GROUPS = [51, 43, 31];

/** Only the "insert into companies ... on conflict (ats_type, ats_slug) do nothing;" statements of a file. */
function companyInserts(sql: string): string[] {
  return sql.match(/insert into companies[\s\S]*?on conflict \(ats_type, ats_slug\) do nothing;/g) ?? [];
}

async function step17Db() {
  const t = await migratedDb();
  await t.exec(await readMigration("migration_step17_psu_edge.sql"));
  await t.exec("alter table companies add column website text");
  for (const insert of companyInserts(await readMigration("migration_step7.sql"))) await t.exec(insert);
  return t;
}

const ALL = "select * from companies order by id";

Deno.test("step 25: the sources arrive switched off, in three groups; safe twice; the old ones stay as they are", async () => {
  const { rows, exec } = await step17Db();
  const before = await rows("select id, name, active, fetch_filter from companies order by id");
  const sql = await readMigration(STEP25);
  await exec(sql);
  const once = await rows(ALL);
  await exec(sql);
  assert.deepEqual(await rows(ALL), once);
  assert.equal((await rows("select count(*)::int as n from cron.job where jobname = 'psu-checker'"))[0].n, 1);

  const known = new Set(before.map((row) => row.id));
  assert.deepEqual(once.filter((row) => known.has(row.id)).map(({ id, name, active, fetch_filter }) =>
    ({ id, name, active, fetch_filter })), before);
  const added = once.filter((row) => !known.has(row.id));
  assert.equal(added.length, COUNT);
  assert.deepEqual([1, 2, 3].map((g) => added.filter((row) => row.psu_group === g).length), GROUPS);
  const names = new Set(before.map((row) => String(row.name).toLowerCase()));
  for (const row of added) {
    const name = String(row.name);
    assert.deepEqual([row.ats_type, row.active, row.last_checked_at], ["psu", false, null], name);
    assert.match(String(row.website), /^([a-z0-9-]+\.)+[a-z]{2,}$/, name);
    assert.match(String(row.ats_slug), /^https:\/\//, name);
    assert.match(String(row.careers_url), /^https:\/\//, name);
    assert.ok(!names.has(name.toLowerCase()), `${name} is there twice`);
    names.add(name.toLowerCase());
  }
  assert.deepEqual(once.filter((row) => row.psu_runner === "edge").map((row) => row.name), ["RailTel"]);
  assert.ok(once.some((row) => row.psu_runner === "pc" && String(row.ats_slug).includes("bel-india.in")));
});

Deno.test("step 25: every hint is understood: known options, patterns and selectors that compile", async () => {
  const { rows, exec } = await step17Db();
  await exec(await readMigration(STEP25));
  const table = "<table><tr><td>1</td><td>Recruitment of Clerks</td></tr></table>";
  for (const row of await rows("select name, fetch_filter from companies where psu_group is not null")) {
    const filter = row.fetch_filter as string | null;
    const hint = readHint(filter);
    if (filter) assert.ok(!/(?:^| ;; )[a-z]+:(?=\S)/.test(hint.wanted ?? ""), `${row.name}: unknown option in ${hint.wanted}`);
    for (const number of [hint.first, hint.days]) assert.ok(number === undefined || /^\d+$/.test(number), String(row.name));
    if (hint.title !== undefined || hint.take !== undefined) assert.ok(hint.box, String(row.name));
    readPage(hint.json ? "[]" : table, "https://psu.test/", filter); // throws for a bad pattern or selector
  }
});

Deno.test("step 25: an existing row keeps its settings; the groups go on and off with one line each", async () => {
  const { rows, exec } = await step17Db();
  await exec(`alter table companies add column psu_group smallint; insert into companies (name, ats_type, ats_slug, active, fetch_filter)
              values ('My UPSC', 'psu', 'https://www.upsc.gov.in/active-examinations/', true, 'mine')`);
  await exec(await readMigration(STEP25));
  const [upsc] = await rows("select name, active, fetch_filter, website, psu_group from companies where website = 'upsc.gov.in'");
  assert.deepEqual(upsc, { name: "My UPSC", active: true, fetch_filter: "mine", website: "upsc.gov.in", psu_group: null });
  const text = await readMigration(STEP25);
  const active = async () => (await rows("select count(*)::int as n from companies where psu_group is not null and active"))[0].n;
  await exec(text.match(/update public\.companies set active = true where psu_group = 1;/)![0]);
  assert.equal(await active(), GROUPS[0] - 1); // 'My UPSC' has no group
  await exec(text.match(/update public\.companies set active = false where psu_group = 1;/)![0]);
  assert.equal(await active(), 0);
  await assert.rejects(rows("update companies set psu_runner = 'phone'"), /psu_runner_check/);
});

Deno.test("step 25: picker: due after 55 min, no PC-only sources, new companies do not push back the ones that wait", async () => {
  const { rows, exec } = await step17Db();
  await exec(await readMigration(STEP25));
  await exec(`delete from companies; insert into companies (name, ats_type, ats_slug, last_checked_at, psu_runner, active) values
    ('New A', 'psu', 'a', null, null, true), ('New B', 'psu', 'b', null, 'edge', true), ('New PC', 'psu', 'c', null, 'pc', true),
    ('Off', 'psu', 'd', null, null, false), ('Workday', 'workday', 'e', null, null, true),
    ('Long ago', 'psu', 'f', now() - interval '2 hours', null, true), ('Due', 'psu', 'g', now() - interval '60 minutes', null, true),
    ('Fresh', 'psu', 'h', now() - interval '50 minutes', null, true)`);
  const pick = async () => (await rows("select name from public.psu_edge_next_company($1)", [MIN_AGE_MINUTES])).map((r) => r.name);
  const order = [];
  for (let name = await pick(); name.length; name = await pick()) order.push(...name);
  assert.deepEqual(order, ["Long ago", "New A", "New B", "Due"]);
  await rows("update companies set edge_tried_at = null where name = 'New B'"); // a company the Edge could not finish
  assert.deepEqual(await pick(), ["New B"]);
  for (const role of ["anon", "authenticated", "service_role"]) {
    const [grant] = await rows("select has_function_privilege($1, 'public.psu_edge_next_company(integer)', 'execute') as can", [role]);
    assert.equal(grant.can, role === "service_role", role);
  }
});

Deno.test("step 25: the timer runs every 2 minutes with the secret; step 17 again brings the old timer back", async () => {
  const { rows, exec } = await step17Db();
  await exec(await readMigration(STEP25));
  const timer = async () => (await rows("select schedule, command from cron.job where jobname = 'psu-checker'"));
  const [job, ...more] = await timer();
  assert.equal(more.length, 0);
  assert.equal(job.schedule, "*/2 * * * *");
  await rows(job.command as string);
  const [call] = await rows("select url, headers, timeout_milliseconds from net.calls");
  const [secret] = await rows("select secret from vault.secrets where name = 'psu_checker_secret'");
  assert.match(String(call.url), /\/functions\/v1\/psu-checker\?forceFunctionRegion=ap-south-1$/);
  assert.equal((call.headers as Record<string, string>)["x-checker-secret"], secret.secret);
  assert.equal(call.timeout_milliseconds, 150000);
  assert.ok((await rows("select 1 from cron.job where jobname = 'workday-checker'")).length === 1, "Workday's timer stays");
  await exec(await readMigration("migration_step17_psu_edge.sql"));
  assert.deepEqual((await timer()).map((j) => j.schedule), ["*/5 * * * *"]);
});

Deno.test("step 25: the migration and data/step25_candidates.csv name the same sources", async () => {
  const { rows, exec } = await step17Db();
  await exec(await readMigration(STEP25));
  const csv = await Deno.readTextFile(new URL("../../../data/step25_candidates.csv", import.meta.url));
  const listed = csv.split(/\r?\n/).map((line) => /^(.*?),(?:"[^"]*"|[^,]*),added,([123]),/.exec(line)).filter((m) => m !== null)
    .map((m) => `${m[2]} ${m[1].replaceAll('"', "")}`);
  const added = await rows("select psu_group, name from companies where psu_group is not null");
  assert.deepEqual(added.map((row) => `${row.psu_group} ${String(row.name)}`).sort(), listed.sort());
});

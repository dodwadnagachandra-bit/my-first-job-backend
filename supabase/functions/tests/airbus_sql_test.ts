// Runs database/migration_step23_airbus.sql on PGlite (Postgres in WebAssembly) after schema.sql, the reader names
// of migration 7, the 222 companies (seed_companies.sql, migrations 6, 7, 13, 19) and migrations 20, 21 and 22,
// with a small stand-in for Supabase's storage.buckets table. Checks: Airbus arrives once as an active Workday
// company with filter India and website airbus.com (51 Workday companies, 235 in all), running it twice changes
// nothing, and a row that already existed keeps its own settings and only gets an empty website filled.
import assert from "node:assert/strict";
import { PGlite } from "npm:@electric-sql/pglite@0.2.17";
import { readMigration } from "./pg_test_db.ts";

const COMPANY_FILES = [
  "seed_companies.sql",
  "migration_step6.sql",
  "migration_step7.sql",
  "migration_step13_more_companies.sql",
  "migration_step19_more_sectors.sql",
];

/** Only the "insert into companies ... on conflict (ats_type, ats_slug) do nothing;" statements of a file. */
function companyInserts(sql: string): string[] {
  return sql.match(/insert into companies[\s\S]*?on conflict \(ats_type, ats_slug\) do nothing;/g) ?? [];
}

async function step22Db() {
  const db = new PGlite();
  await db.exec(`
    create role anon; create role authenticated; create role service_role;
    create schema storage;
    create table storage.buckets (id text primary key, name text not null, public boolean default false,
                                  file_size_limit bigint, allowed_mime_types text[]);`);
  await db.exec(await readMigration("schema.sql"));
  const readerCheck = (await readMigration("migration_step7.sql"))
    .match(/alter table companies drop constraint companies_ats_type_check;[\s\S]*?'psu'\)\);/);
  assert.ok(readerCheck, "reader-name check not found in migration_step7.sql");
  await db.exec(readerCheck[0]);
  for (const file of COMPANY_FILES) {
    for (const insert of companyInserts(await readMigration(file))) await db.exec(insert);
  }
  await db.exec("update companies set active = true"); // all are active today (CLAUDE.md)
  for (const file of ["migration_step20_company_logos.sql", "migration_step21_aerospace.sql",
                      "migration_step22_more_readers.sql"]) {
    await db.exec(await readMigration(file));
  }
  const rows = async (sql: string, params: unknown[] = []) =>
    (await db.query(sql, params)).rows as Record<string, unknown>[];
  return { db, rows };
}

const workdayCount = async (rows: (sql: string) => Promise<Record<string, unknown>[]>) =>
  (await rows("select count(*)::int as n from companies where ats_type = 'workday' and active"))[0].n;

Deno.test("step 23: Airbus arrives once as an active Workday company; safe twice", async () => {
  const { db, rows } = await step22Db();
  assert.equal((await rows("select count(*)::int as n from companies"))[0].n, 234);
  assert.equal(await workdayCount(rows), 50);
  const step23 = await readMigration("migration_step23_airbus.sql");
  await db.exec(step23);
  await db.exec(step23); // safe to run twice
  assert.equal((await rows("select count(*)::int as n from companies"))[0].n, 235);
  assert.equal(await workdayCount(rows), 51);
  const found = await rows(`select name, ats_type, ats_slug, careers_url, fetch_filter, website, active, last_checked_at
                              from companies where name = 'Airbus'`);
  assert.deepEqual(found, [{
    name: "Airbus", ats_type: "workday", ats_slug: "ag/wd3/Airbus", careers_url: "https://ag.wd3.myworkdayjobs.com/Airbus",
    fetch_filter: "India", website: "airbus.com", active: true, last_checked_at: null, // null = first check, no alerts
  }]);
});

Deno.test("step 23: an existing Airbus row keeps its settings; only an empty website is filled", async () => {
  const { db, rows } = await step22Db();
  await db.exec(`insert into companies (name, ats_type, ats_slug, fetch_filter, active)
                 values ('Airbus SE', 'workday', 'ag/wd3/Airbus', null, false)`);
  await db.exec(await readMigration("migration_step23_airbus.sql"));
  const [row] = await rows("select name, fetch_filter, active, website from companies where ats_slug = 'ag/wd3/Airbus'");
  assert.deepEqual(row, { name: "Airbus SE", fetch_filter: null, active: false, website: "airbus.com" });

  await db.exec("update companies set website = 'airbus.example' where ats_slug = 'ag/wd3/Airbus'");
  await db.exec(await readMigration("migration_step23_airbus.sql"));
  const [again] = await rows("select website from companies where ats_slug = 'ag/wd3/Airbus'");
  assert.equal(again.website, "airbus.example"); // a website set by hand stays
});

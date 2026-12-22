// Runs database/migration_step21_aerospace.sql on PGlite (Postgres in WebAssembly) after schema.sql, the reader
// names of migration 7, the company inserts of seed_companies.sql and migrations 6, 7, 13 and 19 (= the 222
// companies) and migration 20 (website column), with a small stand-in for Supabase's storage.buckets table.
// Checks: the 4 new companies arrive with the right reader, filter and website; running it twice changes nothing;
// a row that already existed keeps its own settings and only gets an empty website filled.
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

const NEW_COMPANIES = [
  { name: "The ePlane Company", ats_type: "zoho", ats_slug: "eplane.zohorecruit.in", fetch_filter: null, website: "eplane.ai" },
  { name: "Airbound", ats_type: "ashby", ats_slug: "airbound", fetch_filter: null, website: "airbound.com" },
  { name: "Vecros", ats_type: "zoho", ats_slug: "vecros.zohorecruit.com", fetch_filter: null, website: "vecros.com" },
  { name: "SES", ats_type: "successfactors", ats_slug: "careers.ses.com", fetch_filter: "India", website: "ses.com" },
];

/** Only the "insert into companies ... on conflict (ats_type, ats_slug) do nothing;" statements of a file. */
function companyInserts(sql: string): string[] {
  return sql.match(/insert into companies[\s\S]*?on conflict \(ats_type, ats_slug\) do nothing;/g) ?? [];
}

async function step20Db() {
  const db = new PGlite();
  await db.exec(`
    create role anon; create role authenticated; create role service_role;
    create schema storage;
    create table storage.buckets (id text primary key, name text not null, public boolean default false,
                                  file_size_limit bigint, allowed_mime_types text[]);`);
  await db.exec(await readMigration("schema.sql"));
  // The allowed reader names as of migration 7 (the newest list), so a wrong ats_type in step 21 would fail.
  const readerCheck = (await readMigration("migration_step7.sql"))
    .match(/alter table companies drop constraint companies_ats_type_check;[\s\S]*?'psu'\)\);/);
  assert.ok(readerCheck, "reader-name check not found in migration_step7.sql");
  await db.exec(readerCheck[0]);
  for (const file of COMPANY_FILES) {
    for (const insert of companyInserts(await readMigration(file))) await db.exec(insert);
  }
  await db.exec(await readMigration("migration_step20_company_logos.sql"));
  const rows = async (sql: string, params: unknown[] = []) =>
    (await db.query(sql, params)).rows as Record<string, unknown>[];
  return { db, rows };
}

Deno.test("step 21: the 4 new companies arrive with reader, filter and website; safe twice", async () => {
  const { db, rows } = await step20Db();
  assert.equal((await rows("select count(*)::int as n from companies"))[0].n, 222);
  const step21 = await readMigration("migration_step21_aerospace.sql");
  await db.exec(step21);
  await db.exec(step21); // safe to run twice
  assert.equal((await rows("select count(*)::int as n from companies"))[0].n, 226);

  for (const expected of NEW_COMPANIES) {
    const found = await rows(
      "select name, ats_type, ats_slug, fetch_filter, website, active, careers_url from companies where ats_slug = $1",
      [expected.ats_slug],
    );
    assert.equal(found.length, 1, expected.name);
    const { careers_url, active, ...rest } = found[0];
    assert.deepEqual(rest, expected);
    assert.equal(active, true, `${expected.name} should be active`);
    assert.match(String(careers_url), /^https:\/\//);
  }
  const bad = await rows(`select name, website from companies where website !~ '^([a-z0-9-]+\\.)+[a-z]{2,}$'`);
  assert.deepEqual(bad, []);
});

Deno.test("step 21: an existing row keeps its settings; only an empty website is filled", async () => {
  const { db, rows } = await step20Db();
  // Added by hand before: switched off, own name, no website. Another one with a website set by hand.
  await db.exec(`insert into companies (name, ats_type, ats_slug, careers_url, fetch_filter, active)
                 values ('Airbound (test)', 'ashby', 'airbound', null, 'India', false);
                 insert into companies (name, ats_type, ats_slug, careers_url, fetch_filter, website)
                 values ('SES S.A.', 'successfactors', 'careers.ses.com', null, 'India', 'ses-satellites.com');`);
  await db.exec(await readMigration("migration_step21_aerospace.sql"));

  const [airbound] = await rows("select name, fetch_filter, active, website from companies where ats_slug = 'airbound'");
  assert.deepEqual(airbound, { name: "Airbound (test)", fetch_filter: "India", active: false, website: "airbound.com" });
  const [ses] = await rows("select name, website from companies where ats_slug = 'careers.ses.com'");
  assert.deepEqual(ses, { name: "SES S.A.", website: "ses-satellites.com" });
  assert.equal((await rows("select count(*)::int as n from companies"))[0].n, 226);
});

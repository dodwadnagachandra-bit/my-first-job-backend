// Runs database/migration_step22_more_readers.sql on PGlite (Postgres in WebAssembly) after schema.sql, the reader
// names of migration 7, the 222 companies (seed_companies.sql, migrations 6, 7, 13, 19), migration 20 (website
// column) and migration 21 (4 aerospace companies), with a small stand-in for Supabase's storage.buckets table.
// Checks: the new reader names keka and workable are allowed only after step 22, the 8 companies arrive with the
// right reader, slug, filter and website, running it twice changes nothing, unknown reader names stay refused,
// and a row that already existed keeps its own settings and only gets an empty website filled.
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
  { name: "VyomIC", ats_type: "webpage", ats_slug: "https://www.vyomic.space/careers", fetch_filter: "heading:^Apply Now$", website: "vyomic.space" },
  { name: "Aequs", ats_type: "webpage", ats_slug: "https://www.aequs.com/careers/", fetch_filter: "heading:More Details$", website: "aequs.com" },
  { name: "SatSure", ats_type: "keka", ats_slug: "satsure.keka.com", fetch_filter: null, website: "satsure.co" },
  { name: "Sarla Aviation", ats_type: "keka", ats_slug: "sarlaaviation.keka.com", fetch_filter: null, website: "sarla-aviation.com" },
  { name: "Astrome", ats_type: "workable", ats_slug: "570068", fetch_filter: null, website: "astrome.co" },
  { name: "CropIn", ats_type: "keka", ats_slug: "cropinhrms.keka.com", fetch_filter: null, website: "cropin.com" },
  { name: "Exponent Energy", ats_type: "keka", ats_slug: "exponentenergy.keka.com", fetch_filter: null, website: "exponent.energy" },
  { name: "Teachmint", ats_type: "keka", ats_slug: "teachmint.keka.com", fetch_filter: null, website: "teachmint.com" },
];

/** Only the "insert into companies ... on conflict (ats_type, ats_slug) do nothing;" statements of a file. */
function companyInserts(sql: string): string[] {
  return sql.match(/insert into companies[\s\S]*?on conflict \(ats_type, ats_slug\) do nothing;/g) ?? [];
}

async function step21Db() {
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
  await db.exec(await readMigration("migration_step20_company_logos.sql"));
  await db.exec(await readMigration("migration_step21_aerospace.sql"));
  const rows = async (sql: string, params: unknown[] = []) =>
    (await db.query(sql, params)).rows as Record<string, unknown>[];
  return { db, rows };
}

const insertReader = (ats: string) =>
  `insert into companies (name, ats_type, ats_slug) values ('Reader test ${ats}', '${ats}', 'test-${ats}')`;

Deno.test("step 22: keka and workable are refused before and allowed after; other names stay refused", async () => {
  const { db } = await step21Db();
  await assert.rejects(db.exec(insertReader("keka")), /companies_ats_type_check/);
  await assert.rejects(db.exec(insertReader("workable")), /companies_ats_type_check/);
  await db.exec(await readMigration("migration_step22_more_readers.sql"));
  await db.exec(insertReader("keka"));
  await db.exec(insertReader("workable"));
  await assert.rejects(db.exec(insertReader("darwinbox")), /companies_ats_type_check/);
});

Deno.test("step 22: the 8 companies arrive with reader, filter and website; safe twice", async () => {
  const { db, rows } = await step21Db();
  assert.equal((await rows("select count(*)::int as n from companies"))[0].n, 226);
  const step22 = await readMigration("migration_step22_more_readers.sql");
  await db.exec(step22);
  await db.exec(step22); // safe to run twice
  assert.equal((await rows("select count(*)::int as n from companies"))[0].n, 234);

  for (const expected of NEW_COMPANIES) {
    const found = await rows(
      `select name, ats_type, ats_slug, fetch_filter, website, active, careers_url from companies
        where ats_type = $1 and ats_slug = $2`,
      [expected.ats_type, expected.ats_slug],
    );
    assert.equal(found.length, 1, expected.name);
    const { careers_url, active, ...rest } = found[0];
    assert.deepEqual(rest, expected);
    assert.equal(active, true, `${expected.name} should be active`);
    assert.match(String(careers_url), /^https:\/\//);
  }
  const bad = await rows(`select name, website from companies where website !~ '^([a-z0-9-]+\\.)+[a-z]{2,}$'`);
  assert.deepEqual(bad, []);
  // the old webpage company keeps its plain filter
  const [genc] = await rows("select fetch_filter from companies where name = 'Cognizant GenC'");
  assert.equal(genc.fetch_filter, "apply|register|drive|batch");
});

Deno.test("step 22: an existing row keeps its settings; only an empty website is filled", async () => {
  const { db, rows } = await step21Db();
  await db.exec(await readMigration("migration_step22_more_readers.sql").then((sql) =>
    sql.slice(0, sql.indexOf("-- 2. The companies."))
  )); // only the reader list, so the hand-made rows below can use keka
  await db.exec(`insert into companies (name, ats_type, ats_slug, fetch_filter, active)
                 values ('Teachmint (test)', 'keka', 'teachmint.keka.com', 'India', false);
                 insert into companies (name, ats_type, ats_slug, website)
                 values ('SatSure Ltd', 'keka', 'satsure.keka.com', 'satsure.ai');`);
  await db.exec(await readMigration("migration_step22_more_readers.sql"));

  const [teachmint] = await rows(
    "select name, fetch_filter, active, website from companies where ats_slug = 'teachmint.keka.com'");
  assert.deepEqual(teachmint, { name: "Teachmint (test)", fetch_filter: "India", active: false, website: "teachmint.com" });
  const [satsure] = await rows("select name, website from companies where ats_slug = 'satsure.keka.com'");
  assert.deepEqual(satsure, { name: "SatSure Ltd", website: "satsure.ai" });
  assert.equal((await rows("select count(*)::int as n from companies"))[0].n, 234);
});

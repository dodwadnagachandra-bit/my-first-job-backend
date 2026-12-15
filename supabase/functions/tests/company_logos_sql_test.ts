// Runs database/migration_step20_company_logos.sql on PGlite (Postgres in WebAssembly) after schema.sql and the
// company inserts of seed_companies.sql and migrations 6, 7, 13 and 19 (= the 222 companies), with a small stand-in
// for Supabase's storage.buckets table. Checks: every company gets a website in the right format, the bucket is
// public, hand-made websites stay, the format checks refuse bad values, and the app roles can read the new columns.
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

async function logoDb() {
  const db = new PGlite();
  await db.exec(`
    create role anon; create role authenticated; create role service_role;
    create schema storage;
    create table storage.buckets (id text primary key, name text not null, public boolean default false,
                                  file_size_limit bigint, allowed_mime_types text[]);`);
  await db.exec(await readMigration("schema.sql"));
  // The reader names of migrations 6 and 7 are not the point here.
  await db.exec("alter table companies drop constraint companies_ats_type_check;");
  for (const file of COMPANY_FILES) {
    const inserts = companyInserts(await readMigration(file));
    assert.ok(inserts.length > 0, `no company insert found in ${file}`);
    for (const insert of inserts) await db.exec(insert);
  }
  await db.exec("update companies set active = true"); // all 222 are active today (CLAUDE.md)
  const rows = async (sql: string, params: unknown[] = []) =>
    (await db.query(sql, params)).rows as Record<string, unknown>[];
  return { db, rows };
}

Deno.test("step 20: all 222 companies get a website in the right format; safe twice", async () => {
  const { db, rows } = await logoDb();
  assert.equal((await rows("select count(*)::int as n from companies"))[0].n, 222);
  const step20 = await readMigration("migration_step20_company_logos.sql");
  await db.exec(step20);
  await db.exec(step20); // safe to run twice

  const missing = await rows("select name from companies where website is null order by name");
  assert.deepEqual(missing.map((r) => r.name), []);
  const bad = await rows(`select name, website from companies where website !~ '^([a-z0-9-]+\\.)+[a-z]{2,}$'
    or website ~ '(myworkdayjobs|eightfold|successfactors|zohorecruit|oraclecloud|greenhouse|ashbyhq|ripplehire)'
    or website ~ '(^|\\.)lever\\.co$'`);
  assert.deepEqual(bad, []);
  const pick = async (name: string) => (await rows("select website from companies where name = $1", [name]))[0].website;
  assert.equal(await pick("Bosch"), "bosch.com");
  assert.equal(await pick("MSD"), "msd.com");
  assert.equal(await pick("Tata Steel"), "tatasteel.com");
  assert.equal(await pick("DRDO"), "drdo.gov.in");
  assert.equal(await pick("Lowe's India"), "lowes.com");
  assert.equal((await rows("select count(*)::int as n from companies where logo_url is not null"))[0].n, 0);
  // the temporary list is gone again
  assert.equal((await rows("select to_regclass('pg_temp.company_websites') is null as gone"))[0].gone, true);
});

Deno.test("step 20: a public bucket for the logos, images only, made once", async () => {
  const { db, rows } = await logoDb();
  const step20 = await readMigration("migration_step20_company_logos.sql");
  await db.exec(step20);
  await db.exec(step20);
  const buckets = await rows("select id, public, file_size_limit::int as size, allowed_mime_types from storage.buckets");
  assert.equal(buckets.length, 1);
  assert.equal(buckets[0].id, "company-logos");
  assert.equal(buckets[0].public, true);
  assert.equal(buckets[0].size, 524288);
  assert.ok((buckets[0].allowed_mime_types as string[]).includes("image/png"));
  assert.ok(!(buckets[0].allowed_mime_types as string[]).some((t) => t.includes("svg") || t.includes("html")));
});

Deno.test("step 20: run again, the bucket gets its settings back (public, size limit, image types)", async () => {
  const { db, rows } = await logoDb();
  const step20 = await readMigration("migration_step20_company_logos.sql");
  await db.exec(step20);
  await db.exec(`update storage.buckets set public = false, file_size_limit = 1,
    allowed_mime_types = array['image/svg+xml'] where id = 'company-logos'`);
  await db.exec(step20);
  const [bucket] = await rows("select public, file_size_limit::int as size, allowed_mime_types from storage.buckets");
  assert.equal(bucket.public, true);
  assert.equal(bucket.size, 524288);
  assert.ok((bucket.allowed_mime_types as string[]).includes("image/png"));
  assert.ok(!(bucket.allowed_mime_types as string[]).includes("image/svg+xml"));
});

Deno.test("step 20: a website fixed by hand stays; a changed slug is found by name", async () => {
  const { db, rows } = await logoDb();
  await db.exec(`alter table companies add column website text;
    update companies set website = 'bosch.in' where name = 'Bosch';
    update companies set ats_slug = 'new/wd5/Moved' where name = 'Nike';`);
  await db.exec(await readMigration("migration_step20_company_logos.sql"));
  const pick = async (name: string) => (await rows("select website from companies where name = $1", [name]))[0].website;
  assert.equal(await pick("Bosch"), "bosch.in");
  assert.equal(await pick("Nike"), "nike.com");
});

Deno.test("step 20: the format checks refuse links, upper case and non-https logos", async () => {
  const { db } = await logoDb();
  await db.exec(await readMigration("migration_step20_company_logos.sql"));
  for (const sql of [
    "update companies set website = 'https://bosch.com' where name = 'Bosch'",
    "update companies set website = 'Bosch.com' where name = 'Bosch'",
    "update companies set website = 'bosch.com/in' where name = 'Bosch'",
    "update companies set website = 'localhost' where name = 'Bosch'",
    "update companies set logo_url = 'http://x.supabase.co/a.png' where name = 'Bosch'",
    "update companies set logo_url = 'javascript:alert(1)' where name = 'Bosch'",
  ]) {
    await assert.rejects(db.exec(sql), /check constraint/, sql);
  }
  await db.exec("update companies set logo_url = 'https://x.supabase.co/storage/v1/object/public/company-logos/a.png?v=1' where name = 'Bosch'");
});

Deno.test("step 20: anon and signed-in users can read website and logo_url (table grants, no column list)", async () => {
  const { db, rows } = await logoDb();
  await db.exec(await readMigration("migration_step8_app_read.sql"));
  await db.exec(await readMigration("migration_step20_company_logos.sql"));
  const can = await rows(`select r.rolname, c.col,
      has_column_privilege(r.rolname, 'public.companies', c.col, 'select') as ok,
      has_column_privilege(r.rolname, 'public.companies', c.col, 'update') as can_write
    from pg_roles r cross join (values ('website'), ('logo_url')) as c(col)
    where r.rolname in ('anon', 'authenticated')`);
  assert.equal(can.length, 4);
  for (const row of can) {
    assert.equal(row.ok, true, `${row.rolname} ${row.col}`);
    assert.equal(row.can_write, false, `${row.rolname} ${row.col}`);
  }
});

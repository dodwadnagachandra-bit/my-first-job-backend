// Test helper (not a test file): a PGlite database (Postgres in WebAssembly) with schema.sql and the Workday
// migrations 14 + 16 applied, small stand-ins for Supabase's roles, Vault, pg_cron and pg_net, and PgDb, a
// CheckerDb that talks to it like RestDb talks to PostgREST (same SQL functions), so checker.ts can be tested
// against the real migration SQL. PGlite comes from npm once (cached in downloads\deno_cache), then runs offline.
import { PGlite } from "npm:@electric-sql/pglite@0.2.17";
import type { CheckerDb, Company, CompanyEdgeFields, PassFinish } from "../workday-checker/db.ts";
import type { Job } from "../workday-checker/workday.ts";

const root = new URL("../../../", import.meta.url);

export async function readMigration(name: string): Promise<string> {
  const sql = await Deno.readTextFile(new URL(`database/${name}`, root));
  // pg_cron and pg_net are not in PGlite: their stand-ins are made below instead.
  return sql.replace(/^create extension if not exists pg_(cron|net)\b.*$/gim, "");
}

export type Rows = (sql: string, params?: unknown[]) => Promise<Record<string, unknown>[]>;

/** Fresh database; withStep16 = false stops after migration 14 (to test what step 16 changes). */
export async function migratedDb(withStep16 = true) {
  const db = new PGlite();
  await db.exec(`
    create role anon; create role authenticated; create role service_role;
    create schema vault;
    create table vault.secrets (id uuid primary key default gen_random_uuid(), name text unique, secret text,
                                description text);
    create view vault.decrypted_secrets as select id, name, secret as decrypted_secret from vault.secrets;
    create function vault.create_secret(new_secret text, new_name text, new_description text) returns uuid
      language sql as $$ insert into vault.secrets (name, secret, description)
                         values (new_name, new_secret, new_description) returning id $$;
    create schema cron;
    create table cron.job (jobid bigserial primary key, jobname text, schedule text, command text);
    create function cron.schedule(job_name text, schedule text, command text) returns bigint
      language sql as $$ insert into cron.job (jobname, schedule, command) values (job_name, schedule, command)
                         returning jobid $$;
    create function cron.unschedule(job_id bigint) returns boolean
      language sql as $$ delete from cron.job where jobid = job_id returning true $$;
    create schema net;
    create table net.calls (url text, body jsonb, headers jsonb, timeout_milliseconds integer);
    create function net.http_post(url text, body jsonb default '{}', params jsonb default '{}',
                                  headers jsonb default '{}', timeout_milliseconds integer default 5000)
      returns bigint language sql as $$ insert into net.calls values (url, body, headers, timeout_milliseconds);
                                       select 1::bigint $$;`);
  await db.exec(await Deno.readTextFile(new URL("database/schema.sql", root)));
  await db.exec(`alter table jobs add column if not exists details text;
                 alter table jobs add column if not exists last_date date;
                 alter table companies drop constraint companies_ats_type_check;`);
  await db.exec(await readMigration("migration_step14_workday_edge.sql"));
  if (withStep16) {
    const step16 = await readMigration("migration_step16_workday_big.sql");
    await db.exec(step16);
    await db.exec(step16); // safe to run twice
  }
  const rows: Rows = async (sql, params = []) => (await db.query(sql, params)).rows as Record<string, unknown>[];
  return { db, rows, exec: (sql: string) => db.exec(sql) };
}

/** Moves the company clock: every timestamp of the Edge bookkeeping (and the jobs' alert stamps) gets older. */
export async function advanceMinutes(rows: Rows, minutes: number) {
  const shift = `interval '${minutes} minutes'`;
  await rows(`update companies set last_checked_at = last_checked_at - ${shift},
              edge_tried_at = edge_tried_at - ${shift}, edge_checked_at = edge_checked_at - ${shift},
              edge_pass_started_at = edge_pass_started_at - ${shift}`);
}

/** CheckerDb on PGlite: the same SQL functions as RestDb, plain SQL where RestDb uses PostgREST tables. */
export class PgDb implements CheckerDb {
  constructor(private rows: Rows) {}

  async secretOk(secret: string) {
    return (await this.rows("select public.workday_checker_secret_ok($1) as ok", [secret]))[0].ok === true;
  }

  async nextCompany(minAgeMinutes: number, passGapSeconds: number, passMaxMinutes: number) {
    // to_jsonb gives timestamps as text with microseconds, like PostgREST (edge_tried_at is the pass ticket)
    const found = await this.rows(
      `select to_jsonb(c) as row from public.workday_edge_next_company(p_min_age_minutes => $1,
         p_pass_gap_seconds => $2, p_pass_max_minutes => $3) c`, [minAgeMinutes, passGapSeconds, passMaxMinutes]);
    return found.length ? found[0].row as Company : null;
  }

  async openJobIds(companyId: string) {
    const found = await this.rows("select external_id from jobs where company_id = $1 and is_open", [companyId]);
    return new Set(found.map((r) => r.external_id as string));
  }

  async saveJobs(companyId: string, jobs: Job[], alert: boolean) {
    // like PostgREST's merge-duplicates upsert in RestDb: every sent column is written; notified_at only if alert
    const unique = new Map<string, Job>();
    for (const job of jobs) if (!unique.has(job.external_id)) unique.set(job.external_id, job);
    for (const job of unique.values()) {
      await this.rows(
        `insert into jobs (company_id, external_id, title, location, apply_url, posted_at, is_open
                           ${alert ? ", notified_at" : ""})
         values ($1, $2, $3, $4, $5, $6, true ${alert ? ", null" : ""})
         on conflict (company_id, external_id) do update set title = excluded.title, location = excluded.location,
           apply_url = excluded.apply_url, posted_at = excluded.posted_at, is_open = true
           ${alert ? ", notified_at = excluded.notified_at" : ""}`,
        [companyId, job.external_id, job.title, job.location, job.url, job.posted_at],
      );
    }
  }

  async markClosed(companyId: string, externalIds: Iterable<string>) {
    const ids = [...externalIds];
    if (ids.length === 0) return;
    await this.rows(
      "update jobs set is_open = false where company_id = $1 and external_id in (select jsonb_array_elements_text($2::jsonb))",
      [companyId, JSON.stringify(ids)]);
  }

  async markChecked(companyId: string) {
    await this.rows("select public.workday_edge_mark_checked($1)", [companyId]);
  }

  async updateCompany(companyId: string, fields: CompanyEdgeFields) {
    if ("edge_tried_at" in fields) await this.rows("update companies set edge_tried_at = null where id = $1", [companyId]);
  }

  async savePass(companyId: string, triedAt: string | null, newPass: boolean, seenIds: string[], rawJobs: number,
    nextOffset: number) {
    const found = await this.rows(
      `select public.workday_edge_pass_save($1, $2::timestamptz, $3,
         array(select jsonb_array_elements_text($4::jsonb)), $5, $6) as ok`,
      [companyId, triedAt, newPass, JSON.stringify(seenIds), rawJobs, nextOffset]);
    return found[0].ok === true;
  }

  async finishPass(companyId: string, triedAt: string | null, seenIds: string[], rawJobs: number) {
    const found = await this.rows(
      `select public.workday_edge_pass_finish($1, $2::timestamptz,
         array(select jsonb_array_elements_text($3::jsonb)), $4) as answer`,
      [companyId, triedAt, JSON.stringify(seenIds), rawJobs]);
    return found[0].answer as PassFinish;
  }
}

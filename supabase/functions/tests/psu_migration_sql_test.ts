// Runs database/migration_step17_psu_edge.sql on PGlite (Postgres in WebAssembly) after schema.sql and the
// migrations 14 + 16 (helper pg_test_db.ts, with stand-ins for Vault, pg_cron and pg_net), and checks the PSU
// company picker, the secret, who may call the functions, the timer, and a whole PSU check (checker.ts) against the
// real SQL: alert queue rows, closed notices, and the marks the PC backup reads. Offline once PGlite is cached.
import assert from "node:assert/strict";
import { checkCompany } from "../psu-checker/checker.ts";
import type { CheckerDb, Company } from "../psu-checker/db.ts";
import type { Job, PsuDeps, StoredNotice } from "../psu-checker/psu.ts";
import { migratedDb, readMigration, type Rows } from "./pg_test_db.ts";

async function psuDb() {
  const t = await migratedDb();
  const step17 = await readMigration("migration_step17_psu_edge.sql");
  await t.exec(step17);
  await t.exec(step17); // safe to run twice
  await t.exec(`delete from companies; insert into companies (name, ats_type, ats_slug, last_checked_at) values
    ('Never', 'psu', 'https://n.test/', null), ('Fresh', 'psu', 'https://f.test/', now() - interval '5 minutes'),
    ('Old', 'psu', 'https://o.test/', now() - interval '2 hours'), ('Wd', 'workday', 'w/wd1/W', null),
    ('BEL', 'psu', 'https://bel-india.in/job-notifications/', null)`);
  const pick = async () => (await t.rows("select name from public.psu_edge_next_company(25)")).map((r) => r.name);
  return { ...t, pick };
}

Deno.test("step 17: safe twice, its own secret, only service_role may call the functions", async () => {
  const { rows } = await psuDb();
  const secrets = await rows("select name, secret from vault.secrets order by name");
  assert.deepEqual(secrets.map((s) => s.name), ["psu_checker_secret", "workday_checker_secret"]);
  const psu = secrets[0].secret as string;
  assert.equal(psu.length, 64);
  assert.notEqual(psu, secrets[1].secret);
  assert.equal((await rows("select public.psu_checker_secret_ok($1) as ok", [psu]))[0].ok, true);
  assert.equal((await rows("select public.psu_checker_secret_ok($1) as ok", [secrets[1].secret]))[0].ok, false);
  assert.equal((await rows("select public.psu_checker_secret_ok(null) as ok"))[0].ok, false);
  const grants = await rows(`select p.proname, r.rolname, has_function_privilege(r.rolname, p.oid, 'execute') as can
    from pg_proc p cross join pg_roles r
    where p.proname in ('psu_edge_next_company', 'psu_checker_secret_ok')
      and r.rolname in ('anon', 'authenticated', 'service_role')`);
  assert.equal(grants.length, 6);
  for (const g of grants) assert.equal(g.can, g.rolname === "service_role", `${g.proname} ${g.rolname}`);
});

Deno.test("step 17: the timer calls psu-checker every 5 min in Mumbai with the secret; Workday's timer stays", async () => {
  const { rows } = await psuDb();
  const jobs = await rows("select jobname, schedule, command from cron.job order by jobname");
  assert.deepEqual(jobs.map((j) => j.jobname), ["psu-checker", "workday-checker"]);
  assert.equal(jobs[0].schedule, "*/5 * * * *");
  await rows(jobs[0].command as string); // what pg_cron runs: one call through the net.http_post stand-in
  const [call] = await rows("select url, headers, timeout_milliseconds from net.calls");
  const secret = (await rows("select secret from vault.secrets where name = 'psu_checker_secret'"))[0].secret;
  assert.equal(call.url, "https://jycbjzjclojsciozgitd.supabase.co/functions/v1/psu-checker?forceFunctionRegion=ap-south-1");
  assert.deepEqual(call.headers, { "Content-Type": "application/json", "x-region": "ap-south-1", "x-checker-secret": secret });
  assert.equal(call.timeout_milliseconds, 150000);
});

Deno.test("picker: most overdue PSU first, marks it tried, skips fresh, Workday and BEL", async () => {
  const { pick, rows } = await psuDb();
  assert.deepEqual(await pick(), ["Never"]); // BEL (never checked, first by name) is left to the PC
  assert.deepEqual(await pick(), ["Old"]);
  assert.deepEqual(await pick(), []); // Fresh was checked 5 min ago; Wd is not a PSU
  assert.equal((await rows("select count(*)::int as n from companies where edge_tried_at is not null"))[0].n, 2);
  // a company the Edge could not finish (edge_tried_at cleared) is due again at once
  await rows("update companies set edge_tried_at = null where name = 'Old'");
  assert.deepEqual(await pick(), ["Old"]);
  // a failed one (BEL) waits 25 min after its try
  await rows("update companies set edge_tried_at = now() - interval '26 minutes' where name = 'Never'");
  assert.deepEqual(await pick(), ["Never"]);
  assert.equal((await rows("select edge_tried_at is null as untouched from companies where name = 'BEL'"))[0].untouched,
    true);
});

Deno.test("step 17 header: the query for stopped calls (546) and CPU per company runs and finds them", async () => {
  const { rows, exec } = await psuDb();
  const sql = await Deno.readTextFile(new URL("../../../database/migration_step17_psu_edge.sql", import.meta.url));
  const lines = sql.split(/\r?\n/);
  const start = lines.findIndex((l) => l.startsWith("-- Calls Supabase stopped"));
  const end = lines.findIndex((l, i) => i > start && l.includes("order by r.created desc;"));
  const query = lines.slice(start + 1, end + 1).map((l) => l.replace(/^--/, "")).join("\n");
  await exec(`create table net._http_response (id bigserial, status_code integer, content text,
                                              created timestamptz default now());
    insert into net._http_response (status_code, content) values
      (546, 'worker limit (not JSON)'),
      (200, '{"cpu_ms": 1650, "companies": [{"name": "ISRO", "status": "checked", "cpu_ms": 1400},
                                            {"name": "SCL", "status": "checked", "cpu_ms": 30}]}'),
      (200, '{"checked": 1, "companies": [{"name": "Some Workday", "status": "checked"}]}')`);
  const found = await rows(query.replace(/;\s*$/, ""));
  assert.deepEqual(found.map((r) => [r.status_code, r.company, r.cpu_ms]).sort(),
    [[200, "ISRO", 1400], [546, null, null]]);
});

/** CheckerDb on PGlite: plain SQL where RestDb uses PostgREST (same columns, same upsert rule). */
class PgPsuDb implements CheckerDb {
  constructor(private rows: Rows) {}
  async secretOk(secret: string) {
    return (await this.rows("select public.psu_checker_secret_ok($1) as ok", [secret]))[0].ok === true;
  }
  async nextCompany(minAgeMinutes: number) {
    const found = await this.rows("select to_jsonb(c) as row from public.psu_edge_next_company($1) c", [minAgeMinutes]);
    return found.length ? found[0].row as Company : null;
  }
  async getNotices(companyId: string) {
    const found = await this.rows(
      "select external_id, is_open, details, last_date::text from jobs where company_id = $1", [companyId]);
    return new Map(found.map((r) => [r.external_id as string, r as unknown as StoredNotice]));
  }
  async saveNotices(companyId: string, jobs: Job[], alert: boolean) {
    for (const job of jobs) {
      await this.rows(
        `insert into jobs (company_id, external_id, title, location, apply_url, posted_at, is_open, details, last_date
                           ${alert ? ", notified_at" : ""})
         values ($1, $2, $3, $4, $5, $6, true, $7, $8 ${alert ? ", null" : ""})
         on conflict (company_id, external_id) do update set title = excluded.title, location = excluded.location,
           apply_url = excluded.apply_url, posted_at = excluded.posted_at, is_open = true, details = excluded.details,
           last_date = excluded.last_date ${alert ? ", notified_at = excluded.notified_at" : ""}`,
        [companyId, job.external_id, job.title, job.location, job.url, job.posted_at, job.details || null,
          job.last_date || null],
      );
    }
  }
  async markClosed(companyId: string, ids: Iterable<string>) {
    await this.rows("update jobs set is_open = false where company_id = $1 and external_id = any($2::text[])",
      [companyId, [...ids]]);
  }
  async markChecked(companyId: string, edgeChecked: boolean) {
    await this.rows(`update companies set last_checked_at = now() ${edgeChecked ? ", edge_checked_at = now()" : ""}
                     where id = $1`, [companyId]);
  }
  async freeCompany(companyId: string) {
    await this.rows("update companies set edge_tried_at = null where id = $1", [companyId]);
  }
}

function deps(notices: string[]): PsuDeps {
  const html = notices.map((n) => `<li><a href="${n}.pdf">Recruitment of Engineers ${n}</a></li>`).join("");
  return {
    download: () => Promise.resolve(["https://n.test/", new TextEncoder().encode(`<ul>${html}</ul>`)]),
    pdfText: () => Promise.reject(new Error("not used")),
    readNotice: () => Promise.resolve(["Diploma. Last date 20.12.2099", "2099-12-20", false]),
    sleep: () => Promise.resolve(),
    log: () => {},
    mayOpen: () => true,
    work: (task) => task(),
    now: new Date("2099-06-01T06:00:00Z"),
  };
}

Deno.test("whole PSU check on the real SQL: baseline announced, new notices queued once, closed ones kept", async () => {
  const { rows } = await psuDb();
  const db = new PgPsuDb(rows);
  const company = (await db.nextCompany(25))!;
  assert.equal(company.name, "Never");
  await checkCompany(company, db, deps(["a", "b"]));
  // first check: stored as already announced; the company is marked checked by the Edge (the PC skips it)
  assert.deepEqual(await rows("select * from public.claim_job_alerts()"), []);
  const marks = (await rows(`select last_checked_at is not null as checked, edge_checked_at is not null as edge
                             from companies where name = 'Never'`))[0];
  assert.deepEqual(marks, { checked: true, edge: true });
  const again = { ...company, last_checked_at: "2099-01-01" };
  await checkCompany(again, db, deps(["b", "c"]));
  const claimed = await rows("select external_id, details, last_date::text from public.claim_job_alerts()");
  assert.equal(claimed.length, 1);
  assert.match(claimed[0].external_id as string, /c\.pdf$/);
  assert.equal(claimed[0].last_date, "2099-12-20");
  assert.match(claimed[0].details as string, /Diploma/);
  assert.deepEqual(await rows("select * from public.claim_job_alerts()"), []); // never twice
  const open = await rows("select external_id, is_open from jobs order by external_id");
  assert.deepEqual(open.map((r) => r.is_open), [false, true, true]); // a.pdf left the page: closed, kept
  // a.pdf comes back (the page was only half loaded): open again, but the alert queue and its trigger stay quiet
  const stamps = () => rows("select external_id, notified_at::text, alert_queued_at::text from jobs order by external_id");
  const before = await stamps();
  await checkCompany(again, db, deps(["a", "b", "c"]));
  assert.deepEqual((await rows("select is_open from jobs")).map((r) => r.is_open), [true, true, true]);
  assert.deepEqual(await stamps(), before);
  assert.deepEqual(await rows("select * from public.claim_job_alerts()"), []);
});

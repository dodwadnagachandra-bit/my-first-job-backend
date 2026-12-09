// Runs database/migration_step18_user_emails.sql (per-user alert emails) on PGlite (Postgres in WebAssembly) after
// schema.sql and migrations 14 + 16 (helper pg_test_db.ts), with a small stand-in for Supabase Auth (auth.users,
// auth.uid()). Checks who may call what, the app's own-row rule for user_settings, and the queue rules: opt-out,
// one email per user per cooldown, the daily cap, failed / skipped / unfinished emails, 48 h expiry, closed jobs.
// Offline once PGlite is cached:
//   $env:DENO_DIR="downloads\deno_cache"; downloads\deno\deno.exe test --allow-read --allow-env supabase\functions\tests
import assert from "node:assert/strict";
import { migratedDb, readMigration, type Rows } from "./pg_test_db.ts";

const C = "00000000-0000-0000-0000-0000000000c1";
const A = "00000000-0000-0000-0000-00000000000a"; // King-like user, email alerts on (no settings row)
const B = "00000000-0000-0000-0000-00000000000b"; // second user, on
const OFF = "00000000-0000-0000-0000-0000000000ff"; // switched email alerts off
const NOMAIL = "00000000-0000-0000-0000-0000000000e0"; // no confirmed address

async function emailDb() {
  const t = await migratedDb();
  await t.exec(`
    create schema auth;
    create table auth.users (id uuid primary key, email text, email_confirmed_at timestamptz);
    create function auth.uid() returns uuid language sql stable
      as $$ select nullif(current_setting('request.jwt.claim.sub', true), '')::uuid $$;
    grant usage on schema auth to anon, authenticated, service_role;
    insert into auth.users values
      ('${A}', 'a@x.test', now()), ('${B}', 'b@x.test', now()), ('${OFF}', 'off@x.test', now()),
      ('${NOMAIL}', 'nomail@x.test', null);
    insert into companies (id, name, ats_type, ats_slug) values ('${C}', 'Acme', 'greenhouse', 'acme');
    insert into jobs (company_id, external_id, title, location, apply_url) values
      ('${C}', 'j1', 'Engineer', 'Pune', 'https://x.test/1'), ('${C}', 'j2', 'Analyst', 'Delhi', 'https://x.test/2'),
      ('${C}', 'j3', 'Designer', null, 'https://x.test/3');`);
  const step18 = await readMigration("migration_step18_user_emails.sql");
  await t.exec(step18);
  await t.exec(step18); // safe to run twice
  await t.exec(`insert into user_settings (user_id, email_alerts) values ('${OFF}', false)`);
  return t;
}

function items(...pairs: [string, string][]) {
  return JSON.stringify(pairs.map(([user_id, external_id]) => ({ user_id, company_id: C, external_id })));
}

async function queue(rows: Rows, ...pairs: [string, string][]) {
  return (await rows("select public.queue_email_alerts($1::jsonb) as n", [items(...pairs)]))[0].n as number;
}

/** The claim's answer (one row per email) as one row per job, in the email's order. */
async function claim(rows: Rows, cooldown = 60, cap = 90, maxBatches = 30, maxJobs = 100) {
  return await rows(
    `select c.batch_id, c.user_id, c.email, e.j->>'company_name' as company_name, e.j->>'external_id' as external_id,
            e.j->>'title' as title
     from public.claim_user_email_batches($1, $2, 48, $3, $4) c
     cross join lateral jsonb_array_elements(c.jobs) with ordinality as e(j, n)
     order by c.batch_id, e.n`, [cooldown, cap, maxBatches, maxJobs]);
}

async function finish(rows: Rows, batchId: unknown, outcome: string) {
  return (await rows("select public.finish_user_email_batch($1, $2) as ok", [batchId, outcome]))[0].ok;
}

/** Moves the email clock: every batch was handed out `minutes` earlier. */
async function olderBatches(rows: Rows, minutes: number) {
  await rows(`update email_batches set claimed_at = claimed_at - interval '${minutes} minutes'`);
}

Deno.test("step 18: only service_role may call the functions; the app cannot see the queue", async () => {
  const { rows } = await emailDb();
  const grants = await rows(`select p.proname, r.rolname, has_function_privilege(r.rolname, p.oid, 'execute') as can
    from pg_proc p cross join pg_roles r
    where p.proname in ('queue_email_alerts', 'claim_user_email_batches', 'finish_user_email_batch',
                        'claim_job_alerts_json')
      and r.rolname in ('anon', 'authenticated', 'service_role')`);
  assert.equal(grants.length, 12); // one claim_user_email_batches only (the 4-argument draft is dropped)
  for (const g of grants) assert.equal(g.can, g.rolname === "service_role", `${g.proname} ${g.rolname}`);
  const tables = await rows(`select t.name, r.rolname,
      has_table_privilege(r.rolname, 'public.' || t.name, 'select') as can_read,
      has_table_privilege(r.rolname, 'public.' || t.name, 'insert,update,delete') as can_write
    from (values ('email_alert_queue'), ('email_batches'), ('user_settings')) t(name)
    cross join pg_roles r where r.rolname in ('anon', 'authenticated', 'service_role')`);
  const can = Object.fromEntries(tables.map((t) => [`${t.name} ${t.rolname}`, [t.can_read, t.can_write]]));
  assert.deepEqual(can, {
    "email_alert_queue anon": [false, false], "email_alert_queue authenticated": [false, false],
    "email_alert_queue service_role": [true, false],
    "email_batches anon": [false, false], "email_batches authenticated": [false, false],
    "email_batches service_role": [true, false],
    "user_settings anon": [false, false], "user_settings authenticated": [true, true],
    "user_settings service_role": [true, false],
  });
});

Deno.test("user_settings: a signed-in user reads and changes only their own row", async () => {
  const { rows, exec } = await emailDb();
  await exec(`set role authenticated; select set_config('request.jwt.claim.sub', '${A}', false);`);
  try {
    await rows("insert into user_settings (email_alerts) values (false)"); // user_id defaults to the caller
    assert.deepEqual(await rows("select user_id, email_alerts from user_settings"), [{ user_id: A, email_alerts: false }]);
    // the app's upsert: on (user_id) do update
    await rows(`insert into user_settings (user_id, email_alerts) values ($1, true)
                on conflict (user_id) do update set user_id = excluded.user_id, email_alerts = excluded.email_alerts`, [A]);
    assert.deepEqual(await rows("select email_alerts from user_settings"), [{ email_alerts: true }]);
    await assert.rejects(rows("insert into user_settings (user_id, email_alerts) values ($1, false)", [B]));
    await assert.rejects(rows("update user_settings set user_id = $1", [B]));
    await rows("update user_settings set email_alerts = true where user_id = $1", [OFF]); // not visible: no change
  } finally {
    await exec("reset role;");
  }
  assert.equal((await rows("select email_alerts from user_settings where user_id = $1", [OFF]))[0].email_alerts, false);
});

Deno.test("queue: only users with email alerts on and a confirmed address, only open jobs, each pair once", async () => {
  const { rows } = await emailDb();
  await rows("update jobs set is_open = false where external_id = 'j3'");
  assert.equal(await queue(rows, [A, "j1"], [A, "j1"], [OFF, "j1"], [NOMAIL, "j1"], [B, "j3"], [B, "nope"], [B, "j2"]), 2);
  assert.equal(await queue(rows, [A, "j1"]), 0); // already waiting
  assert.equal((await rows("select public.queue_email_alerts(null) as n"))[0].n, 0);
  assert.equal((await rows(`select public.queue_email_alerts('{}'::jsonb) as n`))[0].n, 0);
  assert.deepEqual(await rows("select user_id, external_id from email_alert_queue order by user_id"),
    [{ user_id: A, external_id: "j1" }, { user_id: B, external_id: "j2" }]);
});

Deno.test("claim: one email per user with all their jobs, then nothing for that user until the cooldown passed", async () => {
  const { rows } = await emailDb();
  await queue(rows, [A, "j1"], [A, "j2"], [B, "j2"]);
  const first = await claim(rows);
  assert.equal(first.length, 3);
  const byUser = new Map<unknown, Record<string, unknown>[]>();
  for (const r of first) byUser.set(r.user_id, [...(byUser.get(r.user_id) ?? []), r]);
  assert.deepEqual([...byUser.keys()].sort(), [A, B]);
  // same company and queued together: by title (Analyst, Engineer); the address comes from auth.users
  assert.deepEqual(byUser.get(A)!.map((r) => [r.email, r.company_name, r.external_id]),
    [["a@x.test", "Acme", "j2"], ["a@x.test", "Acme", "j1"]]);
  assert.equal(new Set(byUser.get(A)!.map((r) => r.batch_id)).size, 1); // one email for A's two jobs
  assert.equal(byUser.get(B)![0].email, "b@x.test");
  assert.deepEqual(await claim(rows), []); // nothing handed out twice
  for (const batch of new Set(first.map((r) => r.batch_id))) assert.equal(await finish(rows, batch, "sent"), true);
  assert.equal((await rows("select count(*)::int as n from email_alert_queue"))[0].n, 0);

  await queue(rows, [A, "j3"]);
  await olderBatches(rows, 30);
  assert.deepEqual(await claim(rows), []); // A's last email is 30 min old: wait
  await olderBatches(rows, 31);
  assert.deepEqual((await claim(rows)).map((r) => [r.user_id, r.external_id]), [[A, "j3"]]);
  assert.deepEqual((await rows("select count(*)::int as n from email_batches where sent_at is not null"))[0], { n: 2 });
});

Deno.test("failed email: jobs go back and wait for the cooldown; skipped: back at once; neither twice in the cap", async () => {
  const { rows } = await emailDb();
  await queue(rows, [A, "j1"], [B, "j1"]);
  const batches = await claim(rows);
  const batchOf = (u: string) => batches.find((r) => r.user_id === u)!.batch_id;
  assert.equal(await finish(rows, batchOf(A), "failed"), true);
  assert.equal(await finish(rows, batchOf(B), "skipped"), true);
  assert.equal(await finish(rows, batchOf(A), "sent"), false); // already finished
  await assert.rejects(rows("select public.finish_user_email_batch($1, 'maybe')", [batchOf(A)]));
  // B was never tried: due again now. A failed: waits for the cooldown (no retry every run).
  assert.deepEqual((await claim(rows)).map((r) => r.user_id), [B]);
  await olderBatches(rows, 61);
  assert.deepEqual((await claim(rows)).map((r) => [r.user_id, r.external_id]), [[A, "j1"]]);
  // emails counted for the cap: B's (being sent) and A's second try; not the failed or skipped ones
  assert.equal((await rows(`select count(*)::int as n from email_batches where failed_at is null`))[0].n, 2);
});

Deno.test("daily cap: no more emails once the cap is reached in 24 hours; the rest wait", async () => {
  const { rows } = await emailDb();
  await rows("insert into auth.users values ('00000000-0000-0000-0000-00000000000c', 'c@x.test', now())");
  const U3 = "00000000-0000-0000-0000-00000000000c";
  await queue(rows, [A, "j1"], [B, "j1"], [U3, "j1"]);
  await rows("update email_alert_queue set queued_at = now() - interval '1 hour' where user_id = $1", [U3]);
  const first = await claim(rows, 60, 2);
  assert.deepEqual(first.map((r) => r.user_id).sort(), [A, U3].sort()); // longest waiting first
  for (const b of new Set(first.map((r) => r.batch_id))) await finish(rows, b, "sent");
  assert.deepEqual(await claim(rows, 60, 2), []); // B waits: 2 emails in the last 24 h
  await olderBatches(rows, 23 * 60);
  assert.deepEqual(await claim(rows, 60, 2), []);
  await olderBatches(rows, 61);
  assert.deepEqual((await claim(rows, 60, 2)).map((r) => r.user_id), [B]);
  // p_max_batches limits one call too
  await queue(rows, [A, "j2"], [U3, "j2"]);
  assert.equal((await claim(rows, 60, 90, 1)).length, 1);
  assert.deepEqual(await claim(rows, 60, 0), []);
});

Deno.test("tidy-up: closed, too old and switched-off jobs are dropped; an unfinished email counts as sent", async () => {
  const { rows } = await emailDb();
  await queue(rows, [A, "j1"], [A, "j2"], [B, "j1"], [B, "j3"]);
  await rows("update email_alert_queue set queued_at = now() - interval '49 hours' where external_id = 'j2'");
  await rows("update jobs set is_open = false where external_id = 'j3'");
  await rows("insert into user_settings (user_id, email_alerts) values ($1, false)", [B]);
  const got = await claim(rows);
  assert.deepEqual(got.map((r) => [r.user_id, r.external_id]), [[A, "j1"]]);
  assert.equal((await rows("select count(*)::int as n from email_alert_queue where batch_id is null"))[0].n, 0);
  // the run stopped after claiming: one hour later the email counts as sent (never sent twice)
  await olderBatches(rows, 61);
  await queue(rows, [A, "j3"]); // closed: not queued
  assert.deepEqual(await claim(rows), []);
  assert.equal(await finish(rows, got[0].batch_id, "failed"), false); // too late: already counted as sent
  assert.equal((await rows("select count(*)::int as n from email_alert_queue"))[0].n, 0);
  assert.equal((await rows("select count(*)::int as n from email_batches where sent_at is not null"))[0].n, 1);
});

Deno.test("deleted account: its waiting jobs go, its emails still count for the daily cap", async () => {
  const { rows } = await emailDb();
  await queue(rows, [A, "j1"], [B, "j1"]);
  const got = await claim(rows, 60, 3);
  for (const b of new Set(got.map((r) => r.batch_id))) await finish(rows, b, "sent");
  await queue(rows, [A, "j2"]);
  await rows("delete from auth.users where id = $1", [A]);
  assert.equal((await rows("select count(*)::int as n from email_alert_queue"))[0].n, 0);
  assert.deepEqual((await rows("select user_id from email_batches order by user_id nulls first")).map((r) => r.user_id),
    [null, B]);
  await queue(rows, [B, "j2"]);
  await olderBatches(rows, 61);
  assert.equal((await claim(rows, 60, 2)).length, 0); // A's and B's emails still fill the cap of 2
});

Deno.test("big batch: one answer row per email, at most p_max_jobs jobs, the rest wait for the next email", async () => {
  const { rows } = await emailDb();
  await rows(`insert into jobs (company_id, external_id, title, apply_url)
              select $1, 'big' || g, 'Job ' || g, 'https://x.test/b' || g from generate_series(1, 105) g`, [C]);
  await rows(`insert into email_alert_queue (user_id, company_id, external_id, queued_at)
              select $1, $2, 'big' || g, now() - make_interval(secs => 200 - g) from generate_series(1, 105) g`, [A, C]);
  const answer = await rows("select batch_id, jsonb_array_length(jobs) as n, jobs_left, jobs from public.claim_user_email_batches()");
  assert.equal(answer.length, 1); // one row per email, whatever the number of jobs
  assert.deepEqual([answer[0].n, answer[0].jobs_left], [100, 5]);
  const first = (answer[0].jobs as Record<string, unknown>[])[0];
  assert.deepEqual(Object.keys(first).sort(), ["apply_url", "company_id", "company_name", "details", "external_id",
    "last_date", "location", "posted_at", "title"]);
  const ids = new Set((answer[0].jobs as Record<string, unknown>[]).map((j) => j.external_id));
  assert.ok(ids.has("big1") && ids.has("big100") && !ids.has("big101")); // the longest waiting go first
  assert.equal((await rows("select job_count from email_batches"))[0].job_count, 100);
  assert.equal(await finish(rows, answer[0].batch_id, "sent"), true);
  assert.equal((await rows("select count(*)::int as n from email_alert_queue where batch_id is null"))[0].n, 5);
  await olderBatches(rows, 61);
  const next = await rows("select jsonb_array_length(jobs) as n, jobs_left from public.claim_user_email_batches()");
  assert.deepEqual(next, [{ n: 5, jobs_left: 0 }]);
});

Deno.test("order: users whose last email failed go after the others", async () => {
  const { rows } = await emailDb();
  await queue(rows, [A, "j1"], [B, "j1"]);
  await rows("update email_alert_queue set queued_at = now() - interval '2 hours' where user_id = $1", [B]);
  await rows(`insert into email_batches (user_id, claimed_at, failed_at)
              values ($1, now() - interval '2 hours', now() - interval '2 hours')`, [B]);
  // B waited longer, but B's last email failed (for example an address Resend refuses): A first
  assert.deepEqual((await claim(rows, 60, 90, 1)).map((r) => r.user_id), [A]);
  assert.deepEqual((await claim(rows, 60, 90, 1)).map((r) => r.user_id), [B]);
});

Deno.test("48 hours count from when the job's alert started, not from when it was queued", async () => {
  const { rows } = await emailDb();
  await queue(rows, [A, "j1"], [A, "j2"]);
  await rows("update jobs set alert_queued_at = now() - interval '49 hours' where external_id = 'j1'");
  await rows("update jobs set alert_queued_at = null, first_seen_at = now() - interval '50 hours' where external_id = 'j2'");
  assert.deepEqual(await claim(rows), []);
  assert.equal((await rows("select count(*)::int as n from email_alert_queue"))[0].n, 0);
});

Deno.test("claim_job_alerts_json: the same jobs and order as claim_job_alerts, as one JSON array, once", async () => {
  const { rows } = await emailDb();
  await rows(`insert into jobs (company_id, external_id, title, apply_url, notified_at)
              select $1, 'w' || g, 'Waiting ' || g, 'https://x.test/w' || g, null from generate_series(1, 3) g`, [C]);
  const [answer] = await rows("select public.claim_job_alerts_json(48) as a");
  const jobs = answer.a as Record<string, unknown>[];
  assert.deepEqual(jobs.map((j) => j.external_id), ["w1", "w2", "w3"]);
  assert.equal(jobs[0].company_name, "Acme");
  assert.ok(!("ordinality" in jobs[0]));
  assert.deepEqual((await rows("select public.claim_job_alerts_json() as a"))[0].a, []); // never twice
});
-- My First Job: step 17 - government companies (PSU notices) are checked by the Supabase Edge Function
-- `psu-checker` every 5 minutes; King's PC stays the backup (like Workday, steps 14 + 15).
-- Run in the Supabase SQL editor AFTER migrations 14-16 and AFTER deploying the Edge Function
-- `psu-checker` (JWT verification OFF). Safe to run twice.
--
-- 1. Reuses the columns of step 14: companies.edge_tried_at (the Edge last STARTED the company) and
--    companies.edge_checked_at (the Edge last checked it FULLY; the PC then skips it for 45 minutes), and the alert
--    queue (jobs.notified_at): the Edge stores notices to announce with notified_at = NULL; first-check and closed
--    notices get the default now() (= already announced). The next Python run sends the email + push.
-- 2. psu_edge_next_company: the most overdue active PSU company, marked as started. Secret key only.
--    BEL (bel-india.in) is left out on purpose: its certificate chain is incomplete and the Edge runtime refuses
--    it, so BEL stays with King's PC only.
-- 3. A NEW random secret in Vault ("psu_checker_secret") and psu_checker_secret_ok. Why not reuse
--    workday_checker_secret: each timer can then be changed, renewed or switched off alone, and a leaked secret
--    starts only one of the two checkers. Nobody ever sees or types it.
-- 4. The timer (pg_cron job 'psu-checker'): every 5 minutes, region Mumbai (ap-south-1: the PSU sites answered
--    from there in the test), with the secret header.
--
-- SWITCH OFF (the PC then takes the PSUs over by itself within 45 minutes):
--   select cron.unschedule('psu-checker');
-- SWITCH ON again: run this whole file again.
-- See the last calls:  select * from cron.job_run_details
--                      where jobid = (select jobid from cron.job where jobname = 'psu-checker')
--                      order by start_time desc limit 10;
-- See the function's answers (summary JSON):  select id, status_code, content, created
--                      from net._http_response order by created desc limit 10;
-- Calls Supabase stopped, and the computing time per company (cpu_ms is an estimate, limit about 2000 per call):
--   select r.created, r.status_code, c->>'name' as company, c->>'status' as status, (c->>'cpu_ms')::int as cpu_ms,
--          case when r.status_code = 200 then (r.content::jsonb)->>'cpu_ms' end as call_cpu_ms
--   from net._http_response r
--   left join lateral jsonb_array_elements(
--     case when r.status_code = 200 then (r.content::jsonb)->'companies' else '[]'::jsonb end) c on true
--   where r.created > now() - interval '1 day' and (r.status_code <> 200 or (c->>'cpu_ms')::int > 1000)
--   order by r.created desc;
-- status_code 546 = Supabase stopped the call because it used too much CPU or memory ("WORKER_LIMIT"); the
-- company it was on keeps no marks and is tried again after 25 min (the PC checks it meanwhile). If 546 comes
-- back again and again, lower PDF_LIMIT_MS / CPU_BUDGET_MS in supabase/functions/psu-checker/checker.ts.
-- (net._http_response also holds the workday-checker's answers; this query shows both.)

-- 1. Column notes (the columns themselves come from step 14) ---------------------------------------------------
comment on column public.companies.edge_tried_at is
  'Edge checker (workday-checker or psu-checker) last STARTED this company; it waits 25 min before trying it again.';
comment on column public.companies.edge_checked_at is
  'Edge checker last checked this company FULLY. The PC run skips Workday and PSU companies checked here recently.';

-- 2. psu_edge_next_company: the most overdue active PSU company, or no row.
--    Due = not checked by anyone (PC or Edge) for p_min_age_minutes AND not started by the Edge for as long (so a
--    company that failed does not block the queue; the PC checks such a company as usual, as it never gets
--    edge_checked_at). BEL is never handed out (see below). A company the Edge could not finish for
--    lack of time gets edge_tried_at = NULL from the Edge, so the next call goes on with it.
--    Marks it as started (edge_tried_at) in the same statement; SKIP LOCKED keeps two overlapping calls from
--    taking the same company.
create or replace function public.psu_edge_next_company(p_min_age_minutes integer default 25)
returns setof public.companies
language sql
security invoker
set search_path = ''
as $$
  update public.companies c
  set edge_tried_at = now()
  where c.id = (
    select d.id
    from public.companies d
    where d.ats_type = 'psu'
      and d.active
      -- BEL's site sends an incomplete certificate chain that the Edge runtime refuses ("invalid peer
      -- certificate"); it would fail every 25 minutes. The PC checks BEL (it never gets edge_checked_at).
      and d.ats_slug not ilike '%bel-india.in%'
      and (d.last_checked_at is null
           or d.last_checked_at < now() - make_interval(mins => greatest(coalesce(p_min_age_minutes, 25), 1)))
      and (d.edge_tried_at is null
           or d.edge_tried_at < now() - make_interval(mins => greatest(coalesce(p_min_age_minutes, 25), 1)))
    order by d.last_checked_at asc nulls first, d.name
    limit 1
    for update skip locked
  )
  returning c.*;
$$;

comment on function public.psu_edge_next_company(integer) is
  'Edge checker psu-checker: takes the most overdue PSU company and marks it started. Secret key only.';

-- 3. The timer's secret, kept in Vault (encrypted). Made only once; running this file again keeps it.
--    Two random UUIDs = 244 random bits.
do $$
begin
  if not exists (select 1 from vault.secrets where name = 'psu_checker_secret') then
    perform vault.create_secret(
      replace(gen_random_uuid()::text || gen_random_uuid()::text, '-', ''),
      'psu_checker_secret',
      'Header x-checker-secret that pg_cron sends to the Edge Function psu-checker');
  end if;
end $$;

-- psu_checker_secret_ok: true when the header the Edge Function received is the Vault secret.
-- security definer: the secret key's role cannot read Vault itself; this function can, and only answers yes/no.
create or replace function public.psu_checker_secret_ok(p_secret text)
returns boolean
language sql
stable
security definer
set search_path = ''
as $$
  select coalesce(length(p_secret) between 32 and 200, false)
     and exists (select 1 from vault.decrypted_secrets s
                 where s.name = 'psu_checker_secret' and s.decrypted_secret = p_secret);
$$;

comment on function public.psu_checker_secret_ok(text) is
  'Edge Function psu-checker: is this the timer''s secret? Secret key only.';

-- Who may call the functions: only the backend (secret key = service_role). New functions are callable by
-- everyone by default, so take that away first.
revoke execute on function public.psu_edge_next_company(integer) from public, anon, authenticated;
revoke execute on function public.psu_checker_secret_ok(text) from public, anon, authenticated;
grant execute on function public.psu_edge_next_company(integer) to service_role;
grant execute on function public.psu_checker_secret_ok(text) to service_role;

-- 4. The timer ------------------------------------------------------------------------------------------------
-- Every 5 minutes: one call checks companies for at most ~90 seconds (1 second between requests to a site);
-- 15 companies, each due 25 minutes after its last check, so each is checked about every 25-30 minutes.
create extension if not exists pg_cron with schema pg_catalog;
create extension if not exists pg_net with schema extensions;

-- Remove an older copy of the job, then add it again (keeps this file safe to run twice).
select cron.unschedule(jobid) from cron.job where jobname = 'psu-checker';

select cron.schedule(
  'psu-checker',
  '*/5 * * * *',
  $job$
  select net.http_post(
    -- the region twice (header + query parameter, as supabase-js and migration 16 do): Mumbai, not Seoul
    url := 'https://jycbjzjclojsciozgitd.supabase.co/functions/v1/psu-checker?forceFunctionRegion=ap-south-1',
    headers := jsonb_build_object(
      'Content-Type', 'application/json',
      'x-region', 'ap-south-1',
      'x-checker-secret', (select decrypted_secret from vault.decrypted_secrets
                           where name = 'psu_checker_secret')),
    body := '{}'::jsonb,
    -- the function answers after up to ~100 s; pg_net's default (5 s) would log every call as a timeout
    timeout_milliseconds := 150000
  );
  $job$
);

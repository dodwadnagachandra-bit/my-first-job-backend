-- My First Job: step 14 - Workday checks move to a Supabase Edge Function; alerts go through one shared queue.
-- Run in the Supabase SQL editor. Safe to run twice. Run BEFORE deploying the Edge Function `workday-checker`,
-- then run migration_step15_workday_timer.sql (the timer) AFTER deploying it.
--
-- 1. jobs.notified_at = when the job's alert (email + push) was handed out. NULL = alert still to send.
--    The Edge Function stores new jobs with notified_at = NULL; every Python run (GitHub every 15 min, King's PC
--    every 30 min) claims the waiting jobs with claim_job_alerts() and sends ONE digest email + push for them.
--    The default is now(), so a row written without this column (old Python code, first-check rows, closed
--    notices) counts as already announced. Existing rows get now() too when the column is added.
--    jobs.alert_queued_at = when the alert started waiting (set by a trigger each time notified_at becomes NULL,
--    also for a job that closed and came back), so "too old to announce" counts from then, not from first_seen_at.
-- 2. companies.edge_tried_at / edge_checked_at / edge_resume_offset / edge_too_big: the Edge checker's own
--    bookkeeping. edge_checked_at tells the PC "Supabase checked this company fully", so the PC skips it (PC = backup).
-- 3. Functions, callable ONLY with the secret key (service_role): claim_job_alerts, workday_edge_next_company,
--    workday_checker_secret_ok.
-- 4. A random secret in Supabase Vault ("workday_checker_secret"). The timer sends it in a header and the Edge
--    Function checks it, so nobody else can start the checker. It is made here; no person ever sees or types it.

-- 1. Alert queue --------------------------------------------------------------------------------------------
alter table public.jobs add column if not exists notified_at timestamptz default now();
comment on column public.jobs.notified_at is
  'When the alert for this job was sent (claimed). NULL = alert waiting; claim_job_alerts() hands it out once.';

alter table public.jobs add column if not exists alert_queued_at timestamptz;
comment on column public.jobs.alert_queued_at is
  'When this job''s alert started waiting (notified_at became NULL). Set by trigger jobs_alert_queued.';

-- Small index: only the waiting rows (normally a handful).
create index if not exists jobs_alert_waiting_idx on public.jobs (alert_queued_at) where notified_at is null;

-- Stamps alert_queued_at whenever a job is put in the queue: inserted with notified_at NULL, or an announced job
-- set back to NULL (a job that closed and is open again is announced again, as before the queue existed).
-- A job that is already waiting keeps its first stamp.
create or replace function public.jobs_stamp_alert_queued()
returns trigger
language plpgsql
set search_path = ''
as $$
begin
  if new.notified_at is null and (tg_op = 'INSERT' or old.notified_at is not null) then
    new.alert_queued_at := now();
  end if;
  return new;
end;
$$;

drop trigger if exists jobs_alert_queued on public.jobs;
create trigger jobs_alert_queued
  before insert or update of notified_at on public.jobs
  for each row execute function public.jobs_stamp_alert_queued();

revoke execute on function public.jobs_stamp_alert_queued() from public, anon, authenticated;

-- 2. Edge checker bookkeeping ------------------------------------------------------------------------------
alter table public.companies add column if not exists edge_tried_at timestamptz;
alter table public.companies add column if not exists edge_checked_at timestamptz;
alter table public.companies add column if not exists edge_resume_offset integer;
alter table public.companies add column if not exists edge_too_big boolean not null default false;
comment on column public.companies.edge_too_big is
  'The Edge started this company with (nearly) a whole call and still could not finish it. Cleared by a full Edge check.';
comment on column public.companies.edge_tried_at is
  'Edge checker (workday-checker) last STARTED this company; it waits 25 min before trying it again.';
comment on column public.companies.edge_checked_at is
  'Edge checker last checked this company FULLY. The PC run skips Workday companies checked here recently.';
comment on column public.companies.edge_resume_offset is
  'Job-list position where a cut-short Edge scan of a big company goes on next time (NULL = from the start).';

do $$
begin
  if not exists (select 1 from pg_constraint where conname = 'companies_edge_resume_offset_check') then
    alter table public.companies add constraint companies_edge_resume_offset_check
      check (edge_resume_offset is null or edge_resume_offset >= 0);
  end if;
end $$;

-- 3a. claim_job_alerts: marks EVERY waiting job as announced and returns the ones to announce now:
--     still open, waiting for at most p_max_age_hours (alert_queued_at; first_seen_at for rows queued before the
--     trigger existed). Closed or very late ones are marked silently.
--     Two runs at the same time never get the same job: the second UPDATE waits for the first and then
--     sees notified_at is no longer NULL (READ COMMITTED re-check), so it skips those rows.
create or replace function public.claim_job_alerts(p_max_age_hours integer default 48)
returns table (
  company_id   uuid,
  company_name text,
  external_id  text,
  title        text,
  location     text,
  apply_url    text,
  posted_at    timestamptz,
  details      text,
  last_date    date
)
language sql
security invoker
set search_path = ''
as $$
  with claimed as (
    update public.jobs j
    set notified_at = now()
    where j.notified_at is null
    returning j.company_id, j.external_id, j.title, j.location, j.apply_url, j.posted_at, j.details,
              j.last_date, j.is_open, coalesce(j.alert_queued_at, j.first_seen_at) as queued_at
  )
  select c.company_id, co.name, c.external_id, c.title, c.location, c.apply_url, c.posted_at, c.details, c.last_date
  from claimed c
  join public.companies co on co.id = c.company_id
  where c.is_open
    and c.queued_at >= now() - make_interval(hours => greatest(coalesce(p_max_age_hours, 48), 1))
  order by co.name, c.queued_at, c.title;
$$;

comment on function public.claim_job_alerts(integer) is
  'Python runs: hands out each waiting job alert once (sets notified_at). Secret key only.';

-- 3b. workday_edge_next_company: the most overdue active Workday company for the Edge checker, or no row.
--     Due = not checked by anyone (PC or Edge) for p_min_age_minutes AND not started by the Edge for as long
--     (so a company that failed or was cut short does not block the queue). Marks it as started (edge_tried_at)
--     in the same statement; SKIP LOCKED keeps two overlapping calls from taking the same company.
--     TOO BIG companies (edge_too_big: the Edge had a whole call and could not finish) whose last full check
--     was the PC's (last_checked_at newer than edge_checked_at) wait p_pc_wait_minutes instead. The PC checks
--     every 30 minutes, so while the PC is on it keeps such a company and the two never read it at the same time
--     (which could announce one job twice); when the PC is off, the Edge takes over after p_pc_wait_minutes.
--     Other companies (also ones that failed once or were cut short only because they started late) come back
--     to the Edge after p_min_age_minutes even when the PC checked them last.
--     edge_resume_offset is cleared when the PC did a full check after the Edge's last try (then the Edge starts
--     from the top again and can earn a full check of its own). In SET, c.edge_tried_at is still the old value.
create or replace function public.workday_edge_next_company(
  p_min_age_minutes integer default 25,
  p_pc_wait_minutes integer default 40)
returns setof public.companies
language sql
security invoker
set search_path = ''
as $$
  update public.companies c
  set edge_tried_at = now(),
      edge_resume_offset = case when c.last_checked_at > coalesce(c.edge_tried_at, '-infinity') then null
                                else c.edge_resume_offset end
  where c.id = (
    select d.id
    from public.companies d
    where d.ats_type = 'workday'
      and d.active
      and (d.last_checked_at is null
           or d.last_checked_at < now() - make_interval(mins => greatest(
                case when d.edge_too_big and d.last_checked_at > coalesce(d.edge_checked_at, '-infinity')
                     then coalesce(p_pc_wait_minutes, 40)
                     else coalesce(p_min_age_minutes, 25) end, 1)))
      and (d.edge_tried_at is null
           or d.edge_tried_at < now() - make_interval(mins => greatest(coalesce(p_min_age_minutes, 25), 1)))
    order by d.last_checked_at asc nulls first, d.name
    limit 1
    for update skip locked
  )
  returning c.*;
$$;

comment on function public.workday_edge_next_company(integer, integer) is
  'Edge checker: takes the most overdue Workday company and marks it started. Secret key only.';

-- 4. The timer's secret, kept in Vault (encrypted). Made only once; running this file again keeps it.
--    Two random UUIDs = 244 random bits.
do $$
begin
  if not exists (select 1 from vault.secrets where name = 'workday_checker_secret') then
    perform vault.create_secret(
      replace(gen_random_uuid()::text || gen_random_uuid()::text, '-', ''),
      'workday_checker_secret',
      'Header x-checker-secret that pg_cron sends to the Edge Function workday-checker');
  end if;
end $$;

-- 3c. workday_checker_secret_ok: true when the header the Edge Function received is the Vault secret.
--     security definer: the secret key's role cannot read Vault itself; this function can, and only answers yes/no.
--     The '=' compare is not constant-time; with a 64-character random secret and network jitter that risk is
--     negligible (and only callers with the secret key can call this function at all).
create or replace function public.workday_checker_secret_ok(p_secret text)
returns boolean
language sql
stable
security definer
set search_path = ''
as $$
  select coalesce(length(p_secret) between 32 and 200, false)
     and exists (select 1 from vault.decrypted_secrets s
                 where s.name = 'workday_checker_secret' and s.decrypted_secret = p_secret);
$$;

comment on function public.workday_checker_secret_ok(text) is
  'Edge Function workday-checker: is this the timer''s secret? Secret key only.';

-- 5. Who may call the functions: only the backend (secret key = service_role). New functions are callable by
--    everyone by default, so take that away first.
revoke execute on function public.claim_job_alerts(integer) from public, anon, authenticated;
revoke execute on function public.workday_edge_next_company(integer, integer) from public, anon, authenticated;
revoke execute on function public.workday_checker_secret_ok(text) from public, anon, authenticated;
grant execute on function public.claim_job_alerts(integer) to service_role;
grant execute on function public.workday_edge_next_company(integer, integer) to service_role;
grant execute on function public.workday_checker_secret_ok(text) to service_role;

-- My First Job: step 16 - the Edge checker also fully checks (and CLOSES jobs of) Workday companies too big for
-- one call, and the timer runs the checker in Mumbai (ap-south-1).
-- Run in the Supabase SQL editor AFTER migration_step14 and _step15. Safe to run twice.
-- Deploy the new version of the Edge Function `workday-checker` right after running this file (the old version
-- keeps working with this file meanwhile; the new version needs this file).
--
-- 1. A "pass" = one full read of a too-big company's job list (Citi, Accenture), spread over several calls.
--    companies.edge_pass_started_at = when the pass began (NULL = no pass), edge_resume_offset = where the next
--    call goes on, edge_pass_raw_jobs = jobs (any date) seen so far (for the empty-feed rule).
--    Table workday_edge_pass_ids: kind 'seen' = the job ids the pass saw so far (the ids a Python full check
--    compares: after the India filter and the 2-day window, unverified ones included); kind 'missing' = open jobs
--    the LAST complete pass did not see.
-- 2. Closing rule at the end of a pass (workday_edge_pass_finish): a stored open job is closed only when it was
--    missing in TWO passes in a row (with no PC check in between). Jobs move between pages while a pass runs
--    (new postings push the list down, removed ones pull it up), so one pass can miss a job at a page boundary;
--    closing it at once and re-opening it later would announce it twice. Missing twice in a row, read from the top
--    each time, is very unlikely for a job that is still listed. Cost: a closed job leaves the app ~30 min later.
--    A single-call full check (normal companies) still closes at once, exactly like the Python checker.
-- 3. workday_edge_next_company: a live pass goes on in the very next call (first in the call, so it gets the
--    whole budget); a pass older than p_pass_max_minutes is dropped and starts again from the top.
--    The old 40-minute wait after a PC check of a too-big company is gone: it kept the Edge from ever taking a
--    big company over while the PC was on. Now the Edge checks big companies fully, sets edge_checked_at, and the
--    PC skips them like every other company it checked within 45 min (PC = backup).
-- 4. The timer 'workday-checker' is scheduled again with header x-region: ap-south-1 (and the same as query
--    parameter forceFunctionRegion, as supabase-js does), so the function runs in Mumbai, not Seoul.

-- 1. Pass bookkeeping ----------------------------------------------------------------------------------------
alter table public.companies add column if not exists edge_pass_started_at timestamptz;
alter table public.companies add column if not exists edge_pass_raw_jobs integer;
comment on column public.companies.edge_pass_started_at is
  'Edge checker: when the current multi-call pass over this (too big) company began. NULL = no pass.';
comment on column public.companies.edge_pass_raw_jobs is
  'Edge checker: jobs of any date the current pass has seen so far (a pass that saw none closes nothing).';
comment on column public.companies.edge_resume_offset is
  'Job-list position where the current Edge pass goes on in the next call (NULL = no pass / from the start).';
comment on column public.companies.edge_too_big is
  'The Edge could not read this company in one call, so it reads it in passes over several calls. Cleared by a one-call full check.';

do $$
begin
  if not exists (select 1 from pg_constraint where conname = 'companies_edge_pass_raw_jobs_check') then
    alter table public.companies add constraint companies_edge_pass_raw_jobs_check
      check (edge_pass_raw_jobs is null or edge_pass_raw_jobs >= 0);
  end if;
end $$;

create table if not exists public.workday_edge_pass_ids (
  company_id  uuid not null references public.companies(id) on delete cascade,
  kind        text not null check (kind in ('seen', 'missing')),
  external_id text not null,
  primary key (company_id, kind, external_id)
);
comment on table public.workday_edge_pass_ids is
  'Edge checker: job ids seen by the running pass (seen) and open jobs the last pass missed (missing).';

-- Backend only: RLS on with no policy, no rights for the app's roles.
alter table public.workday_edge_pass_ids enable row level security;
revoke all on public.workday_edge_pass_ids from public, anon, authenticated;
grant select, insert, update, delete on public.workday_edge_pass_ids to service_role;

-- Offsets saved by the old resumed scans belong to no pass: start from the top. (Rows of a live pass are kept,
-- so running this file again later changes nothing.)
update public.companies set edge_resume_offset = null
where edge_pass_started_at is null and edge_resume_offset is not null;

-- 2a. workday_edge_next_company: the next company for the Edge checker, or no row. Marks it as started.
--     Live pass (started less than p_pass_max_minutes ago): due again p_pass_gap_seconds after the last try,
--     and it comes first. 100 s: a pass taken first in a call (at ~0 s) goes on in the next call (120 s later);
--     one taken late in a call (up to 70 s) waits one more call, so two calls never read it at the same time.
--     Otherwise: due when not checked by anyone (PC or Edge) for p_min_age_minutes AND not started by the Edge
--     for as long. A pass that is too old is dropped here (from the top next time; its 'seen' rows are replaced
--     when the new pass saves its first part).
--     p_pc_wait_minutes is no longer used; it stays so the older function version can still call this.
drop function if exists public.workday_edge_next_company(integer, integer);

create or replace function public.workday_edge_next_company(
  p_min_age_minutes  integer default 25,
  p_pc_wait_minutes  integer default 40,
  p_pass_gap_seconds integer default 100,
  p_pass_max_minutes integer default 60)
returns setof public.companies
language sql
security invoker
set search_path = ''
as $$
  update public.companies c
  set edge_tried_at = now(),
      edge_pass_started_at = case when c.edge_pass_started_at > now() - make_interval(mins => greatest(
                                       coalesce(p_pass_max_minutes, 60), 1))
                                  then c.edge_pass_started_at end,
      edge_pass_raw_jobs = case when c.edge_pass_started_at > now() - make_interval(mins => greatest(
                                     coalesce(p_pass_max_minutes, 60), 1))
                                then c.edge_pass_raw_jobs end,
      edge_resume_offset = case when c.edge_pass_started_at > now() - make_interval(mins => greatest(
                                     coalesce(p_pass_max_minutes, 60), 1))
                                then c.edge_resume_offset end
  where c.id = (
    select d.id
    from public.companies d
    where d.ats_type = 'workday'
      and d.active
      and (
        -- a live pass goes on soon
        (d.edge_pass_started_at > now() - make_interval(mins => greatest(coalesce(p_pass_max_minutes, 60), 1))
         and (d.edge_tried_at is null
              or d.edge_tried_at < now() - make_interval(secs => greatest(coalesce(p_pass_gap_seconds, 100), 30))))
        -- everything else: overdue
        or ((d.last_checked_at is null
             or d.last_checked_at < now() - make_interval(mins => greatest(coalesce(p_min_age_minutes, 25), 1)))
            and (d.edge_tried_at is null
                 or d.edge_tried_at < now() - make_interval(mins => greatest(coalesce(p_min_age_minutes, 25), 1)))))
    order by coalesce(d.edge_pass_started_at > now() - make_interval(mins => greatest(
                        coalesce(p_pass_max_minutes, 60), 1)), false) desc,
             d.last_checked_at asc nulls first, d.name
    limit 1
    for update skip locked
  )
  returning c.*;
$$;

comment on function public.workday_edge_next_company(integer, integer, integer, integer) is
  'Edge checker: takes the next Workday company (live passes first, then the most overdue). Secret key only.';

-- 2b. workday_edge_pass_save: stores one call's part of a pass. p_tried_at must be the company's edge_tried_at
--     the picker gave this call; if another call took the company since, nothing is saved (false).
--     p_new_pass: this part starts a pass at the top (older 'seen' rows are dropped first).
create or replace function public.workday_edge_pass_save(
  p_company_id  uuid,
  p_tried_at    timestamptz,
  p_new_pass    boolean,
  p_seen        text[],
  p_raw_jobs    integer,
  p_next_offset integer)
returns boolean
language plpgsql
security invoker
set search_path = ''
as $$
begin
  perform 1 from public.companies c
  where c.id = p_company_id and c.edge_tried_at = p_tried_at
    and (p_new_pass or c.edge_pass_started_at is not null)
  for update;
  if not found then
    return false;
  end if;
  if p_new_pass then
    delete from public.workday_edge_pass_ids where company_id = p_company_id and kind = 'seen';
  end if;
  insert into public.workday_edge_pass_ids (company_id, kind, external_id)
  select p_company_id, 'seen', s.id from unnest(coalesce(p_seen, '{}'::text[])) as s(id) where s.id is not null
  on conflict do nothing;
  update public.companies c
  set edge_too_big = true,
      edge_pass_started_at = case when p_new_pass then p_tried_at else c.edge_pass_started_at end,
      edge_pass_raw_jobs = (case when p_new_pass then 0 else coalesce(c.edge_pass_raw_jobs, 0) end)
                           + greatest(coalesce(p_raw_jobs, 0), 0),
      edge_resume_offset = greatest(coalesce(p_next_offset, 0), 0)
  where c.id = p_company_id;
  return true;
end;
$$;

comment on function public.workday_edge_pass_save(uuid, timestamptz, boolean, text[], integer, integer) is
  'Edge checker: saves one call''s part of a multi-call pass. Secret key only.';

-- 2c. workday_edge_pass_finish: the pass reached the end of the list (p_seen = the last call's ids).
--     Like detector.py compare() for a full check, with the two-passes rule for closing:
--     * first check (last_checked_at NULL): nothing closes (the checker stored the jobs without alerts).
--     * no job of any date in the whole pass but open jobs stored: suspicious, nothing changes, not checked.
--     * else: open jobs not seen are 'missing'; those already missing in the previous pass are closed, the rest
--       wait for the next pass. The previous pass's list only counts when no PC check came after it
--       (last_checked_at <= edge_checked_at; the PC compared the whole list itself then).
--     Then last_checked_at = edge_checked_at = now() (the PC skips the company for 45 min) and the pass ends.
--     Answers {"ok": false} when another call took the company since this call started it.
create or replace function public.workday_edge_pass_finish(
  p_company_id uuid,
  p_tried_at   timestamptz,
  p_seen       text[],
  p_raw_jobs   integer)
returns jsonb
language plpgsql
security invoker
set search_path = ''
as $$
declare
  v_company public.companies%rowtype;
  v_raw     integer;
  v_closed  integer := 0;
  v_missing integer := 0;
begin
  select * into v_company from public.companies c
  where c.id = p_company_id and c.edge_tried_at = p_tried_at and c.edge_pass_started_at is not null
  for update;
  if not found then
    return jsonb_build_object('ok', false);
  end if;

  insert into public.workday_edge_pass_ids (company_id, kind, external_id)
  select p_company_id, 'seen', s.id from unnest(coalesce(p_seen, '{}'::text[])) as s(id) where s.id is not null
  on conflict do nothing;
  v_raw := coalesce(v_company.edge_pass_raw_jobs, 0) + greatest(coalesce(p_raw_jobs, 0), 0);

  if v_company.last_checked_at is null then
    -- first check: a baseline, nothing closes
    delete from public.workday_edge_pass_ids where company_id = p_company_id and kind = 'missing';
  elsif v_raw = 0 and exists (select 1 from public.jobs j where j.company_id = p_company_id and j.is_open) then
    -- empty feed but jobs stored: do not trust it (detector.py); the pass is dropped, nothing else changes
    delete from public.workday_edge_pass_ids where company_id = p_company_id and kind = 'seen';
    update public.companies
    set edge_pass_started_at = null, edge_pass_raw_jobs = null, edge_resume_offset = null
    where id = p_company_id;
    return jsonb_build_object('ok', true, 'status', 'suspicious_empty', 'closed', 0, 'missing_once', 0);
  else
    if not (v_company.edge_checked_at is not null and v_company.last_checked_at <= v_company.edge_checked_at) then
      -- a PC check came after the last pass: its 'missing' list is out of date
      delete from public.workday_edge_pass_ids where company_id = p_company_id and kind = 'missing';
    end if;
    -- missing now AND missing in the previous pass: closed
    update public.jobs j set is_open = false
    where j.company_id = p_company_id and j.is_open
      and not exists (select 1 from public.workday_edge_pass_ids s
                      where s.company_id = p_company_id and s.kind = 'seen' and s.external_id = j.external_id)
      and exists (select 1 from public.workday_edge_pass_ids m
                  where m.company_id = p_company_id and m.kind = 'missing' and m.external_id = j.external_id);
    get diagnostics v_closed = row_count;
    -- the open jobs missing for the first time wait for the next pass
    delete from public.workday_edge_pass_ids where company_id = p_company_id and kind = 'missing';
    insert into public.workday_edge_pass_ids (company_id, kind, external_id)
    select p_company_id, 'missing', j.external_id from public.jobs j
    where j.company_id = p_company_id and j.is_open
      and not exists (select 1 from public.workday_edge_pass_ids s
                      where s.company_id = p_company_id and s.kind = 'seen' and s.external_id = j.external_id);
    get diagnostics v_missing = row_count;
  end if;

  delete from public.workday_edge_pass_ids where company_id = p_company_id and kind = 'seen';
  update public.companies
  set last_checked_at = now(), edge_checked_at = now(), edge_pass_started_at = null, edge_pass_raw_jobs = null,
      edge_resume_offset = null
  where id = p_company_id;
  return jsonb_build_object('ok', true, 'status', 'checked', 'closed', v_closed, 'missing_once', v_missing);
end;
$$;

comment on function public.workday_edge_pass_finish(uuid, timestamptz, text[], integer) is
  'Edge checker: ends a multi-call pass, closes jobs missing in two passes in a row. Secret key only.';

-- 2d. workday_edge_mark_checked: a full check in ONE call (the whole list from the top). The Python rules
--     already closed what is gone, so any pass and its lists are dropped and the company is not "too big".
create or replace function public.workday_edge_mark_checked(p_company_id uuid)
returns void
language plpgsql
security invoker
set search_path = ''
as $$
begin
  delete from public.workday_edge_pass_ids where company_id = p_company_id;
  update public.companies
  set last_checked_at = now(), edge_checked_at = now(), edge_resume_offset = null, edge_too_big = false,
      edge_pass_started_at = null, edge_pass_raw_jobs = null
  where id = p_company_id;
end;
$$;

comment on function public.workday_edge_mark_checked(uuid) is
  'Edge checker: a one-call full check is done. Secret key only.';

-- 3. Only the backend (secret key = service_role) may call the functions.
revoke execute on function public.workday_edge_next_company(integer, integer, integer, integer)
  from public, anon, authenticated;
revoke execute on function public.workday_edge_pass_save(uuid, timestamptz, boolean, text[], integer, integer)
  from public, anon, authenticated;
revoke execute on function public.workday_edge_pass_finish(uuid, timestamptz, text[], integer)
  from public, anon, authenticated;
revoke execute on function public.workday_edge_mark_checked(uuid) from public, anon, authenticated;
grant execute on function public.workday_edge_next_company(integer, integer, integer, integer) to service_role;
grant execute on function public.workday_edge_pass_save(uuid, timestamptz, boolean, text[], integer, integer)
  to service_role;
grant execute on function public.workday_edge_pass_finish(uuid, timestamptz, text[], integer) to service_role;
grant execute on function public.workday_edge_mark_checked(uuid) to service_role;

-- 4. The timer, now in Mumbai. Same as migration step 15 plus the region; replaces the job by name.
--    SWITCH OFF: select cron.unschedule('workday-checker');   SWITCH ON again: run this whole file again.
--    Check the region in the function's logs (Supabase > Edge Functions > workday-checker > Logs: region) or in
--    the answers: select status_code, content, created from net._http_response order by created desc limit 10;
create extension if not exists pg_cron with schema pg_catalog;
create extension if not exists pg_net with schema extensions;

select cron.unschedule(jobid) from cron.job where jobname = 'workday-checker';

select cron.schedule(
  'workday-checker',
  '*/2 * * * *',
  $job$
  select net.http_post(
    url := 'https://jycbjzjclojsciozgitd.supabase.co/functions/v1/workday-checker?forceFunctionRegion=ap-south-1',
    headers := jsonb_build_object(
      'Content-Type', 'application/json',
      'x-region', 'ap-south-1',
      'x-checker-secret', (select decrypted_secret from vault.decrypted_secrets
                           where name = 'workday_checker_secret')),
    body := '{}'::jsonb,
    -- the function answers after up to ~100 s; pg_net's default (5 s) would log every call as a timeout
    timeout_milliseconds := 150000
  );
  $job$
);

-- My First Job: step 18 - per-user alert EMAILS (replaces the one digest of ALL new jobs sent to ALERT_EMAIL_TO).
-- Run in the Supabase SQL editor AFTER step 14 (alert queue) and step 12 (user_keywords). Safe to run twice.
--
-- How it works (code/watcher/email_alerts.py, called by every Python run: GitHub every 15 min, King's PC every 30):
-- 1. After claim_job_alerts() the run works out, per new job, which app users want it: the same rule as the phone
--    push (code/watcher/push.py: a ticked company in user_companies OR a title matching one of their
--    user_keywords). It hands those (user, job) pairs to queue_email_alerts(), which keeps only users with email
--    alerts on and an email address, and only open jobs.
-- 2. Then the run calls claim_user_email_batches(): in ONE step (one claim at a time, both machines) it takes, for
--    every user whose last email is at least p_cooldown_minutes old (default 60), their waiting jobs (at most
--    p_max_jobs, default 100, the longest waiting first; the rest stay for the next email) as one "batch"
--    (= one email), as long as fewer than p_daily_cap (default 90; Resend's free tier allows 100 a day) emails
--    went out in the last 24 hours. ONE answer row per email, its jobs as a JSON array, so PostgREST's row limit
--    ("Max rows", 1000) can never cut an answer short. The answer has the user's email address: addresses are read
--    from Supabase Auth only inside this function, never by the app.
-- 3. After each send the run calls finish_user_email_batch(): 'sent' removes the jobs from the queue; 'failed'
--    (Resend refused or did not answer) puts them back, and that user is tried again after the cooldown, so a
--    refused address is not retried every run; 'skipped' (not tried, the run ran out of time) puts them back
--    without counting as an email. Jobs found (announced) more than p_max_age_hours (default 48) ago, or closed,
--    are dropped.
-- 4. A user switches emails off in the app (Profile > Email alerts): table user_settings, own row only. No row =
--    emails ON. Users with emails off get nothing queued, and what was queued before is dropped.
-- 5. claim_job_alerts_json(): the same as claim_job_alerts() (step 14) but answers ONE JSON array, for the same
--    row-limit reason. The Python runs use it when it is there, else the old function.
--
-- Useful checks (SQL editor):
--   Emails in the last 24 h:  select count(*) from email_batches where claimed_at > now() - interval '24 hours'
--                             and failed_at is null;
--   Waiting jobs per user:    select user_id, count(*), min(queued_at) from email_alert_queue group by user_id;
--   Last emails:              select * from email_batches order by claimed_at desc limit 20;

-- 1. user_settings: one row per user, written by the app. ---------------------------------------------------
create table if not exists public.user_settings (
  user_id      uuid    primary key default auth.uid() references auth.users (id) on delete cascade,
  email_alerts boolean not null default true
);
comment on table public.user_settings is
  'Per-user app settings. email_alerts = job alert emails on/off (no row = on). Own row only (RLS).';

alter table public.user_settings enable row level security;

-- Take away whatever Supabase's default privileges gave, then allow signed-in users to read, add and change
-- (rows still limited by the policies). Signed-out visitors get nothing. The backend only reads it inside the
-- functions below.
revoke all on public.user_settings from anon;
revoke all on public.user_settings from authenticated;
revoke all on public.user_settings from service_role;
grant select, insert, update on public.user_settings to authenticated;
grant select on public.user_settings to service_role;

-- Policies: only your own row. (select auth.uid()) is evaluated once per query, not per row.
drop policy if exists "Users can read their own settings" on public.user_settings;
create policy "Users can read their own settings"
  on public.user_settings for select to authenticated
  using (user_id = (select auth.uid()));

drop policy if exists "Users can add their own settings" on public.user_settings;
create policy "Users can add their own settings"
  on public.user_settings for insert to authenticated
  with check (user_id = (select auth.uid()));

drop policy if exists "Users can change their own settings" on public.user_settings;
create policy "Users can change their own settings"
  on public.user_settings for update to authenticated
  using (user_id = (select auth.uid()))
  with check (user_id = (select auth.uid()));

-- 2. email_batches: one row per email handed out (also failed tries, for the cooldown). -----------------------
--    user_id becomes NULL when the account is deleted, so the row still counts for the daily cap.
--    sent_at and failed_at both NULL = being sent right now (counts as an email until finished).
create table if not exists public.email_batches (
  id         uuid        primary key default gen_random_uuid(),
  user_id    uuid        references auth.users (id) on delete set null,
  claimed_at timestamptz not null default now(),
  sent_at    timestamptz,
  failed_at  timestamptz,
  job_count  integer     not null default 0
);
comment on table public.email_batches is
  'One row per alert email handed out by claim_user_email_batches(). Backend only. Rows older than 7 days are removed.';
create index if not exists email_batches_claimed_idx on public.email_batches (claimed_at);
create index if not exists email_batches_user_idx on public.email_batches (user_id, claimed_at);

-- 3. email_alert_queue: jobs waiting to be emailed to a user. -------------------------------------------------
--    batch_id set = in an email being sent right now.
create table if not exists public.email_alert_queue (
  user_id     uuid        not null references auth.users (id) on delete cascade,
  company_id  uuid        not null,
  external_id text        not null,
  queued_at   timestamptz not null default now(),
  batch_id    uuid        references public.email_batches (id) on delete set null,
  primary key (user_id, company_id, external_id),
  foreign key (company_id, external_id) references public.jobs (company_id, external_id) on delete cascade
);
comment on table public.email_alert_queue is
  'Jobs waiting for a user''s next alert email (filled by queue_email_alerts). Backend only.';
create index if not exists email_alert_queue_batch_idx on public.email_alert_queue (batch_id)
  where batch_id is not null;
create index if not exists email_alert_queue_job_idx on public.email_alert_queue (company_id, external_id);

-- Backend-only tables: row-level security on with NO policies, so the app (anon, authenticated) sees nothing.
-- The backend uses them only through the functions below (security definer); service_role may read them to check.
alter table public.email_batches enable row level security;
alter table public.email_alert_queue enable row level security;
revoke all on public.email_batches from anon, authenticated, service_role;
revoke all on public.email_alert_queue from anon, authenticated, service_role;
grant select on public.email_batches to service_role;
grant select on public.email_alert_queue to service_role;

-- 4a. queue_email_alerts: adds (user, job) pairs. p_items = JSON array of
--     {"user_id": uuid, "company_id": uuid, "external_id": text}. Keeps only users with email alerts on and a
--     confirmed email address, and only jobs that exist and are open. A pair already waiting is not added twice.
--     Returns how many pairs were added.
--     security definer: it reads auth.users (the backend's own role cannot); search_path '' = every name has its
--     schema written out.
create or replace function public.queue_email_alerts(p_items jsonb)
returns integer
language plpgsql
security definer
set search_path = ''
as $$
declare
  added integer;
begin
  if p_items is null or jsonb_typeof(p_items) <> 'array' then
    return 0;
  end if;
  insert into public.email_alert_queue (user_id, company_id, external_id)
  select distinct i.user_id, i.company_id, i.external_id
  from jsonb_to_recordset(p_items) as i(user_id uuid, company_id uuid, external_id text)
  join auth.users u on u.id = i.user_id
  join public.jobs j on j.company_id = i.company_id and j.external_id = i.external_id
  left join public.user_settings s on s.user_id = i.user_id
  where coalesce(s.email_alerts, true)
    and j.is_open
    and coalesce(btrim(u.email), '') <> ''
    and u.email_confirmed_at is not null
  on conflict (user_id, company_id, external_id) do nothing;
  get diagnostics added = row_count;
  return added;
end;
$$;

comment on function public.queue_email_alerts(jsonb) is
  'Python runs: queues (user, job) pairs for alert emails (users with email alerts on only). Secret key only.';

-- 4b. claim_user_email_batches: hands out the emails due now, ONE row per email (one batch = one email to one
--     user) with its jobs as a JSON array: PostgREST cuts answers after "Max rows" (1000) rows, and a cut answer
--     after the batches were already made would lose emails. Only one claim runs at a time (advisory lock until
--     the end of the call), so two machines can never count the cap or the cooldown twice, and a job never lands
--     in two emails.
--     Before claiming it tidies up:
--       * a batch claimed over an hour ago and never finished (the run stopped half-way) counts as sent and its
--         jobs are removed: an email may be lost, but never sent twice;
--       * waiting jobs that are closed, whose alert started more than p_max_age_hours ago (jobs.alert_queued_at,
--         else first_seen_at; also when it waited here less long), that waited here longer than that, or that
--         belong to users with emails off or without a confirmed address are removed;
--       * batch rows older than 7 days are removed.
--     A user is due when they have waiting jobs and no batch (sent, being sent or failed) in the last
--     p_cooldown_minutes. At most p_max_batches emails per call, and only while fewer than p_daily_cap emails
--     (sent or being sent, not failed) were handed out in the last 24 hours. Users whose last email in the last
--     24 hours FAILED go last (so refused addresses cannot take every place); then the longest waiting first.
--     Each email takes at most p_max_jobs jobs (the longest waiting); jobs_left tells how many stay queued for
--     the user's next email.
-- An earlier draft had 4 arguments and one row per job; it was never applied, but drop it if it is there.
drop function if exists public.claim_user_email_batches(integer, integer, integer, integer);

create or replace function public.claim_user_email_batches(
  p_cooldown_minutes integer default 60,
  p_daily_cap        integer default 90,
  p_max_age_hours    integer default 48,
  p_max_batches      integer default 30,
  p_max_jobs         integer default 100)
returns table (
  batch_id  uuid,
  user_id   uuid,
  email     text,
  jobs      jsonb,
  jobs_left integer
)
language plpgsql
security definer
set search_path = ''
as $$
#variable_conflict use_column
declare
  cooldown interval := make_interval(mins => greatest(coalesce(p_cooldown_minutes, 60), 1));
  max_age  interval := make_interval(hours => greatest(coalesce(p_max_age_hours, 48), 1));
  jobs_cap integer  := greatest(coalesce(p_max_jobs, 100), 1);
  budget   integer;
begin
  perform pg_advisory_xact_lock(hashtext('public.claim_user_email_batches'));

  -- Unfinished batches of a run that stopped: count as sent (never twice), drop their jobs.
  with stale as (
    update public.email_batches b
    set sent_at = now()
    where b.sent_at is null and b.failed_at is null and b.claimed_at < now() - interval '1 hour'
    returning b.id
  )
  delete from public.email_alert_queue q using stale s where q.batch_id = s.id;

  -- Waiting jobs that will never be sent.
  delete from public.email_alert_queue q
  where q.batch_id is null
    and (q.queued_at < now() - max_age
         or not exists (select 1 from public.jobs j
                        where j.company_id = q.company_id and j.external_id = q.external_id and j.is_open
                          and coalesce(j.alert_queued_at, j.first_seen_at) >= now() - max_age)
         or exists (select 1 from public.user_settings s where s.user_id = q.user_id and not s.email_alerts)
         or not exists (select 1 from auth.users u
                        where u.id = q.user_id and coalesce(btrim(u.email), '') <> ''
                          and u.email_confirmed_at is not null));

  delete from public.email_batches b where b.claimed_at < now() - interval '7 days';

  budget := least(greatest(coalesce(p_daily_cap, 90), 0)
                  - (select count(*)::integer from public.email_batches b
                     where b.claimed_at > now() - interval '24 hours' and b.failed_at is null),
                  greatest(coalesce(p_max_batches, 30), 0));
  if budget <= 0 then
    return;
  end if;

  return query
  with due as (
    select q.user_id
    from public.email_alert_queue q
    where q.batch_id is null
      and not exists (select 1 from public.email_batches b
                      where b.user_id = q.user_id and b.claimed_at > now() - cooldown)
    group by q.user_id
    order by coalesce((select b.failed_at is not null from public.email_batches b
                       where b.user_id = q.user_id and b.claimed_at > now() - interval '24 hours'
                       order by b.claimed_at desc limit 1), false),
             min(q.queued_at), q.user_id
    limit budget
  ),
  pick as (
    select q.user_id, q.company_id, q.external_id,
           row_number() over (partition by q.user_id order by q.queued_at, q.company_id, q.external_id) as rn,
           count(*) over (partition by q.user_id) as total
    from public.email_alert_queue q
    join due d on d.user_id = q.user_id
    where q.batch_id is null
  ),
  batches as (
    insert into public.email_batches (user_id, job_count)
    select p.user_id, least(max(p.total), jobs_cap)::integer from pick p group by p.user_id
    returning id, user_id
  ),
  taken as (
    update public.email_alert_queue q
    set batch_id = b.id
    from batches b, pick p
    where b.user_id = p.user_id and p.rn <= jobs_cap
      and q.user_id = p.user_id and q.company_id = p.company_id and q.external_id = p.external_id
      and q.batch_id is null
    returning q.batch_id, q.user_id, q.company_id, q.external_id, q.queued_at
  )
  select t.batch_id, t.user_id, u.email::text,
         jsonb_agg(jsonb_build_object(
           'company_id', t.company_id, 'company_name', co.name, 'external_id', t.external_id, 'title', j.title,
           'location', j.location, 'apply_url', j.apply_url, 'posted_at', j.posted_at, 'details', j.details,
           'last_date', j.last_date) order by co.name, t.queued_at, j.title, t.external_id),
         ((select max(p.total) from pick p where p.user_id = t.user_id) - count(*))::integer
  from taken t
  join auth.users u on u.id = t.user_id
  join public.jobs j on j.company_id = t.company_id and j.external_id = t.external_id
  join public.companies co on co.id = t.company_id
  group by t.batch_id, t.user_id, u.email
  order by t.batch_id;
end;
$$;

comment on function public.claim_user_email_batches(integer, integer, integer, integer, integer) is
  'Python runs: hands out the alert emails due now (one row per email; cooldown per user, daily cap), one claim at a time. Secret key only.';

-- 4c. finish_user_email_batch: p_outcome 'sent' (jobs leave the queue), 'failed' (jobs go back; the failed try
--     counts for the user's cooldown, not for the daily cap) or 'skipped' (not tried: jobs go back, the batch row
--     is removed, so it counts for nothing). Returns false when the batch is unknown or already finished
--     (for example counted as sent by the one-hour tidy-up above).
create or replace function public.finish_user_email_batch(p_batch_id uuid, p_outcome text)
returns boolean
language plpgsql
security definer
set search_path = ''
as $$
declare
  found_it boolean := false;
begin
  if p_outcome is null or p_outcome not in ('sent', 'failed', 'skipped') then
    -- 22023 = "invalid parameter value".
    raise exception 'p_outcome must be sent, failed or skipped' using errcode = '22023';
  end if;
  select true into found_it
  from public.email_batches b
  where b.id = p_batch_id and b.sent_at is null and b.failed_at is null
  for update;
  if not coalesce(found_it, false) then
    return false;
  end if;
  if p_outcome = 'sent' then
    delete from public.email_alert_queue q where q.batch_id = p_batch_id;
    update public.email_batches b set sent_at = now() where b.id = p_batch_id;
  else
    update public.email_alert_queue q set batch_id = null where q.batch_id = p_batch_id;
    if p_outcome = 'failed' then
      update public.email_batches b set failed_at = now() where b.id = p_batch_id;
    else
      delete from public.email_batches b where b.id = p_batch_id;
    end if;
  end if;
  return true;
end;
$$;

comment on function public.finish_user_email_batch(uuid, text) is
  'Python runs: records how one alert email went (sent / failed / skipped). Secret key only.';

-- 5. claim_job_alerts_json: claim_job_alerts() (step 14, unchanged; the Edge checkers never call it) answered as
--    ONE JSON array in the same order, so PostgREST's "Max rows" limit cannot cut off jobs that are already
--    marked as announced. Same rights as the function it wraps (security invoker).
create or replace function public.claim_job_alerts_json(p_max_age_hours integer default 48)
returns jsonb
language sql
security invoker
set search_path = ''
as $$
  select coalesce(jsonb_agg(to_jsonb(a) - 'ordinality' order by a.ordinality), '[]'::jsonb)
  from public.claim_job_alerts(p_max_age_hours) with ordinality as a;
$$;

comment on function public.claim_job_alerts_json(integer) is
  'Python runs: claim_job_alerts() as one JSON array (no row limit). Secret key only.';

-- 6. Who may call the functions: only the backend (secret key = service_role). New functions are callable by
--    everyone by default, so take that away first.
revoke execute on function public.queue_email_alerts(jsonb) from public, anon, authenticated;
revoke execute on function public.claim_user_email_batches(integer, integer, integer, integer, integer)
  from public, anon, authenticated;
revoke execute on function public.finish_user_email_batch(uuid, text) from public, anon, authenticated;
revoke execute on function public.claim_job_alerts_json(integer) from public, anon, authenticated;
grant execute on function public.queue_email_alerts(jsonb) to service_role;
grant execute on function public.claim_user_email_batches(integer, integer, integer, integer, integer)
  to service_role;
grant execute on function public.finish_user_email_batch(uuid, text) to service_role;
grant execute on function public.claim_job_alerts_json(integer) to service_role;

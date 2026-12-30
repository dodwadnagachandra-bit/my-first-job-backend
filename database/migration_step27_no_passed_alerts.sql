-- My First Job: step 27 - no alert for a notice whose last date to apply has passed.
-- Run in the Supabase SQL editor (AFTER steps 14, 18 and 26). Safe to run twice. Nothing to deploy for it.
--
-- Why: since step 26 the app hides a notice from midnight IST after its last date. The checkers never queue a notice that
-- has passed, but one found late in the evening of its last date could be announced after midnight, and an email can wait
-- up to 48 hours. A tap on such an alert showed 'This job is closed'.
--
-- What: both functions are the ones of step 14 and step 18 with ONE more condition each (marked '-- step 27'), the same day
-- rule as step 26: on the last date itself the alert still goes out.
-- * claim_job_alerts: a waiting notice that has passed is marked as announced like a closed one, but not handed out.
--   claim_job_alerts_json calls it, so it needs no change.
-- * claim_user_email_batches: such a notice is taken out of the email queue before the emails are made.
-- Jobs without a last date (all companies that are not government) are not touched. Rights stay as they are.
--
-- ROLLBACK: run part 3a of migration_step14_workday_edge.sql (claim_job_alerts) and part 4b of
-- migration_step18_user_emails.sql (claim_user_email_batches) again.

-- 1. Phone and email alerts of one run ------------------------------------------------------------------------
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
    and (c.last_date is null or c.last_date >= (now() at time zone 'Asia/Kolkata')::date)  -- step 27
  order by co.name, c.queued_at, c.title;
$$;

-- 2. The emails that are due --------------------------------------------------------------------------------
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
                          and coalesce(j.alert_queued_at, j.first_seen_at) >= now() - max_age
                          and (j.last_date is null or j.last_date >= (now() at time zone 'Asia/Kolkata')::date))  -- step 27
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

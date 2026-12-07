-- My First Job: step 15 - the timer that starts the Edge Function `workday-checker` every 2 minutes.
-- Run in the Supabase SQL editor AFTER migration_step14_workday_edge.sql and AFTER deploying the function.
-- Safe to run twice (the job is replaced by name).
--
-- Why every 2 minutes: one call checks companies one after another for at most ~90 seconds, with 1 second
-- between Workday requests (as on the PC), so calls never overlap and Workday sees one polite reader at a time.
-- Each company is due again 25 minutes after its last check; ~50 companies (about 13 min of reading in total,
-- 3 big ones up to 3 min each) fit in that cycle, so each company is checked about every 25-35 minutes.
--
-- SWITCH OFF (the PC then takes over Workday by itself within 45 minutes):
--   select cron.unschedule('workday-checker');
-- SWITCH ON again: run this whole file again.
-- See the last calls:  select * from cron.job_run_details
--                      where jobid = (select jobid from cron.job where jobname = 'workday-checker')
--                      order by start_time desc limit 10;
-- See the function's answers (summary JSON):  select id, status_code, content, created
--                      from net._http_response order by created desc limit 10;

create extension if not exists pg_cron with schema pg_catalog;
create extension if not exists pg_net with schema extensions;

-- Remove an older copy of the job, then add it again (keeps this file safe to run twice).
select cron.unschedule(jobid) from cron.job where jobname = 'workday-checker';

select cron.schedule(
  'workday-checker',
  '*/2 * * * *',
  $job$
  select net.http_post(
    url := 'https://jycbjzjclojsciozgitd.supabase.co/functions/v1/workday-checker',
    headers := jsonb_build_object(
      'Content-Type', 'application/json',
      'x-checker-secret', (select decrypted_secret from vault.decrypted_secrets
                           where name = 'workday_checker_secret')),
    body := '{}'::jsonb,
    -- the function answers after up to ~100 s; pg_net's default (5 s) would log every call as a timeout
    timeout_milliseconds := 150000
  );
  $job$
);

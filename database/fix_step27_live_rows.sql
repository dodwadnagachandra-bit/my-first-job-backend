-- My First Job: ONE-TIME corrections of stored government notices (30 Dec 2026). For the SQL editor.
-- Run it only AFTER the new psu-checker is deployed and the PC has the new code: the old readers would store the wrong
-- values and the double notices again. Safe to run twice. It announces nothing: is_open is never set to true and
-- notified_at is only filled, never emptied. Run the SELECT of part 0 first and look at it.

-- 0. What will be changed:
select c.name, j.external_id, j.title, j.last_date, j.is_open, j.notified_at
  from public.jobs j join public.companies c on c.id = j.company_id
 where c.ats_type = 'psu'
   and (j.external_id like 'https://ssc.gov.in/api/attachment/uploads/masterData/NoticeBoards/%'
        or (c.ats_slug = 'https://careers.ntpc.co.in/recruitment/'
            and (j.external_id like '%#advertisement-text-%' or j.external_id like '%/login.php' or j.external_id like '%#20-26')))
 order by 1, 2;

-- 1. SSC: the last dates as printed in the five adverts (all have passed, so the app hides them).
update public.jobs j
   set last_date = v.last_date,
       details = concat_ws(' | ', 'Last date to apply: ' || to_char(v.last_date, 'DD Mon YYYY'),
                           nullif(regexp_replace(coalesce(j.details, ''), '^Last date to apply: [^|]*( \| |$)', ''), '')),
       notified_at = coalesce(j.notified_at, now())
  from (values
    ('advertisement_06102026.pdf',   date '2026-10-21'), -- 'ONLINE FROM 06 OCT (1100 HRS) TO 21 OCT 26 (1730 HRS)'
    ('notice_16092026.pdf',          date '2026-09-22'), -- 'Last date and time for receipt of Online Application Form'
    ('Notice_of_adv_capf_2026.pdf',  date '2026-09-30'), -- 'Last date and time for receipt of online applications'
    ('Notice_of_adv_chsle_2026.pdf', date '2026-10-07'), -- the same words
    ('Notice_of_adv_je_2026.pdf',    date '2026-09-22')  -- the same words
  ) as v(file, last_date), public.companies c
 where c.id = j.company_id and c.ats_type = 'psu'
   and j.external_id = 'https://ssc.gov.in/api/attachment/uploads/masterData/NoticeBoards/' || v.file
   and j.last_date is distinct from v.last_date;

-- 2. NTPC: the copies from its second list and the log-in page. The good rows (#20-26, #19-26, #12-26, ...) stay as they
--    are. The new checker closes these by itself at its next check; this only makes it sooner.
update public.jobs j
   set is_open = false, notified_at = coalesce(j.notified_at, now())
  from public.companies c
 where c.id = j.company_id and c.ats_type = 'psu' and c.ats_slug = 'https://careers.ntpc.co.in/recruitment/'
   and (j.external_id like '%#advertisement-text-%' or j.external_id like '%/login.php')
   and j.is_open;

-- 3. Only to look at: other open notices with a last date that is probably read wrongly (more than 120 days ahead).
select c.name, j.title, j.last_date, j.apply_url
  from public.jobs j join public.companies c on c.id = j.company_id
 where c.ats_type = 'psu' and j.is_open and j.last_date > (now() at time zone 'Asia/Kolkata')::date + 120
 order by j.last_date desc;

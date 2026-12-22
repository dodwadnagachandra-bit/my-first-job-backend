-- My First Job: step 23 - Airbus (Workday), checked by the Supabase Workday checker (Edge), PC as backup.
-- Tested from King's PC with code/check_feed.py on 22 Dec 2026: slug ag/wd3/Airbus, filter India: 270 India jobs
-- (198 'Bangalore Area', New Delhi, Gurugram, Hyderabad, ...), 10 posted in the last 2 days; one check = 15 list
-- pages (20 jobs each) + 1 'N Locations' job page, about 49 s. That fits one Edge call (no new company after 70 s,
-- requests stop at 90 s) when Airbus starts a call; if Workday answers much slower it becomes edge_too_big and is
-- read in passes like Citi/Accenture (see CLAUDE.md). PC backup run: about +50 s.
-- Capacity before this step (Supabase, 22 Dec 2026): 50 active Workday companies, last_checked_at on average 15 min
-- old, at most 26 min, none over 40 min; Edge calls (Workday + PSU) on average 45.8 s, 66 of 251 over 80 s.
-- No other new Workday companies (Curtiss-Wright, Woodward stay "workday - later" in data/step21_candidates.csv).
-- Its first check (last_checked_at NULL) stores the open jobs without alerts; new jobs after that are announced.
-- website = main domain (migration 20 rule); after applying, run `python fetch_logos.py` from code.
-- Run AFTER migration_step20_company_logos.sql. Safe to run twice: an existing (ats_type, ats_slug) is skipped and
-- part 2 only fills an empty website.

-- 1. The company.
insert into companies (name, ats_type, ats_slug, careers_url, fetch_filter, website) values
  ('Airbus', 'workday', 'ag/wd3/Airbus', 'https://ag.wd3.myworkdayjobs.com/Airbus', 'India', 'airbus.com')
on conflict (ats_type, ats_slug) do nothing;

-- 2. A row that already existed keeps its settings but gets the website if it had none.
update companies set website = 'airbus.com'
 where ats_type = 'workday' and ats_slug = 'ag/wd3/Airbus' and website is null;

-- Check afterwards:
--   select name, ats_slug, fetch_filter, website, active, last_checked_at, edge_checked_at, edge_too_big
--     from companies where ats_slug = 'ag/wd3/Airbus';

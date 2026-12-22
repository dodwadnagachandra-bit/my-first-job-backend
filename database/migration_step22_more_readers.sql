-- My First Job: step 22 - two new readers (keka, workable), a title option for the webpage reader, and the
-- 8 companies they unlock. Every company below was tested live with code/check_feed.py on 22 Dec 2026;
-- data/step21_candidates.csv (aerospace) and data/step22_candidates.csv (step-19 re-tests) list every company tried.
-- New readers (code/watcher/fetchers.py):
-- * keka: ats_slug = the Keka host (e.g. satsure.keka.com); one request to its public job list.
-- * workable: ats_slug = the Workable account (a name, or the number in the site's embed code); one request.
-- * webpage with fetch_filter 'heading:<regex>': the regex still picks the links by their text, the job title is
--   the nearest heading (for pages whose job links all say "Apply Now"). Old webpage rows are unchanged.
-- Not possible (see the CSVs): Darwinbox (its job API answers 403 "blocked" to every script: Cloudflare),
-- Breezy (Embraer) and Kula (Digantara) also answer 403 to scripts.
-- Filters: none. All 8 are Indian companies whose jobs are all in India, and many Keka jobs have no location
-- (a filter would drop them).
-- All are checked from GitHub (every 15 min). No Workday companies and no PSUs.
-- Estimated extra GitHub run time: about 10 s of reader time (each is ONE request, about 1 s) + database work,
-- so well under half a minute per run.
-- website = the company's main domain (migration 20 rule); after applying, run `python fetch_logos.py` from code.
-- Run AFTER migration_step20_company_logos.sql. Safe to run twice: the reader list is set again, a company whose
-- (ats_type, ats_slug) already exists is skipped, and part 3 only fills an empty website.

-- 1. Allow the new reader names (the list of migration 7 + keka, workable).
alter table companies drop constraint if exists companies_ats_type_check;
alter table companies add constraint companies_ats_type_check check (ats_type in (
  'greenhouse', 'lever', 'workday', 'eightfold', 'smartrecruiters', 'oraclecloud', 'icims', 'webpage',
  'ashby', 'amazon', 'google', 'successfactors',
  'phenom', 'jibe', 'zoho', 'talentbrew', 'ripplehire', 'psu',
  'keka', 'workable'));

-- 2. The companies.
insert into companies (name, ats_type, ats_slug, careers_url, fetch_filter, website) values
  -- Aerospace & space (5)
  ('VyomIC',          'webpage',  'https://www.vyomic.space/careers',  'https://www.vyomic.space/careers',  'heading:^Apply Now$',   'vyomic.space'),
  ('Aequs',           'webpage',  'https://www.aequs.com/careers/',    'https://www.aequs.com/careers/',    'heading:More Details$', 'aequs.com'),
  ('SatSure',         'keka',     'satsure.keka.com',                  'https://satsure.keka.com/careers/',       null, 'satsure.co'),
  ('Sarla Aviation',  'keka',     'sarlaaviation.keka.com',            'https://sarlaaviation.keka.com/careers/', null, 'sarla-aviation.com'),
  ('Astrome',         'workable', '570068',                            'https://astrome.co/career/',              null, 'astrome.co'),
  -- Step-19 sectors re-tested with the Keka reader (3)
  ('CropIn',          'keka',     'cropinhrms.keka.com',               'https://cropinhrms.keka.com/careers/',    null, 'cropin.com'),
  ('Exponent Energy', 'keka',     'exponentenergy.keka.com',           'https://exponentenergy.keka.com/careers/', null, 'exponent.energy'),
  ('Teachmint',       'keka',     'teachmint.keka.com',                'https://teachmint.keka.com/careers/',     null, 'teachmint.com')
on conflict (ats_type, ats_slug) do nothing;

-- 3. A row that already existed keeps its settings but gets the website if it had none.
update companies c
   set website = v.website
  from (values
    ('webpage',  'https://www.vyomic.space/careers', 'vyomic.space'),
    ('webpage',  'https://www.aequs.com/careers/',   'aequs.com'),
    ('keka',     'satsure.keka.com',                 'satsure.co'),
    ('keka',     'sarlaaviation.keka.com',           'sarla-aviation.com'),
    ('workable', '570068',                           'astrome.co'),
    ('keka',     'cropinhrms.keka.com',              'cropin.com'),
    ('keka',     'exponentenergy.keka.com',          'exponent.energy'),
    ('keka',     'teachmint.keka.com',               'teachmint.com')
  ) as v(ats_type, ats_slug, website)
 where c.ats_type = v.ats_type and c.ats_slug = v.ats_slug and c.website is null;

-- Check afterwards:
--   select name, ats_type, ats_slug, fetch_filter, website, active from companies
--    where ats_type in ('keka', 'workable') or fetch_filter like 'heading:%' order by name;

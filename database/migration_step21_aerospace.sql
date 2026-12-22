-- My First Job: step 21 - more aerospace, space and drone companies, especially Indian startups.
-- Every company below was tested live with code/check_feed.py on 22 Dec 2026; data/step21_candidates.csv lists
-- them and every company tried but NOT added (about 100), with the reason.
-- Most Indian space/drone startups could not be added: they take applications by email or Google Form, or use a
-- hiring system we have no reader for (Keka: SatSure, Sarla Aviation; Darwinbox: Pixxel, Aequs; Kula: Digantara;
-- Workable: Astrome; Webbtree: ideaForge; Naukri: Cyient; TCS Chroma: Tata Advanced Systems; Taleo: Textron;
-- Breezy: Embraer). VyomIC (vyomic.space) lists its jobs as plain links, but every link says "Apply Now", so the
-- webpage reader would give every job that title; left out (see the CSV).
-- All are checked from GitHub (every 15 min). No Workday companies (the Supabase Workday checker is near capacity;
-- Airbus, Curtiss-Wright and Woodward are marked "workday - later" in the CSV) and no PSUs.
-- No new reader names: every ats_type below is already allowed by migration_step7.sql.
-- Filters: SES (successfactors) 'India'; the three Zoho/Ashby startups have no filter because all their jobs are
-- in India (Airbound also hires in Guntur, which is not in the usual city pattern).
-- Estimated extra GitHub run time: well under half a minute per run (reader time about 12 s in total + database work).
-- website = the company's main domain (migration 20 rule); after applying, run `python fetch_logos.py` from code.
-- Run AFTER migration_step20_company_logos.sql (it adds the website column). Safe to run twice: a company whose
-- (ats_type, ats_slug) already exists is skipped, and part 2 only fills an empty website.

-- 1. The companies.
insert into companies (name, ats_type, ats_slug, careers_url, fetch_filter, website) values
  -- Aerospace & space (4)
  ('The ePlane Company',  'zoho',            'eplane.zohorecruit.in',   'https://eplane.zohorecruit.in/jobs/Careers',     null,    'eplane.ai'),
  ('Airbound',            'ashby',           'airbound',                'https://www.airbound.com/careers',               null,    'airbound.com'),
  ('Vecros',              'zoho',            'vecros.zohorecruit.com',  'https://vecros.com/careers',                     null,    'vecros.com'),
  ('SES',                 'successfactors',  'careers.ses.com',         'https://careers.ses.com',                        'India', 'ses.com')
on conflict (ats_type, ats_slug) do nothing;

-- 2. A row that already existed (inserted by hand earlier) keeps its settings but gets the website if it had none.
update companies c
   set website = v.website
  from (values
    ('zoho',           'eplane.zohorecruit.in',  'eplane.ai'),
    ('ashby',          'airbound',               'airbound.com'),
    ('zoho',           'vecros.zohorecruit.com', 'vecros.com'),
    ('successfactors', 'careers.ses.com',        'ses.com')
  ) as v(ats_type, ats_slug, website)
 where c.ats_type = v.ats_type and c.ats_slug = v.ats_slug and c.website is null;

-- Check afterwards:
--   select name, ats_type, ats_slug, fetch_filter, website, active, last_checked_at from companies
--    where ats_slug in ('eplane.zohorecruit.in', 'airbound', 'vecros.zohorecruit.com', 'careers.ses.com');

-- My First Job: step 13 - 32 more companies (all tested live on 6-7 Dec 2026, see data/step13_candidates.csv).
-- No new reader names: every ats_type below is already allowed by migration_step7.sql.
-- Safe to run twice: a company whose (ats_type, ats_slug) already exists is skipped.

-- 1. Checked from GitHub (every 15 min). Active now; the code on GitHub already has these readers.
insert into companies (name, ats_type, ats_slug, careers_url, fetch_filter) values
  -- Oracle Cloud (filter = text the location must contain)
  ('Dell Technologies', 'oraclecloud',     'enterpriseplatform.dell.com/careers',       'https://jobs.dell.com',                         'India'),
  ('Uber',              'oraclecloud',     'iaziqy.fa.ocs.oraclecloud.com/UberCareers', 'https://jobs.uber.com',                         'India'),
  ('JPMorgan Chase',    'oraclecloud',     'jpmc.fa.oraclecloud.com/CX_1001',           'https://careers.jpmorgan.com',                  'India'),
  -- Eightfold. Microsoft answered 429 to GitHub before; if the GitHub log shows 429 for it, set active = false.
  ('Microsoft',         'eightfold',       'apply.careers.microsoft.com/microsoft.com', 'https://careers.microsoft.com',                 'India'),
  -- SmartRecruiters (filter = 2-letter country)
  ('Western Digital',   'smartrecruiters', 'WesternDigital',                            'https://www.westerndigital.com/careers',        'in'),
  ('LinkedIn',          'smartrecruiters', 'LinkedIn3',                                 'https://careers.linkedin.com',                  'in'),
  ('Experian',          'smartrecruiters', 'Experian',                                  'https://jobs.smartrecruiters.com/Experian',     'in'),
  ('AbbVie',            'smartrecruiters', 'AbbVie',                                    'https://careers.abbvie.com',                    'in'),
  ('NielsenIQ',         'smartrecruiters', 'NielsenIQ',                                 'https://nielseniq.com/global/en/careers/',      'in'),
  -- SAP SuccessFactors RSS (newest 20 matching jobs)
  ('Nestle',            'successfactors',  'jobdetails.nestle.com',                     'https://www.nestle.in/jobs',                    'India'),
  ('Tata Motors',       'successfactors',  'careers.tatamotors.com',                    'https://careers.tatamotors.com',                'India'),
  ('Asian Paints',      'successfactors',  'careers.asianpaints.com',                   'https://careers.asianpaints.com',               'India'),
  ('Vodafone (VOIS)',   'successfactors',  'opportunities.vodafone.com',                'https://opportunities.vodafone.com',            'India'),
  -- Phenom, TalentBrew (filter = country)
  ('DHL',               'phenom',          'careers.dhl.com/global/en',                 'https://careers.dhl.com/global/en',             'India'),
  ('Intuit',            'talentbrew',      'jobs.intuit.com',                           'https://jobs.intuit.com',                       'India'),
  -- Zoho Recruit: Zoho's own jobs show no location, so no filter (Zoho hires in India).
  ('Zoho',              'zoho',            'careers.zohocorp.com',                      'https://careers.zohocorp.com/jobs/Careers',     null),
  -- Lever (filter = pattern the job location must match)
  ('FamPay',            'lever',           'fampay',                                    'https://jobs.lever.co/fampay',
   'India|Bengaluru|Bangalore|Hyderabad|Pune|Mumbai|Chennai|Gurugram|Gurgaon|Noida|Delhi|Kolkata|Ahmedabad|Kochi|Jaipur')
on conflict (ats_type, ats_slug) do nothing;

-- 2. Workday: GitHub gets "429 Too Many Requests", so King's PC checks these (run_workday.bat, every 30 min).
--    Together they add about 4-6 minutes to each PC run (see CLAUDE.md).
insert into companies (name, ats_type, ats_slug, careers_url, fetch_filter) values
  ('Visa',               'workday', 'visa/wd5/Visa',                                   'https://corporate.visa.com/en/jobs/',         'India'),
  ('State Street',       'workday', 'statestreet/wd1/Global',                          'https://careers.statestreet.com',             'India'),
  ('Novartis',           'workday', 'novartis/wd3/Novartis_Careers',                   'https://www.novartis.com/careers',            'India'),
  ('ABB',                'workday', 'abb/wd3/external_career_page',                    'https://careers.abb',                         'India'),
  ('Unilever (HUL)',     'workday', 'unilever/wd3/Unilever_Experienced_Professionals', 'https://careers.unilever.com',                'India'),
  ('AstraZeneca',        'workday', 'astrazeneca/wd3/Careers',                         'https://careers.astrazeneca.com',             'India'),
  ('GSK',                'workday', 'gsk/wd5/GSKCareers',                              'https://www.gsk.com/en-gb/careers/',          'India'),
  ('Nike',               'workday', 'nike/wd1/nke',                                    'https://careers.nike.com',                    'India'),
  ('Procter & Gamble',   'workday', 'pg/wd5/1000',                                     'https://www.pgcareers.com',                   'India'),
  ('Shell',              'workday', 'shell/wd3/ShellCareers',                          'https://www.shell.in/careers.html',           'India'),
  ('bp',                 'workday', 'bpinternational/wd3/bpCareers',                   'https://careers.bp.com',                      'India'),
  ('BrowserStack',       'workday', 'browserstack/wd3/External',                       'https://www.browserstack.com/careers',        'India'),
  ('Zebra Technologies', 'workday', 'zebra/wd501/Zebra_careers',                       'https://www.zebra.com/us/en/about-zebra/careers.html', 'India'),
  ('Motorola Solutions', 'workday', 'motorolasolutions/wd5/Careers',                   'https://www.motorolasolutions.com/en_us/about/careers.html', 'India'),
  ('Equinix',            'workday', 'equinix/wd1/External',                            'https://careers.equinix.com',                 'India')
on conflict (ats_type, ats_slug) do nothing;

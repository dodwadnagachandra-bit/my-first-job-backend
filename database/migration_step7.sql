-- My First Job: step 7 (new readers + PSU recruitment notices)

-- 1. Allow the new reader names.
alter table companies drop constraint companies_ats_type_check;
alter table companies add constraint companies_ats_type_check check (ats_type in (
  'greenhouse', 'lever', 'workday', 'eightfold', 'smartrecruiters', 'oraclecloud', 'icims', 'webpage',
  'ashby', 'amazon', 'google', 'successfactors',
  'phenom', 'jibe', 'zoho', 'talentbrew', 'ripplehire', 'psu'));

-- 2. What we read inside a PSU notice. Both stay empty for normal company jobs.
alter table jobs add column if not exists details text;
alter table jobs add column if not exists last_date date;

-- 3. Companies that the code already on GitHub (or the PC, for Workday) can read.
insert into companies (name, ats_type, ats_slug, careers_url, fetch_filter) values
  ('Broadcom',              'workday',         'broadcom/wd1/External_Career',         'https://www.broadcom.com/company/careers', 'India'),
  ('GlobalFoundries',       'workday',         'globalfoundries/wd1/External',         'https://gf.com/careers/',                  'India'),
  ('Renault Group',         'workday',         'alliancewd/wd3/renault-group-careers', 'https://www.renaultgroup.com/en/careers/', 'India'),
  ('eInfochips (Arrow)',    'workday',         'arrow/wd1/AC',                         'https://www.einfochips.com/careers',       'India'),
  ('Infineon Technologies', 'eightfold',       'jobs.infineon.com/infineon.com',       'https://www.infineon.com/careers',         'India'),
  ('Wabtec',                'smartrecruiters', 'Wabtec',                               'https://careers.wabtec.com',               'in'),
  ('Continental',           'smartrecruiters', 'Continental',                          'https://jobs.continental.com/en/',         'in'),
  ('Expleo',                'oraclecloud',     'iacfgs.fa.ocs.oraclecloud.com/Expleo', 'https://careers.expleo.com',               'India'),
  ('Hexaware Technologies', 'oraclecloud',     'fa-etqo-saasfaprod1.fa.ocs.oraclecloud.com/CX_1', 'https://jobs.hexaware.com/',    'India'),
  ('Oracle',                'oraclecloud',     'eeho.fa.us2.oraclecloud.com/CX_45001', 'https://careers.oracle.com',               'India')
on conflict (ats_type, ats_slug) do nothing;

-- 4. Companies that need the new code on GitHub first (switched on after the upload).
insert into companies (name, ats_type, ats_slug, careers_url, fetch_filter, active) values
  ('Deloitte',              'successfactors', 'southasiacareers.deloitte.com',     'https://southasiacareers.deloitte.com',           'India', false),
  ('EY',                    'successfactors', 'careers.ey.com',                    'https://careers.ey.com',                          'India', false),
  ('Birlasoft',             'successfactors', 'jobs.birlasoft.com',                'https://jobs.birlasoft.com',                      'India', false),
  ('ZF Group',              'successfactors', 'jobs.zf.com',                       'https://jobs.zf.com',                             'India', false),
  ('NTT DATA',              'phenom',         'careers.nttdata.com/global/en',     'https://careers.nttdata.com/global/en',           'India', false),
  ('Tessolve',              'phenom',         'careers.tessolve.com/in/en',        'https://careers.tessolve.com/in/en',              'India', false),
  ('Quest Global',          'phenom',         'careers.quest-global.com/global/en', 'https://careers.quest-global.com/global/en',     'India', false),
  ('AMD',                   'jibe',           'careers.amd.com',                   'https://careers.amd.com',                         'India', false),
  ('InCore Semiconductors', 'zoho',           'incoresemi.zohorecruit.com',        'https://incoresemi.zohorecruit.com/jobs/Careers', 'India', false),
  ('Skyroot Aerospace',     'zoho',           'skyroot.zohorecruit.in',            'https://skyroot.zohorecruit.in/jobs/Careers',     'India', false),
  ('Arm',                   'talentbrew',     'careers.arm.com',                   'https://careers.arm.com',                         'India', false),
  ('Synopsys',              'talentbrew',     'careers.synopsys.com',              'https://careers.synopsys.com',                    'India', false),
  ('LTIMindtree',           'ripplehire',     'ltimindtree.ripplehire.com/xviyQvbnyYZdGtozXoNm',      'https://www.ltm.com/careers',                   'India', false),
  ('Tata Technologies',     'ripplehire',     'tatatechnologies.ripplehire.com/jjZIWXgr7fPCCF6T5yk4', 'https://www.tatatechnologies.com/in/careers/',  'India', false),
  ('Mphasis',               'ripplehire',     'mphasis.ripplehire.com/ty4DfyWddnOrtpclQeia',          'https://careers.mphasis.com/home.html',         'India', false)
on conflict (ats_type, ats_slug) do nothing;

-- 5. PSU recruitment pages, checked from King's PC. The page address is both the slug and the careers link.
insert into companies (name, ats_type, ats_slug, careers_url)
select name, 'psu', url, url from (values
  ('BEL',         'https://bel-india.in/job-notifications/'),
  ('ECIL',        'https://www.ecil.co.in/jobopenings'),
  ('DRDO',        'https://www.drdo.gov.in/drdo/en/offerings/vacancies'),
  ('ISRO',        'https://www.isro.gov.in/Careers.html'),
  ('BHEL',        'https://careers.bhel.in/index.jsp'),
  ('POWERGRID',   'https://www.powergrid.in/en/job-opportunities'),
  ('C-DAC',       'https://www.cdac.in/index.aspx?id=current_jobs'),
  ('BARC',        'https://www.barc.gov.in/careers/recruitment.html'),
  ('SCL',         'https://www.scl.gov.in/career.html'),
  ('HPCL',        'https://www.hindustanpetroleum.com/job-openings'),
  ('SAIL',        'https://sailcareers.com/'),
  ('MIDHANI',     'https://midhani-india.in/department_hrd/career-at-midhani/'),
  ('NTPC',        'https://careers.ntpc.co.in/recruitment/'),
  ('BEML',        'https://www.bemlindia.in/careers/'),
  ('ITI Limited', 'https://www.itiltd.in/careers.php?lan=en')
) as psu (name, url)
on conflict (ats_type, ats_slug) do nothing;

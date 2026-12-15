-- My First Job: step 20 - company LOGOS in the app (instead of the first letter of the company name).
-- Run in the Supabase SQL editor (any time after the companies of step 19 exist). Safe to run twice.
--
-- How it works:
-- 1. companies.website = the company's own main domain (e.g. bosch.com, msd.com, drdo.gov.in), NOT the careers or
--    hiring-system host (myworkdayjobs.com, eightfold.ai, successfactors, zohorecruit, ...). Filled below for all
--    222 companies of seed_companies.sql and migrations 6, 7, 13 and 19.
-- 2. code/fetch_logos.py (run by hand from the code folder, with the backend secret key) downloads each company's
--    site icon ONCE, stores it in OUR public Storage bucket "company-logos" as <company id>.<png|ico|...> and writes
--    its public address into companies.logo_url. NULL = the app shows the letter tile.
-- 3. The app loads the logos only from this Supabase project, so phones never tell Google or anyone else which
--    companies a user looks at (Play privacy policy / DPDP).
--
-- Who may do what:
-- * Reading the two new columns: anon and authenticated already have SELECT on the whole companies table
--   (schema.sql, migration_step8_app_read.sql grant the table, not a column list), so nothing to change. Row-level
--   security still limits anon to active companies.
-- * Bucket: public = anyone can GET a file by its public URL (that is all the app does). No policy is added on
--   storage.objects for this bucket, so anon / authenticated can neither upload, change, delete nor even LIST the
--   files through the API; only service_role (the backend secret key, which bypasses row-level security) writes.
--
-- A NEW company: set its website when inserting it (or: update companies set website = 'example.com' where ...),
-- then run `python fetch_logos.py` from the code folder (it only fetches companies that have no logo yet).
--
-- Check afterwards:
--   select name, website, logo_url from companies where active order by website nulls first, name;

-- 1. New columns. website: a plain lower-case domain (no https://, no path). logo_url: https only.
alter table public.companies add column if not exists website  text;
alter table public.companies add column if not exists logo_url text;

alter table public.companies drop constraint if exists companies_website_format;
alter table public.companies add constraint companies_website_format check (
  website is null or (length(website) <= 253 and website ~ '^([a-z0-9]([a-z0-9-]*[a-z0-9])?\.)+[a-z]{2,}$'));

alter table public.companies drop constraint if exists companies_logo_url_format;
alter table public.companies add constraint companies_logo_url_format check (
  logo_url is null or (length(logo_url) <= 500 and logo_url ~ '^https://[^[:space:]]+$'));

-- 2. The public bucket for the logos: at most 512 KB per file, images only (what fetch_logos.py uploads).
--    Run again, it puts these settings back (e.g. if the bucket was switched to private by hand).
insert into storage.buckets (id, name, public, file_size_limit, allowed_mime_types)
values ('company-logos', 'company-logos', true, 524288,
        array['image/png', 'image/jpeg', 'image/gif', 'image/webp', 'image/x-icon', 'image/vnd.microsoft.icon'])
on conflict (id) do update set public = true,
                               file_size_limit = excluded.file_size_limit,
                               allowed_mime_types = excluded.allowed_mime_types;

-- 3. Websites. Matched by (ats_type, ats_slug), the companies' unique key; a company whose slug was changed later
--    is still found by its name (part 4). Only empty websites are filled, so a website fixed by hand stays.
--    The list lives in a temporary table (only this session sees it), removed again at the end.
drop table if exists pg_temp.company_websites;
create temporary table company_websites (name text, ats_type text, ats_slug text, website text);

insert into company_websites (name, ats_type, ats_slug, website) values
  -- seed_companies.sql (16)
  ('Qualcomm',              'eightfold',       'careers.qualcomm.com/qualcomm.com',                   'qualcomm.com'),
  ('NVIDIA',                'eightfold',       'nvidia.eightfold.ai/nvidia.com',                      'nvidia.com'),
  ('Micron Technology',     'eightfold',       'micron.eightfold.ai/micron.com',                      'micron.com'),
  ('Lam Research',          'eightfold',       'lamresearch.eightfold.ai/lamresearch.com',            'lamresearch.com'),
  ('Texas Instruments',     'oraclecloud',     'edbz.fa.us2.oraclecloud.com/CX',                      'ti.com'),
  ('Honeywell',             'oraclecloud',     'ibqbjb.fa.ocs.oraclecloud.com/Honeywell',             'honeywell.com'),
  ('Renesas Electronics',   'smartrecruiters', 'RenesasElectronics',                                  'renesas.com'),
  ('onsemi',                'oraclecloud',     'hctz.fa.us2.oraclecloud.com/CX_1001',                 'onsemi.com'),
  ('Emerson',               'oraclecloud',     'hdjq.fa.us2.oraclecloud.com/CX_1',                    'emerson.com'),
  ('KPMG India',            'oraclecloud',     'ejgk.fa.em2.oraclecloud.com/CX_3',                    'kpmg.com'),
  ('Zensar Technologies',   'oraclecloud',     'fa-etvl-saasfaprod1.fa.ocs.oraclecloud.com/CX_1',     'zensar.com'),
  ('Accenture',             'workday',         'accenture/wd103/AccentureCareers',                    'accenture.com'),
  ('Intel',                 'workday',         'intel/wd1/External',                                  'intel.com'),
  ('Genpact',               'workday',         'genpact/wd108/External_Careers',                      'genpact.com'),
  ('Marvell',               'workday',         'marvell/wd1/MarvellCareers',                          'marvell.com'),
  ('Valeo',                 'workday',         'valeo/wd3/valeo_jobs',                                'valeo.com'),
  -- migration_step6.sql, GitHub (38)
  ('GitLab',                'greenhouse',      'gitlab',                                              'gitlab.com'),
  ('Okta',                  'greenhouse',      'okta',                                                'okta.com'),
  ('Zscaler',               'greenhouse',      'zscaler',                                             'zscaler.com'),
  ('Rubrik',                'greenhouse',      'rubrik',                                              'rubrik.com'),
  ('Stripe',                'greenhouse',      'stripe',                                              'stripe.com'),
  ('Databricks',            'greenhouse',      'databricks',                                          'databricks.com'),
  ('MongoDB',               'greenhouse',      'mongodb',                                             'mongodb.com'),
  ('Twilio',                'greenhouse',      'twilio',                                              'twilio.com'),
  ('Elastic',               'greenhouse',      'elastic',                                             'elastic.co'),
  ('Coinbase',              'greenhouse',      'coinbase',                                            'coinbase.com'),
  ('Airbnb',                'greenhouse',      'airbnb',                                              'airbnb.com'),
  ('InMobi',                'greenhouse',      'inmobi',                                              'inmobi.com'),
  ('Groww',                 'greenhouse',      'groww',                                               'groww.in'),
  ('Razorpay',              'greenhouse',      'razorpaysoftwareprivatelimited',                      'razorpay.com'),
  ('Sigmoid',               'greenhouse',      'sigmoid',                                             'sigmoid.com'),
  ('Druva',                 'greenhouse',      'druva',                                               'druva.com'),
  ('Observe.AI',            'greenhouse',      'observeai',                                           'observe.ai'),
  ('Turing',                'greenhouse',      'turing',                                              'turing.com'),
  ('Zeta',                  'lever',           'zeta',                                                'zeta.tech'),
  ('CRED',                  'lever',           'cred',                                                'cred.club'),
  ('Hevo Data',             'lever',           'hevodata',                                            'hevodata.com'),
  ('MindTickle',            'lever',           'mindtickle',                                          'mindtickle.com'),
  ('Meesho',                'lever',           'meesho',                                              'meesho.com'),
  ('Paytm',                 'lever',           'paytm',                                               'paytm.com'),
  ('Tekion',                'ashby',           'tekion',                                              'tekion.com'),
  ('Sarvam AI',             'ashby',           'sarvam',                                              'sarvam.ai'),
  ('Atlan',                 'ashby',           'atlan',                                               'atlan.com'),
  ('Swiggy',                'smartrecruiters', 'swiggy',                                              'swiggy.com'),
  ('Freshworks',            'smartrecruiters', 'freshworks',                                          'freshworks.com'),
  ('Bosch',                 'smartrecruiters', 'BoschGroup',                                          'bosch.com'),
  ('ServiceNow',            'smartrecruiters', 'ServiceNow',                                          'servicenow.com'),
  ('Amazon',                'amazon',          'IND',                                                 'amazon.com'),
  ('Google',                'google',          'India',                                               'google.com'),
  ('Wipro',                 'successfactors',  'careers.wipro.com',                                   'wipro.com'),
  ('HCLTech',               'successfactors',  'careers.hcltech.com',                                 'hcltech.com'),
  ('Capgemini',             'successfactors',  'careers.capgemini.com',                               'capgemini.com'),
  ('PayPal',                'eightfold',       'paypal.eightfold.ai/paypal.com',                      'paypal.com'),
  ('Cognizant GenC',        'webpage',         'https://careers.cognizant.com/india-en/pathways-to-cognizant/genc-program/', 'cognizant.com'),
  -- migration_step6.sql, Workday (26)
  ('Salesforce',            'workday',         'salesforce/wd12/External_Career_Site',                'salesforce.com'),
  ('Adobe',                 'workday',         'adobe/wd5/external_experienced',                      'adobe.com'),
  ('Cisco',                 'workday',         'cisco/wd5/Cisco_Careers',                             'cisco.com'),
  ('HP',                    'workday',         'hp/wd5/ExternalCareerSite',                           'hp.com'),
  ('HPE',                   'workday',         'hpe/wd5/Jobsathpe',                                   'hpe.com'),
  ('Target',                'workday',         'target/wd5/targetcareers',                            'target.com'),
  ('Mastercard',            'workday',         'mastercard/wd1/CorporateCareers',                     'mastercard.com'),
  ('Analog Devices',        'workday',         'analogdevices/wd1/External',                          'analog.com'),
  ('Cadence',               'workday',         'cadence/wd1/External_Careers',                        'cadence.com'),
  ('Applied Materials',     'workday',         'amat/wd1/External',                                   'appliedmaterials.com'),
  ('PwC',                   'workday',         'pwc/wd3/Global_Experienced_Careers',                  'pwc.com'),
  ('Morgan Stanley',        'workday',         'ms/wd5/External',                                     'morganstanley.com'),
  ('Deutsche Bank',         'workday',         'db/wd3/DBWebSite',                                    'db.com'),
  ('Lowe''s India',         'workday',         'lowes/wd5/LWS_External_CS',                           'lowes.com'),
  ('Samsung',               'workday',         'sec/wd3/Samsung_Careers',                             'samsung.com'),
  ('GE Vernova',            'workday',         'gevernova/wd5/Vernova_ExternalSite',                  'gevernova.com'),
  ('Aptiv',                 'workday',         'aptiv/wd5/APTIV_CAREERS',                             'aptiv.com'),
  ('DXC Technology',        'workday',         'dxctechnology/wd1/DXCJobs',                           'dxc.com'),
  ('Citi',                  'workday',         'citi/wd5/2',                                          'citi.com'),
  ('Thermo Fisher',         'workday',         'thermofisher/wd5/ThermoFisherCareers',                'thermofisher.com'),
  ('Philips',               'workday',         'philips/wd3/jobs-and-careers',                        'philips.com'),
  ('Synchrony',             'workday',         'synchronyfinancial/wd5/careers',                      'synchrony.com'),
  ('Barclays',              'workday',         'barclays/wd3/External_Career_Site_Barclays',          'home.barclays'),
  ('Ciena',                 'workday',         'ciena/wd5/Careers',                                   'ciena.com'),
  ('GE Aerospace',          'workday',         'geaerospace/wd5/GE_ExternalSite',                     'geaerospace.com'),
  ('Logitech',              'workday',         'logitech/wd5/Logitech',                               'logitech.com'),
  -- migration_step7.sql, companies (25)
  ('Broadcom',              'workday',         'broadcom/wd1/External_Career',                        'broadcom.com'),
  ('GlobalFoundries',       'workday',         'globalfoundries/wd1/External',                        'gf.com'),
  ('Renault Group',         'workday',         'alliancewd/wd3/renault-group-careers',                'renaultgroup.com'),
  ('eInfochips (Arrow)',    'workday',         'arrow/wd1/AC',                                        'einfochips.com'),
  ('Infineon Technologies', 'eightfold',       'jobs.infineon.com/infineon.com',                      'infineon.com'),
  ('Wabtec',                'smartrecruiters', 'Wabtec',                                              'wabteccorp.com'),
  ('Continental',           'smartrecruiters', 'Continental',                                         'continental.com'),
  ('Expleo',                'oraclecloud',     'iacfgs.fa.ocs.oraclecloud.com/Expleo',                'expleo.com'),
  ('Hexaware Technologies', 'oraclecloud',     'fa-etqo-saasfaprod1.fa.ocs.oraclecloud.com/CX_1',     'hexaware.com'),
  ('Oracle',                'oraclecloud',     'eeho.fa.us2.oraclecloud.com/CX_45001',                'oracle.com'),
  ('Deloitte',              'successfactors',  'southasiacareers.deloitte.com',                       'deloitte.com'),
  ('EY',                    'successfactors',  'careers.ey.com',                                      'ey.com'),
  ('Birlasoft',             'successfactors',  'jobs.birlasoft.com',                                  'birlasoft.com'),
  ('ZF Group',              'successfactors',  'jobs.zf.com',                                         'zf.com'),
  ('NTT DATA',              'phenom',          'careers.nttdata.com/global/en',                       'nttdata.com'),
  ('Tessolve',              'phenom',          'careers.tessolve.com/in/en',                          'tessolve.com'),
  ('Quest Global',          'phenom',          'careers.quest-global.com/global/en',                  'quest-global.com'),
  ('AMD',                   'jibe',            'careers.amd.com',                                     'amd.com'),
  ('InCore Semiconductors', 'zoho',            'incoresemi.zohorecruit.com',                          'incoresemi.com'),
  ('Skyroot Aerospace',     'zoho',            'skyroot.zohorecruit.in',                              'skyroot.in'),
  ('Arm',                   'talentbrew',      'careers.arm.com',                                     'arm.com'),
  ('Synopsys',              'talentbrew',      'careers.synopsys.com',                                'synopsys.com'),
  ('LTIMindtree',           'ripplehire',      'ltimindtree.ripplehire.com/xviyQvbnyYZdGtozXoNm',     'ltimindtree.com'),
  ('Tata Technologies',     'ripplehire',      'tatatechnologies.ripplehire.com/jjZIWXgr7fPCCF6T5yk4', 'tatatechnologies.com'),
  ('Mphasis',               'ripplehire',      'mphasis.ripplehire.com/ty4DfyWddnOrtpclQeia',         'mphasis.com'),
  -- migration_step7.sql, PSUs (15): the official site of each organisation (not its careers page host)
  ('BEL',                   'psu',             'https://bel-india.in/job-notifications/',             'bel-india.in'),
  ('ECIL',                  'psu',             'https://www.ecil.co.in/jobopenings',                  'ecil.co.in'),
  ('DRDO',                  'psu',             'https://www.drdo.gov.in/drdo/en/offerings/vacancies', 'drdo.gov.in'),
  ('ISRO',                  'psu',             'https://www.isro.gov.in/Careers.html',                'isro.gov.in'),
  ('BHEL',                  'psu',             'https://careers.bhel.in/index.jsp',                   'bhel.com'),
  ('POWERGRID',             'psu',             'https://www.powergrid.in/en/job-opportunities',       'powergrid.in'),
  ('C-DAC',                 'psu',             'https://www.cdac.in/index.aspx?id=current_jobs',      'cdac.in'),
  ('BARC',                  'psu',             'https://www.barc.gov.in/careers/recruitment.html',    'barc.gov.in'),
  ('SCL',                   'psu',             'https://www.scl.gov.in/career.html',                  'scl.gov.in'),
  ('HPCL',                  'psu',             'https://www.hindustanpetroleum.com/job-openings',     'hindustanpetroleum.com'),
  ('SAIL',                  'psu',             'https://sailcareers.com/',                            'sail.co.in'),
  ('MIDHANI',               'psu',             'https://midhani-india.in/department_hrd/career-at-midhani/', 'midhani-india.in'),
  ('NTPC',                  'psu',             'https://careers.ntpc.co.in/recruitment/',             'ntpc.co.in'),
  ('BEML',                  'psu',             'https://www.bemlindia.in/careers/',                   'bemlindia.in'),
  ('ITI Limited',           'psu',             'https://www.itiltd.in/careers.php?lan=en',            'itiltd.in'),
  -- migration_step13_more_companies.sql, GitHub (17)
  ('Dell Technologies',     'oraclecloud',     'enterpriseplatform.dell.com/careers',                 'dell.com'),
  ('Uber',                  'oraclecloud',     'iaziqy.fa.ocs.oraclecloud.com/UberCareers',           'uber.com'),
  ('JPMorgan Chase',        'oraclecloud',     'jpmc.fa.oraclecloud.com/CX_1001',                     'jpmorganchase.com'),
  ('Microsoft',             'eightfold',       'apply.careers.microsoft.com/microsoft.com',           'microsoft.com'),
  ('Western Digital',       'smartrecruiters', 'WesternDigital',                                      'westerndigital.com'),
  ('LinkedIn',              'smartrecruiters', 'LinkedIn3',                                           'linkedin.com'),
  ('Experian',              'smartrecruiters', 'Experian',                                            'experian.com'),
  ('AbbVie',                'smartrecruiters', 'AbbVie',                                              'abbvie.com'),
  ('NielsenIQ',             'smartrecruiters', 'NielsenIQ',                                           'nielseniq.com'),
  ('Nestle',                'successfactors',  'jobdetails.nestle.com',                               'nestle.com'),
  ('Tata Motors',           'successfactors',  'careers.tatamotors.com',                              'tatamotors.com'),
  ('Asian Paints',          'successfactors',  'careers.asianpaints.com',                             'asianpaints.com'),
  ('Vodafone (VOIS)',       'successfactors',  'opportunities.vodafone.com',                          'vodafone.com'),
  ('DHL',                   'phenom',          'careers.dhl.com/global/en',                           'dhl.com'),
  ('Intuit',                'talentbrew',      'jobs.intuit.com',                                     'intuit.com'),
  ('Zoho',                  'zoho',            'careers.zohocorp.com',                                'zoho.com'),
  ('FamPay',                'lever',           'fampay',                                              'fampay.in'),
  -- migration_step13_more_companies.sql, Workday (15)
  ('Visa',                  'workday',         'visa/wd5/Visa',                                       'visa.com'),
  ('State Street',          'workday',         'statestreet/wd1/Global',                              'statestreet.com'),
  ('Novartis',              'workday',         'novartis/wd3/Novartis_Careers',                       'novartis.com'),
  ('ABB',                   'workday',         'abb/wd3/external_career_page',                        'abb.com'),
  ('Unilever (HUL)',        'workday',         'unilever/wd3/Unilever_Experienced_Professionals',     'unilever.com'),
  ('AstraZeneca',           'workday',         'astrazeneca/wd3/Careers',                             'astrazeneca.com'),
  ('GSK',                   'workday',         'gsk/wd5/GSKCareers',                                  'gsk.com'),
  ('Nike',                  'workday',         'nike/wd1/nke',                                        'nike.com'),
  ('Procter & Gamble',      'workday',         'pg/wd5/1000',                                         'pg.com'),
  ('Shell',                 'workday',         'shell/wd3/ShellCareers',                              'shell.com'),
  ('bp',                    'workday',         'bpinternational/wd3/bpCareers',                       'bp.com'),
  ('BrowserStack',          'workday',         'browserstack/wd3/External',                           'browserstack.com'),
  ('Zebra Technologies',    'workday',         'zebra/wd501/Zebra_careers',                           'zebra.com'),
  ('Motorola Solutions',    'workday',         'motorolasolutions/wd5/Careers',                       'motorolasolutions.com'),
  ('Equinix',               'workday',         'equinix/wd1/External',                                'equinix.com'),
  -- migration_step19_more_sectors.sql (70)
  ('MSD',                   'phenom',          'jobs.msd.com/gb/en',                                  'msd.com'),
  ('Eli Lilly',             'phenom',          'careers.lilly.com/us/en',                             'lilly.com'),
  ('Takeda',                'talentbrew',      'jobs.takeda.com',                                     'takeda.com'),
  ('ICON plc',              'talentbrew',      'careers.iconplc.com',                                 'iconplc.com'),
  ('Sun Pharma',            'successfactors',  'careers.sunpharma.com',                               'sunpharma.com'),
  ('Lupin',                 'successfactors',  'careers.lupin.com',                                   'lupin.com'),
  ('Syngene',               'successfactors',  'careers.syngeneintl.com',                             'syngeneintl.com'),
  ('Novo Nordisk',          'successfactors',  'careers.novonordisk.com',                             'novonordisk.com'),
  ('Indegene',              'successfactors',  'careers.indegene.com',                                'indegene.com'),
  ('Haleon',                'eightfold',       'careers.haleon.com/haleon.com',                       'haleon.com'),
  ('Merck KGaA',            'phenom',          'careers.merckgroup.com/global/en',                    'merckgroup.com'),
  ('Veeva Systems',         'lever',           'veeva',                                               'veeva.com'),
  ('Roche',                 'phenom',          'careers.roche.com/global/en',                         'roche.com'),
  ('Danaher',               'phenom',          'jobs.danaher.com/global/en',                          'danaher.com'),
  ('GE HealthCare',         'phenom',          'careers.gehealthcare.com/global/en',                  'gehealthcare.com'),
  ('Zimmer Biomet',         'phenom',          'careers.zimmerbiomet.com/us/en',                      'zimmerbiomet.com'),
  ('Abbott',                'phenom',          'www.jobs.abbott/us/en',                               'abbott.com'),
  ('Boston Scientific',     'eightfold',       'bostonscientific.eightfold.ai/bostonscientific.com',  'bostonscientific.com'),
  ('Dexcom',                'eightfold',       'dexcom.eightfold.ai/dexcom.com',                      'dexcom.com'),
  ('Dozee',                 'lever',           'dozee',                                               'dozee.health'),
  ('Meril',                 'zoho',            'merillife.zohorecruit.in',                            'merillife.com'),
  ('BASF',                  'successfactors',  'basf.jobs',                                           'basf.com'),
  ('Clariant',              'successfactors',  'careers.clariant.com',                                'clariant.com'),
  ('Ecolab',                'phenom',          'jobs.ecolab.com/global/en',                           'ecolab.com'),
  ('UPL',                   'successfactors',  'careers.upl-ltd.com',                                 'upl-ltd.com'),
  ('Syngenta',              'smartrecruiters', 'SyngentaGroup',                                       'syngenta.com'),
  ('Corteva',               'eightfold',       'corteva.eightfold.ai/corteva.com',                    'corteva.com'),
  ('Bunge',                 'successfactors',  'jobs.bunge.com',                                      'bunge.com'),
  ('Louis Dreyfus Company', 'smartrecruiters', 'LouisDreyfusCompany',                                 'ldc.com'),
  ('CNH',                   'successfactors',  'join.cnh.com',                                        'cnh.com'),
  ('Godrej Industries Group', 'phenom',        'careers.godrejindustries.com/in/en',                  'godrejindustries.com'),
  ('Colgate-Palmolive',     'successfactors',  'jobs.colgate.com',                                    'colgatepalmolive.com'),
  ('Reckitt',               'successfactors',  'careers.reckitt.com',                                 'reckitt.com'),
  ('PepsiCo',               'jibe',            'www.pepsicojobs.com',                                 'pepsico.com'),
  ('Mondelez',              'phenom',          'recruiting.mdlz.com/global/en',                       'mondelezinternational.com'),
  ('Mars',                  'phenom',          'careers.mars.com/in/en',                              'mars.com'),
  ('McCain',                'phenom',          'careers.mccain.com/us/en',                            'mccain.com'),
  ('Kraft Heinz',           'eightfold',       'kraftheinz.eightfold.ai/kraftheinz.com',              'kraftheinzcompany.com'),
  ('Hero MotoCorp',         'successfactors',  'jobs.heromotocorp.com',                               'heromotocorp.com'),
  ('Mahindra',              'successfactors',  'jobs.mahindracareers.com',                            'mahindra.com'),
  ('Royal Enfield',         'phenom',          'careers.royalenfield.com/us/en',                      'royalenfield.com'),
  ('Ultraviolette',         'zoho',            'ultraviolette.zohorecruit.in',                        'ultraviolette.com'),
  ('ChargePoint',           'greenhouse',      'chargepoint',                                         'chargepoint.com'),
  ('Vestas',                'successfactors',  'careers.vestas.com',                                  'vestas.com'),
  ('Tata Power',            'successfactors',  'careers.tatapower.com',                               'tatapower.com'),
  ('Halliburton',           'talentbrew',      'careers.halliburton.com',                             'halliburton.com'),
  ('Atlas Copco',           'successfactors',  'www.jobs.atlascopcogroup.com',                        'atlascopcogroup.com'),
  ('Danfoss',               'successfactors',  'jobs.danfoss.com',                                    'danfoss.com'),
  ('Schindler',             'successfactors',  'job.schindler.com',                                   'schindler.com'),
  ('Trane Technologies',    'phenom',          'careers.tranetechnologies.com/global/en',             'tranetechnologies.com'),
  ('Eaton',                 'eightfold',       'eaton.eightfold.ai/eaton.com',                        'eaton.com'),
  ('Tata Steel',            'ripplehire',      'tatasteel.ripplehire.com/kYAz91uy1lFDi6FeSiRZ',       'tatasteel.com'),
  ('Alstom',                'successfactors',  'jobsearch.alstom.com',                                'alstom.com'),
  ('CynLr',                 'ashby',           'cynlr',                                               'cynlr.com'),
  ('RTX',                   'phenom',          'careers.rtx.com/global/en',                           'rtx.com'),
  ('Thales',                'phenom',          'careers.thalesgroup.com/global/en',                   'thalesgroup.com'),
  ('Boeing',                'talentbrew',      'jobs.boeing.com',                                     'boeing.com'),
  ('Agnikul Cosmos',        'zoho',            'agnikul.zohorecruit.in',                              'agnikul.in'),
  ('Kuehne+Nagel',          'phenom',          'jobs.kuehne-nagel.com/global/en',                     'kuehne-nagel.com'),
  ('UPS',                   'phenom',          'www.jobs-ups.com/imea/en',                            'ups.com'),
  ('Expeditors',            'smartrecruiters', 'Expeditors',                                          'expeditors.com'),
  ('Standard Chartered',    'successfactors',  'jobs.standardchartered.com',                          'sc.com'),
  ('Tata AIG',              'successfactors',  'careers.tataaig.com',                                 'tataaig.com'),
  ('Tide',                  'greenhouse',      'tide',                                                'tide.co'),
  ('Fiserv',                'phenom',          'careers.fiserv.com/us/en',                            'fiserv.com'),
  ('FIS',                   'phenom',          'careers.fisglobal.com/us/en',                         'fisglobal.com'),
  ('S&P Global',            'jibe',            'careers.spglobal.com',                                'spglobal.com'),
  ('BlackRock',             'talentbrew',      'careers.blackrock.com',                               'blackrock.com'),
  ('Pearson',               'oraclecloud',     'hccz.fa.em3.oraclecloud.com/CX_2',                    'pearson.com'),
  ('Coursera',              'greenhouse',      'coursera',                                            'coursera.org');

update public.companies c
set website = w.website
from company_websites w
where c.ats_type = w.ats_type and c.ats_slug = w.ats_slug and c.website is null;

-- 4. Fallback by name (exact, any case) for a company whose slug was changed after it was added.
update public.companies c
set website = w.website
from company_websites w
where c.website is null and lower(c.name) = lower(w.name)
  and (select count(*) from public.companies same where lower(same.name) = lower(c.name)) = 1;

drop table if exists pg_temp.company_websites;

-- 5. Lists (as notices in the SQL editor's output) every active company still without a website.
do $$
declare
  missing text;
begin
  select string_agg(name, ', ' order by name) into missing
  from public.companies where active and website is null;
  if missing is not null then
    raise notice 'Active companies without a website (no logo until it is set): %', missing;
  end if;
end $$;

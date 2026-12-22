insert into companies (name, ats_type, ats_slug, careers_url, fetch_filter) values
  ('Qualcomm',          'eightfold',       'careers.qualcomm.com/qualcomm.com',        'https://careers.qualcomm.com/careers',                 'India'),
  ('NVIDIA',            'eightfold',       'nvidia.eightfold.ai/nvidia.com',           'https://nvidia.eightfold.ai/careers',                  'India'),
  ('Micron Technology', 'eightfold',       'micron.eightfold.ai/micron.com',           'https://micron.eightfold.ai/careers',                  'India'),
  ('Lam Research',      'eightfold',       'lamresearch.eightfold.ai/lamresearch.com', 'https://lamresearch.eightfold.ai/careers',             'India'),
  ('Texas Instruments', 'oraclecloud',     'edbz.fa.us2.oraclecloud.com/CX',           'https://careers.ti.com/en/sites/CX',                   'India'),
  ('Honeywell',         'oraclecloud',     'ibqbjb.fa.ocs.oraclecloud.com/Honeywell',  'https://careers.honeywell.com/en/sites/Honeywell',     'India'),
  ('Renesas Electronics','smartrecruiters','RenesasElectronics',                       'https://jobs.smartrecruiters.com/RenesasElectronics',  'in'),
  ('onsemi',            'oraclecloud',     'hctz.fa.us2.oraclecloud.com/CX_1001',      'https://www.onsemi.com/careers',                       'India'),
  ('Emerson',           'oraclecloud',     'hdjq.fa.us2.oraclecloud.com/CX_1',         'https://www.emerson.com/en/corporate/careers',         'India'),
  ('KPMG India',        'oraclecloud',     'ejgk.fa.em2.oraclecloud.com/CX_3',         'https://kpmg.com/in/en/careers.html',                  'India'),
  ('Zensar Technologies','oraclecloud',    'fa-etvl-saasfaprod1.fa.ocs.oraclecloud.com/CX_1', 'https://www.zensar.com/careers',                'India'),
  -- Workday companies: GitHub is refused, so these are checked from the PC (run_workday.bat).
  ('Accenture',         'workday',         'accenture/wd103/AccentureCareers',         'https://www.accenture.com/in-en/careers',              'India'),
  ('Intel',             'workday',         'intel/wd1/External',                       'https://jobs.intel.com',                               'India'),
  ('Genpact',           'workday',         'genpact/wd108/External_Careers',           'https://www.genpact.com/careers',                      'India'),
  ('Marvell',           'workday',         'marvell/wd1/MarvellCareers',               'https://www.marvell.com/company/careers.html',         'India'),
  ('Valeo',             'workday',         'valeo/wd3/valeo_jobs',                     'https://www.valeo.com/en/careers',                     'India')
on conflict (ats_type, ats_slug) do nothing;
-- 64 more companies (Amazon, Google, Wipro, HCLTech, Capgemini, Swiggy, Paytm, Cisco, Citi...) are in
-- migration_step6.sql, which also adds the ashby / amazon / google / successfactors reader names.
-- 40 more (25 companies and 15 PSUs) are in migration_step7.sql, which also adds the newer reader names.
-- 32 more (17 checked from GitHub, 15 Workday from the PC) are in migration_step13_more_companies.sql.
-- 70 more outside tech (pharma, healthcare, chemicals, agriculture, FMCG, automotive/EV, energy, manufacturing,
-- aerospace, logistics, banking/fintech, edtech; all checked from GitHub) are in migration_step19_more_sectors.sql.
-- 4 more in aerospace, space and drones (The ePlane Company, Airbound, Vecros, SES; all checked from GitHub, with
-- their website) are in migration_step21_aerospace.sql.
-- 8 more read by the new keka / workable readers and the webpage 'heading:' option (VyomIC, Aequs, SatSure,
-- Sarla Aviation, Astrome, CropIn, Exponent Energy, Teachmint) are in migration_step22_more_readers.sql, which
-- also adds the reader names keka and workable.
-- Airbus (Workday, Supabase Edge checker, PC as backup) is in migration_step23_airbus.sql.
-- Workday companies answer "429 Too Many Requests" to GitHub's servers, so the PC checks them.

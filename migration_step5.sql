-- Step 5: allow the new reader types and add the companies that passed their test.
alter table companies drop constraint companies_ats_type_check;
alter table companies add constraint companies_ats_type_check
  check (ats_type in ('greenhouse', 'lever', 'workday', 'eightfold', 'smartrecruiters', 'oraclecloud', 'icims', 'webpage'));

insert into companies (name, ats_type, ats_slug, careers_url, fetch_filter) values
  ('Micron Technology', 'eightfold',       'micron.eightfold.ai/micron.com',          'https://micron.eightfold.ai/careers',                  'India'),
  ('Lam Research',      'eightfold',       'lamresearch.eightfold.ai/lamresearch.com', 'https://lamresearch.eightfold.ai/careers',            'India'),
  ('Texas Instruments', 'oraclecloud',     'edbz.fa.us2.oraclecloud.com/CX',          'https://careers.ti.com/en/sites/CX',                   'India'),
  ('Honeywell',         'oraclecloud',     'ibqbjb.fa.ocs.oraclecloud.com/Honeywell', 'https://careers.honeywell.com/en/sites/Honeywell',    'India'),
  ('Renesas Electronics','smartrecruiters','RenesasElectronics',                      'https://jobs.smartrecruiters.com/RenesasElectronics',  'in')
on conflict (ats_type, ats_slug) do nothing;

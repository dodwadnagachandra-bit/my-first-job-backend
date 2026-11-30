insert into companies (name, ats_type, ats_slug, careers_url, fetch_filter) values
  ('Qualcomm',          'eightfold',       'careers.qualcomm.com/qualcomm.com',        'https://careers.qualcomm.com/careers',                 'India'),
  ('NVIDIA',            'eightfold',       'nvidia.eightfold.ai/nvidia.com',           'https://nvidia.eightfold.ai/careers',                  'India'),
  ('Micron Technology', 'eightfold',       'micron.eightfold.ai/micron.com',           'https://micron.eightfold.ai/careers',                  'India'),
  ('Lam Research',      'eightfold',       'lamresearch.eightfold.ai/lamresearch.com', 'https://lamresearch.eightfold.ai/careers',             'India'),
  ('Texas Instruments', 'oraclecloud',     'edbz.fa.us2.oraclecloud.com/CX',           'https://careers.ti.com/en/sites/CX',                   'India'),
  ('Honeywell',         'oraclecloud',     'ibqbjb.fa.ocs.oraclecloud.com/Honeywell',  'https://careers.honeywell.com/en/sites/Honeywell',     'India'),
  ('Renesas Electronics','smartrecruiters','RenesasElectronics',                       'https://jobs.smartrecruiters.com/RenesasElectronics',  'in')
on conflict (ats_type, ats_slug) do nothing;
-- Still being tested: Workday companies (Accenture, Genpact, Marvell, Valeo, Intel), Oracle Cloud
-- (onsemi, Emerson, KPMG, Zensar), Arm (iCIMS). Not yet supported: Google, Microsoft, Infosys, BMW.

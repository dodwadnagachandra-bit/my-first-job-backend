-- My First Job: step 19 - 70 companies outside tech/semiconductors: pharma & biotech, healthcare & medical devices,
-- chemicals, agriculture, FMCG, automotive/EV, energy, manufacturing, aerospace & defence, logistics, banking/fintech
-- and edtech. Every one was tested live with code/check_feed.py on 11 Dec 2026; data/step19_candidates.csv lists
-- them and every company tried but NOT added, with the reason.
-- All are checked from GitHub (every 15 min). No Workday companies (the Supabase Workday checker is near capacity;
-- good ones are marked "workday - later" in the CSV) and no PSUs.
-- No new reader names: every ats_type below is already allowed by migration_step7.sql.
-- Filters: phenom/talentbrew/eightfold/oraclecloud/successfactors/jibe/ripplehire 'India'; smartrecruiters 'in';
-- greenhouse/lever/ashby the usual India-and-big-cities pattern; zoho none (these Zoho sites list only Indian jobs).
-- SuccessFactors note: its RSS search has no location check, so a few non-Indian jobs can slip in; only sites where
-- nearly all of the newest 20 were in India were added (Volvo Group was left out: too many non-Indian jobs).
-- Estimated extra GitHub run time: about 3 minutes per run (measured reader time about 2.5 min + database work);
-- the GitHub job time limit was raised from 10 to 14 min for it (.github/workflows/check-jobs.yml).
-- Safe to run twice: a company whose (ats_type, ats_slug) already exists is skipped.

insert into companies (name, ats_type, ats_slug, careers_url, fetch_filter) values
  -- Pharma & biotech (12)
  ('MSD',                                   'phenom',          'jobs.msd.com/gb/en',                                'https://jobs.msd.com', 'India'),
  ('Eli Lilly',                             'phenom',          'careers.lilly.com/us/en',                           'https://careers.lilly.com', 'India'),
  ('Takeda',                                'talentbrew',      'jobs.takeda.com',                                   'https://jobs.takeda.com', 'India'),
  ('ICON plc',                              'talentbrew',      'careers.iconplc.com',                               'https://careers.iconplc.com', 'India'),
  ('Sun Pharma',                            'successfactors',  'careers.sunpharma.com',                             'https://careers.sunpharma.com', 'India'),
  ('Lupin',                                 'successfactors',  'careers.lupin.com',                                 'https://careers.lupin.com', 'India'),
  ('Syngene',                               'successfactors',  'careers.syngeneintl.com',                           'https://careers.syngeneintl.com', 'India'),
  ('Novo Nordisk',                          'successfactors',  'careers.novonordisk.com',                           'https://careers.novonordisk.com', 'India'),
  ('Indegene',                              'successfactors',  'careers.indegene.com',                              'https://careers.indegene.com', 'India'),
  ('Haleon',                                'eightfold',       'careers.haleon.com/haleon.com',                     'https://careers.haleon.com', 'India'),
  ('Merck KGaA',                            'phenom',          'careers.merckgroup.com/global/en',                  'https://careers.merckgroup.com', 'India'),
  ('Veeva Systems',                         'lever',           'veeva',                                             'https://careers.veeva.com',
   'India|Bengaluru|Bangalore|Hyderabad|Pune|Mumbai|Chennai|Gurugram|Gurgaon|Noida|Delhi|Kolkata|Ahmedabad|Kochi|Jaipur'),
  -- Healthcare & medical devices (9)
  ('Roche',                                 'phenom',          'careers.roche.com/global/en',                       'https://careers.roche.com', 'India'),
  ('Danaher',                               'phenom',          'jobs.danaher.com/global/en',                        'https://jobs.danaher.com', 'India'),
  ('GE HealthCare',                         'phenom',          'careers.gehealthcare.com/global/en',                'https://careers.gehealthcare.com', 'India'),
  ('Zimmer Biomet',                         'phenom',          'careers.zimmerbiomet.com/us/en',                    'https://careers.zimmerbiomet.com', 'India'),
  ('Abbott',                                'phenom',          'www.jobs.abbott/us/en',                             'https://www.jobs.abbott', 'India'),
  ('Boston Scientific',                     'eightfold',       'bostonscientific.eightfold.ai/bostonscientific.com', 'https://jobs.bostonscientific.com', 'India'),
  ('Dexcom',                                'eightfold',       'dexcom.eightfold.ai/dexcom.com',                    'https://careers.dexcom.com', 'India'),
  ('Dozee',                                 'lever',           'dozee',                                             'https://jobs.lever.co/dozee',
   'India|Bengaluru|Bangalore|Hyderabad|Pune|Mumbai|Chennai|Gurugram|Gurgaon|Noida|Delhi|Kolkata|Ahmedabad|Kochi|Jaipur'),
  ('Meril',                                 'zoho',            'merillife.zohorecruit.in',                          'https://www.merillife.com/careers', null),
  -- Chemicals (3)
  ('BASF',                                  'successfactors',  'basf.jobs',                                         'https://basf.jobs', 'India'),
  ('Clariant',                              'successfactors',  'careers.clariant.com',                              'https://careers.clariant.com', 'India'),
  ('Ecolab',                                'phenom',          'jobs.ecolab.com/global/en',                         'https://jobs.ecolab.com', 'India'),
  -- Agriculture (7)
  ('UPL',                                   'successfactors',  'careers.upl-ltd.com',                               'https://careers.upl-ltd.com', 'India'),
  ('Syngenta',                              'smartrecruiters', 'SyngentaGroup',                                     'https://www.syngenta.com/careers', 'in'),
  ('Corteva',                               'eightfold',       'corteva.eightfold.ai/corteva.com',                  'https://careers.corteva.com', 'India'),
  ('Bunge',                                 'successfactors',  'jobs.bunge.com',                                    'https://jobs.bunge.com', 'India'),
  ('Louis Dreyfus Company',                 'smartrecruiters', 'LouisDreyfusCompany',                               'https://jobs.smartrecruiters.com/LouisDreyfusCompany', 'in'),
  ('CNH',                                   'successfactors',  'join.cnh.com',                                      'https://join.cnh.com', 'India'),
  ('Godrej Industries Group',               'phenom',         'careers.godrejindustries.com/in/en',                'https://careers.godrejindustries.com', 'India'),
  -- FMCG (7)
  ('Colgate-Palmolive',                     'successfactors',  'jobs.colgate.com',                                  'https://jobs.colgate.com', 'India'),
  ('Reckitt',                               'successfactors',  'careers.reckitt.com',                               'https://careers.reckitt.com', 'India'),
  ('PepsiCo',                               'jibe',            'www.pepsicojobs.com',                               'https://www.pepsicojobs.com', 'India'),
  ('Mondelez',                              'phenom',          'recruiting.mdlz.com/global/en',                     'https://www.mondelezinternational.com/careers/', 'India'),
  ('Mars',                                  'phenom',          'careers.mars.com/in/en',                            'https://careers.mars.com', 'India'),
  ('McCain',                                'phenom',          'careers.mccain.com/us/en',                          'https://careers.mccain.com', 'India'),
  ('Kraft Heinz',                           'eightfold',       'kraftheinz.eightfold.ai/kraftheinz.com',            'https://careers.kraftheinz.com', 'India'),
  -- Automotive & EV (5)
  ('Hero MotoCorp',                         'successfactors',  'jobs.heromotocorp.com',                             'https://jobs.heromotocorp.com', 'India'),
  ('Mahindra',                              'successfactors',  'jobs.mahindracareers.com',                          'https://jobs.mahindracareers.com', 'India'),
  ('Royal Enfield',                         'phenom',          'careers.royalenfield.com/us/en',                    'https://careers.royalenfield.com', 'India'),
  ('Ultraviolette',                         'zoho',            'ultraviolette.zohorecruit.in',                      'https://www.ultraviolette.com/careers', null),
  ('ChargePoint',                           'greenhouse',      'chargepoint',                                       'https://www.chargepoint.com/about/opportunities',
   'India|Bengaluru|Bangalore|Hyderabad|Pune|Mumbai|Chennai|Gurugram|Gurgaon|Noida|Delhi|Kolkata|Ahmedabad|Kochi|Jaipur'),
  -- Energy (3)
  ('Vestas',                                'successfactors',  'careers.vestas.com',                                'https://careers.vestas.com', 'India'),
  ('Tata Power',                            'successfactors',  'careers.tatapower.com',                             'https://careers.tatapower.com', 'India'),
  ('Halliburton',                           'talentbrew',      'careers.halliburton.com',                           'https://careers.halliburton.com', 'India'),
  -- Manufacturing & industrial (8)
  ('Atlas Copco',                           'successfactors',  'www.jobs.atlascopcogroup.com',                      'https://www.atlascopcogroup.com/en/careers', 'India'),
  ('Danfoss',                               'successfactors',  'jobs.danfoss.com',                                  'https://jobs.danfoss.com', 'India'),
  ('Schindler',                             'successfactors',  'job.schindler.com',                                 'https://job.schindler.com', 'India'),
  ('Trane Technologies',                    'phenom',          'careers.tranetechnologies.com/global/en',           'https://careers.tranetechnologies.com', 'India'),
  ('Eaton',                                 'eightfold',       'eaton.eightfold.ai/eaton.com',                      'https://eaton.eightfold.ai/careers', 'India'),
  ('Tata Steel',                            'ripplehire',      'tatasteel.ripplehire.com/kYAz91uy1lFDi6FeSiRZ',     'https://www.tatasteel.com/careers/', 'India'),
  ('Alstom',                                'successfactors',  'jobsearch.alstom.com',                              'https://jobsearch.alstom.com', 'India'),
  ('CynLr',                                 'ashby',           'cynlr',                                             'https://jobs.ashbyhq.com/cynlr',
   'India|Bengaluru|Bangalore|Hyderabad|Pune|Mumbai|Chennai|Gurugram|Gurgaon|Noida|Delhi|Kolkata|Ahmedabad|Kochi|Jaipur'),
  -- Aerospace & defence (4)
  ('RTX',                                   'phenom',          'careers.rtx.com/global/en',                         'https://careers.rtx.com', 'India'),
  ('Thales',                                'phenom',          'careers.thalesgroup.com/global/en',                 'https://careers.thalesgroup.com', 'India'),
  ('Boeing',                                'talentbrew',      'jobs.boeing.com',                                   'https://jobs.boeing.com', 'India'),
  ('Agnikul Cosmos',                        'zoho',            'agnikul.zohorecruit.in',                            'https://agnikul.in/careers/', null),
  -- Logistics (3)
  ('Kuehne+Nagel',                          'phenom',          'jobs.kuehne-nagel.com/global/en',                   'https://jobs.kuehne-nagel.com', 'India'),
  ('UPS',                                   'phenom',          'www.jobs-ups.com/imea/en',                          'https://www.jobs-ups.com', 'India'),
  ('Expeditors',                            'smartrecruiters', 'Expeditors',                                        'https://jobs.smartrecruiters.com/Expeditors', 'in'),
  -- Fintech & banking (7)
  ('Standard Chartered',                    'successfactors',  'jobs.standardchartered.com',                        'https://jobs.standardchartered.com', 'India'),
  ('Tata AIG',                              'successfactors',  'careers.tataaig.com',                               'https://careers.tataaig.com', 'India'),
  ('Tide',                                  'greenhouse',      'tide',                                              'https://www.tide.co/careers/',
   'India|Bengaluru|Bangalore|Hyderabad|Pune|Mumbai|Chennai|Gurugram|Gurgaon|Noida|Delhi|Kolkata|Ahmedabad|Kochi|Jaipur'),
  ('Fiserv',                                'phenom',          'careers.fiserv.com/us/en',                          'https://careers.fiserv.com', 'India'),
  ('FIS',                                   'phenom',          'careers.fisglobal.com/us/en',                       'https://careers.fisglobal.com', 'India'),
  ('S&P Global',                            'jibe',            'careers.spglobal.com',                              'https://careers.spglobal.com', 'India'),
  ('BlackRock',                             'talentbrew',      'careers.blackrock.com',                             'https://careers.blackrock.com', 'India'),
  -- Edtech (2)
  ('Pearson',                               'oraclecloud',     'hccz.fa.em3.oraclecloud.com/CX_2',                  'https://pearson.jobs', 'India'),
  ('Coursera',                              'greenhouse',      'coursera',                                          'https://careers.coursera.com',
   'India|Bengaluru|Bangalore|Hyderabad|Pune|Mumbai|Chennai|Gurugram|Gurgaon|Noida|Delhi|Kolkata|Ahmedabad|Kochi|Jaipur')
on conflict (ats_type, ats_slug) do nothing;

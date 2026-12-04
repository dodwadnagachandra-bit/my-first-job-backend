-- Step 6: four new readers (ashby, amazon, google, successfactors) and 64 more companies.

-- 1. Allow the new reader names in companies.ats_type.
alter table companies drop constraint companies_ats_type_check;
alter table companies add constraint companies_ats_type_check check (ats_type in (
  'greenhouse', 'lever', 'workday', 'eightfold', 'smartrecruiters', 'oraclecloud', 'icims', 'webpage',
  'ashby', 'amazon', 'google', 'successfactors'));

-- 2. Companies checked from GitHub. Added switched OFF (active = false) until the new code is on GitHub;
--    then run part 4 below to switch them on.
--    Filter for greenhouse/lever/ashby = a pattern the job location must match.
insert into companies (name, ats_type, ats_slug, careers_url, fetch_filter, active) values
  ('GitLab',          'greenhouse', 'gitlab',      'https://about.gitlab.com/jobs/',       'India|Bengaluru|Bangalore|Hyderabad|Pune|Mumbai|Chennai|Gurugram|Gurgaon|Noida|Delhi|Kolkata|Ahmedabad|Kochi|Jaipur', false),
  ('Okta',            'greenhouse', 'okta',        'https://www.okta.com/company/careers/', 'India|Bengaluru|Bangalore|Hyderabad|Pune|Mumbai|Chennai|Gurugram|Gurgaon|Noida|Delhi|Kolkata|Ahmedabad|Kochi|Jaipur', false),
  ('Zscaler',         'greenhouse', 'zscaler',     'https://www.zscaler.com/careers',      'India|Bengaluru|Bangalore|Hyderabad|Pune|Mumbai|Chennai|Gurugram|Gurgaon|Noida|Delhi|Kolkata|Ahmedabad|Kochi|Jaipur', false),
  ('Rubrik',          'greenhouse', 'rubrik',      'https://www.rubrik.com/company/careers', 'India|Bengaluru|Bangalore|Hyderabad|Pune|Mumbai|Chennai|Gurugram|Gurgaon|Noida|Delhi|Kolkata|Ahmedabad|Kochi|Jaipur', false),
  ('Stripe',          'greenhouse', 'stripe',      'https://stripe.com/jobs',              'India|Bengaluru|Bangalore|Hyderabad|Pune|Mumbai|Chennai|Gurugram|Gurgaon|Noida|Delhi|Kolkata|Ahmedabad|Kochi|Jaipur', false),
  ('Databricks',      'greenhouse', 'databricks',  'https://www.databricks.com/company/careers', 'India|Bengaluru|Bangalore|Hyderabad|Pune|Mumbai|Chennai|Gurugram|Gurgaon|Noida|Delhi|Kolkata|Ahmedabad|Kochi|Jaipur', false),
  ('MongoDB',         'greenhouse', 'mongodb',     'https://www.mongodb.com/careers',      'India|Bengaluru|Bangalore|Hyderabad|Pune|Mumbai|Chennai|Gurugram|Gurgaon|Noida|Delhi|Kolkata|Ahmedabad|Kochi|Jaipur', false),
  ('Twilio',          'greenhouse', 'twilio',      'https://www.twilio.com/en-us/company/jobs', 'India|Bengaluru|Bangalore|Hyderabad|Pune|Mumbai|Chennai|Gurugram|Gurgaon|Noida|Delhi|Kolkata|Ahmedabad|Kochi|Jaipur', false),
  ('Elastic',         'greenhouse', 'elastic',     'https://www.elastic.co/careers',       'India|Bengaluru|Bangalore|Hyderabad|Pune|Mumbai|Chennai|Gurugram|Gurgaon|Noida|Delhi|Kolkata|Ahmedabad|Kochi|Jaipur', false),
  ('Coinbase',        'greenhouse', 'coinbase',    'https://www.coinbase.com/careers',     'India|Bengaluru|Bangalore|Hyderabad|Pune|Mumbai|Chennai|Gurugram|Gurgaon|Noida|Delhi|Kolkata|Ahmedabad|Kochi|Jaipur', false),
  ('Airbnb',          'greenhouse', 'airbnb',      'https://careers.airbnb.com',           'India|Bengaluru|Bangalore|Hyderabad|Pune|Mumbai|Chennai|Gurugram|Gurgaon|Noida|Delhi|Kolkata|Ahmedabad|Kochi|Jaipur', false),
  ('InMobi',          'greenhouse', 'inmobi',      'https://www.inmobi.com/company/careers', 'India|Bengaluru|Bangalore|Hyderabad|Pune|Mumbai|Chennai|Gurugram|Gurgaon|Noida|Delhi|Kolkata|Ahmedabad|Kochi|Jaipur', false),
  ('Groww',           'greenhouse', 'groww',       'https://groww.in/careers',             'India|Bengaluru|Bangalore|Hyderabad|Pune|Mumbai|Chennai|Gurugram|Gurgaon|Noida|Delhi|Kolkata|Ahmedabad|Kochi|Jaipur', false),
  ('Razorpay',        'greenhouse', 'razorpaysoftwareprivatelimited', 'https://razorpay.com/jobs/', 'India|Bengaluru|Bangalore|Hyderabad|Pune|Mumbai|Chennai|Gurugram|Gurgaon|Noida|Delhi|Kolkata|Ahmedabad|Kochi|Jaipur', false),
  ('Sigmoid',         'greenhouse', 'sigmoid',     'https://www.sigmoid.com/careers/',     'India|Bengaluru|Bangalore|Hyderabad|Pune|Mumbai|Chennai|Gurugram|Gurgaon|Noida|Delhi|Kolkata|Ahmedabad|Kochi|Jaipur', false),
  ('Druva',           'greenhouse', 'druva',       'https://www.druva.com/about/careers',  'India|Bengaluru|Bangalore|Hyderabad|Pune|Mumbai|Chennai|Gurugram|Gurgaon|Noida|Delhi|Kolkata|Ahmedabad|Kochi|Jaipur', false),
  ('Observe.AI',      'greenhouse', 'observeai',   'https://www.observe.ai/careers',       'India|Bengaluru|Bangalore|Hyderabad|Pune|Mumbai|Chennai|Gurugram|Gurgaon|Noida|Delhi|Kolkata|Ahmedabad|Kochi|Jaipur', false),
  ('Turing',          'greenhouse', 'turing',      'https://www.turing.com/careers',       'India|Bengaluru|Bangalore|Hyderabad|Pune|Mumbai|Chennai|Gurugram|Gurgaon|Noida|Delhi|Kolkata|Ahmedabad|Kochi|Jaipur', false),
  ('Zeta',            'lever',      'zeta',        'https://jobs.lever.co/zeta',           'India|Bengaluru|Bangalore|Hyderabad|Pune|Mumbai|Chennai|Gurugram|Gurgaon|Noida|Delhi|Kolkata|Ahmedabad|Kochi|Jaipur', false),
  ('CRED',            'lever',      'cred',        'https://jobs.lever.co/cred',           'India|Bengaluru|Bangalore|Hyderabad|Pune|Mumbai|Chennai|Gurugram|Gurgaon|Noida|Delhi|Kolkata|Ahmedabad|Kochi|Jaipur', false),
  ('Hevo Data',       'lever',      'hevodata',    'https://jobs.lever.co/hevodata',       'India|Bengaluru|Bangalore|Hyderabad|Pune|Mumbai|Chennai|Gurugram|Gurgaon|Noida|Delhi|Kolkata|Ahmedabad|Kochi|Jaipur', false),
  ('MindTickle',      'lever',      'mindtickle',  'https://jobs.lever.co/mindtickle',     'India|Bengaluru|Bangalore|Hyderabad|Pune|Mumbai|Chennai|Gurugram|Gurgaon|Noida|Delhi|Kolkata|Ahmedabad|Kochi|Jaipur', false),
  ('Meesho',          'lever',      'meesho',      'https://jobs.lever.co/meesho',         'India|Bengaluru|Bangalore|Hyderabad|Pune|Mumbai|Chennai|Gurugram|Gurgaon|Noida|Delhi|Kolkata|Ahmedabad|Kochi|Jaipur', false),
  ('Paytm',           'lever',      'paytm',       'https://jobs.lever.co/paytm',          'India|Bengaluru|Bangalore|Hyderabad|Pune|Mumbai|Chennai|Gurugram|Gurgaon|Noida|Delhi|Kolkata|Ahmedabad|Kochi|Jaipur', false),
  ('Tekion',          'ashby',      'tekion',      'https://jobs.ashbyhq.com/tekion',      'India|Bengaluru|Bangalore|Hyderabad|Pune|Mumbai|Chennai|Gurugram|Gurgaon|Noida|Delhi|Kolkata|Ahmedabad|Kochi|Jaipur', false),
  ('Sarvam AI',       'ashby',      'sarvam',      'https://jobs.ashbyhq.com/sarvam',      'India|Bengaluru|Bangalore|Hyderabad|Pune|Mumbai|Chennai|Gurugram|Gurgaon|Noida|Delhi|Kolkata|Ahmedabad|Kochi|Jaipur', false),
  ('Atlan',           'ashby',      'atlan',       'https://jobs.ashbyhq.com/atlan',       'India|Bengaluru|Bangalore|Hyderabad|Pune|Mumbai|Chennai|Gurugram|Gurgaon|Noida|Delhi|Kolkata|Ahmedabad|Kochi|Jaipur', false),
  ('Swiggy',          'smartrecruiters', 'swiggy',     'https://careers.swiggy.com',       'in', false),
  ('Freshworks',      'smartrecruiters', 'freshworks', 'https://www.freshworks.com/company/careers/', 'in', false),
  ('Bosch',           'smartrecruiters', 'BoschGroup', 'https://www.bosch.in/careers/',    'in', false),
  ('ServiceNow',      'smartrecruiters', 'ServiceNow', 'https://careers.servicenow.com',   'in', false),
  ('Amazon',          'amazon',     'IND',          'https://www.amazon.jobs/en/locations/india', null, false),
  ('Google',          'google',     'India',        'https://www.google.com/about/careers/applications/jobs/results?location=India', null, false),
  ('Wipro',           'successfactors', 'careers.wipro.com',     'https://careers.wipro.com',     'India', false),
  ('HCLTech',         'successfactors', 'careers.hcltech.com',   'https://careers.hcltech.com',   'India', false),
  ('Capgemini',       'successfactors', 'careers.capgemini.com', 'https://careers.capgemini.com', 'India', false),
  ('PayPal',          'eightfold',  'paypal.eightfold.ai/paypal.com', 'https://paypal.eightfold.ai/careers', 'India', false),
  ('Cognizant GenC',  'webpage',    'https://careers.cognizant.com/india-en/pathways-to-cognizant/genc-program/',
                                    'https://careers.cognizant.com/india-en/pathways-to-cognizant/genc-program/', 'apply|register|drive|batch', false)
on conflict (ats_type, ats_slug) do nothing;

-- 3. Workday companies: checked from the PC (run_workday.bat), which already has the new code. Active now.
insert into companies (name, ats_type, ats_slug, careers_url, fetch_filter) values
  ('Salesforce',       'workday', 'salesforce/wd12/External_Career_Site',       'https://careers.salesforce.com', 'India'),
  ('Adobe',            'workday', 'adobe/wd5/external_experienced',             'https://careers.adobe.com', 'India'),
  ('Cisco',            'workday', 'cisco/wd5/Cisco_Careers',                    'https://jobs.cisco.com', 'India'),
  ('HP',               'workday', 'hp/wd5/ExternalCareerSite',                  'https://jobs.hp.com', 'India'),
  ('HPE',              'workday', 'hpe/wd5/Jobsathpe',                          'https://careers.hpe.com', 'India'),
  ('Target',           'workday', 'target/wd5/targetcareers',                   'https://corporate.target.com/careers', 'India'),
  ('Mastercard',       'workday', 'mastercard/wd1/CorporateCareers',            'https://careers.mastercard.com', 'India'),
  ('Analog Devices',   'workday', 'analogdevices/wd1/External',                 'https://www.analog.com/en/about-adi/careers.html', 'India'),
  ('Cadence',          'workday', 'cadence/wd1/External_Careers',               'https://www.cadence.com/en_US/home/company/careers.html', 'India'),
  ('Applied Materials','workday', 'amat/wd1/External',                          'https://www.appliedmaterials.com/us/en/careers.html', 'India'),
  ('PwC',              'workday', 'pwc/wd3/Global_Experienced_Careers',         'https://www.pwc.in/careers.html', 'India'),
  ('Morgan Stanley',   'workday', 'ms/wd5/External',                            'https://www.morganstanley.com/careers', 'India'),
  ('Deutsche Bank',    'workday', 'db/wd3/DBWebSite',                           'https://careers.db.com', 'India'),
  ('Lowe''s India',    'workday', 'lowes/wd5/LWS_External_CS',                  'https://talent.lowes.com', 'India'),
  ('Samsung',          'workday', 'sec/wd3/Samsung_Careers',                    'https://www.samsung.com/in/aboutsamsung/careers/', 'India'),
  ('GE Vernova',       'workday', 'gevernova/wd5/Vernova_ExternalSite',         'https://careers.gevernova.com', 'India'),
  ('Aptiv',            'workday', 'aptiv/wd5/APTIV_CAREERS',                    'https://www.aptiv.com/en/careers', 'India'),
  ('DXC Technology',   'workday', 'dxctechnology/wd1/DXCJobs',                  'https://careers.dxc.com', 'India'),
  ('Citi',             'workday', 'citi/wd5/2',                                 'https://jobs.citi.com', 'India'),
  ('Thermo Fisher',    'workday', 'thermofisher/wd5/ThermoFisherCareers',       'https://jobs.thermofisher.com', 'India'),
  ('Philips',          'workday', 'philips/wd3/jobs-and-careers',               'https://www.careers.philips.com', 'India'),
  ('Synchrony',        'workday', 'synchronyfinancial/wd5/careers',             'https://www.synchronycareers.com', 'India'),
  ('Barclays',         'workday', 'barclays/wd3/External_Career_Site_Barclays', 'https://search.jobs.barclays', 'India'),
  ('Ciena',            'workday', 'ciena/wd5/Careers',                          'https://www.ciena.com/careers', 'India'),
  ('GE Aerospace',     'workday', 'geaerospace/wd5/GE_ExternalSite',            'https://careers.geaerospace.com', 'India'),
  ('Logitech',         'workday', 'logitech/wd5/Logitech',                      'https://jobs.jobvite.com/logitech', 'India')
on conflict (ats_type, ats_slug) do nothing;

-- 4. RUN THIS ONLY AFTER the new watcher/fetchers.py is uploaded to GitHub:
-- update companies set active = true where active = false;

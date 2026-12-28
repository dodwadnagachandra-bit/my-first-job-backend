-- My First Job: step 25 - 125 more government sources (banks, armed forces, UPSC, SSC, railways, public companies, space,
-- research), all with the reader 'psu'. They arrive SWITCHED OFF, in three groups that are switched on one at a time.
-- Every source was read live on 28 Dec 2026 and its list looked at by eye; data/step25_candidates.csv lists every source
-- tried (added, waits, blocked, not reachable, ...), with the reason and what was found.
--
-- NEVER SWITCH A GROUP ON BEFORE THE NEW psu-checker IS DEPLOYED (step 2): the old one does not understand the hints. It
-- would read some lists wrongly and store results, old notices or nothing.
--
-- ORDER (each step only when the one before is done):
--   1. Upload the changed files in code/ and supabase/ to GitHub.
--   2. Deploy the Edge Function psu-checker again with the new commit id (it understands the hints in fetch_filter).
--      Not long after the PC has the new code: the old function and the new reader do not agree about a few old notices.
--   3. Run this file in the Supabase SQL editor (AFTER migrations 17 and 20). Safe to run twice: rows that exist keep all
--      their settings, also active.
--   4. Switch on group 1, look for a day at the calls (the queries in the head of migration_step17_psu_edge.sql), then
--      group 2, then group 3. A first check stores what is there now WITHOUT alerts (last_checked_at is NULL).
--        update public.companies set active = true where psu_group = 1;   -- 51 sources
--        update public.companies set active = true where psu_group = 2;   -- 43 sources
--        update public.companies set active = true where psu_group = 3;   -- 31 sources
--      After each group, from the code folder: python fetch_logos.py
--
-- ROLLBACK:
--   one group off again:      update public.companies set active = false where psu_group = 1;
--   one source off:           update public.companies set active = false where ats_type = 'psu' and name = 'UPSC';
--   the old timer and picker: switch all three groups off, then run migration_step17_psu_edge.sql again (every 5 min).
--   remove everything (also the notices found meanwhile and users' choices of these companies):
--                             delete from public.companies where psu_group is not null;
--
-- What changes for the 15 government companies of step 7: each is checked about once an hour instead of every 25-30 min.
-- fetch_filter is a hint here (parts between ' ;; '): the options are explained in code/watcher/psu_lists.py.

-- 1. Two columns ------------------------------------------------------------------------------------------------
alter table public.companies add column if not exists psu_group smallint;
alter table public.companies add column if not exists psu_runner text;
alter table public.companies drop constraint if exists companies_psu_runner_check;
alter table public.companies add constraint companies_psu_runner_check check (psu_runner in ('pc', 'edge'));
comment on column public.companies.psu_group is
  'Government sources of migration step 25: the group (1-3) they are switched on with. NULL = every other company.';
comment on column public.companies.psu_runner is
  'Government companies: pc = only King''s PC can open the site (Supabase refuses its certificate or connection), '
  'edge = only Supabase can (the PC refuses its old encryption), NULL = both.';

-- BEL has always been left to the PC (its certificate chain is incomplete).
update public.companies set psu_runner = 'pc'
 where ats_type = 'psu' and ats_slug ilike '%bel-india.in%' and psu_runner is null;

-- 2. The picker: like step 17, with psu_runner, 55 minutes, and new companies that do not push the others back ----------
--    A company that was never checked counts as last checked 90 minutes ago: a group that was just switched on goes
--    before companies that are merely due, but not before one that has waited longer than that.
create or replace function public.psu_edge_next_company(p_min_age_minutes integer default 55)
returns setof public.companies
language sql
security invoker
set search_path = ''
as $$
  update public.companies c
  set edge_tried_at = now()
  where c.id = (
    select d.id
    from public.companies d
    where d.ats_type = 'psu'
      and d.active
      and d.psu_runner is distinct from 'pc'
      and (d.last_checked_at is null
           or d.last_checked_at < now() - make_interval(mins => greatest(coalesce(p_min_age_minutes, 55), 1)))
      and (d.edge_tried_at is null
           or d.edge_tried_at < now() - make_interval(mins => greatest(coalesce(p_min_age_minutes, 55), 1)))
    order by coalesce(d.last_checked_at, now() - interval '90 minutes'), d.name
    limit 1
    for update skip locked
  )
  returning c.*;
$$;
comment on function public.psu_edge_next_company(integer) is
  'Edge checker psu-checker: takes the most overdue PSU company Supabase can read and marks it started. Secret key only.';
revoke execute on function public.psu_edge_next_company(integer) from public, anon, authenticated;
grant execute on function public.psu_edge_next_company(integer) to service_role;

-- 3. The timer: every 2 minutes instead of 5 (the same call and secret as in step 17) ------------------------------------
--    One call reads 5 to 10 sources (its computing time is the limit), so all of them take roughly 25 calls = 50 minutes.
select cron.unschedule(jobid) from cron.job where jobname = 'psu-checker';
select cron.schedule(
  'psu-checker',
  '*/2 * * * *',
  $job$
  select net.http_post(
    url := 'https://jycbjzjclojsciozgitd.supabase.co/functions/v1/psu-checker?forceFunctionRegion=ap-south-1',
    headers := jsonb_build_object(
      'Content-Type', 'application/json',
      'x-region', 'ap-south-1',
      'x-checker-secret', (select decrypted_secret from vault.decrypted_secrets
                           where name = 'psu_checker_secret')),
    body := '{}'::jsonb,
    timeout_milliseconds := 150000
  );
  $job$
);

-- 4. The sources, all switched off (active = false) -----------------------------------------------------------------------
insert into public.companies (name, ats_type, ats_slug, careers_url, fetch_filter, website, active, psu_group, psu_runner) values
  -- Group 1: banks and finance, armed forces and police, UPSC, SSC, railway boards, big companies (51)
  ('State Bank of India (SBI)', 'psu', 'https://sbi.co.in/web/careers/current-openings', 'https://sbi.co.in/web/careers/current-openings',
   'not:^download', 'sbi.co.in', false, 1, null),
  ('IBPS (common bank exams)', 'psu', 'https://www.ibps.in/index.php/recruitment', 'https://www.ibps.in/index.php/recruitment',
   'box:.detail-section ;; title:.detail-first-heading+.detail-second-heading ;; last:.detail-heading', 'ibps.in', false, 1, null),
  ('Punjab National Bank (PNB)', 'psu', 'https://pnb.bank.in/Recruitments.aspx', 'https://pnb.bank.in/Recruitments.aspx',
   'box:span#ContentPlaceHolder1_rptGrid_lblName_ ;; link:no ;; not:allotted', 'pnb.bank.in', false, 1, null),
  ('Canara Bank', 'psu', 'https://www.canarabank.bank.in/pages/recruitment', 'https://www.canarabank.bank.in/pages/recruitment',
   null, 'canarabank.bank.in', false, 1, null),
  ('Union Bank of India', 'psu', 'https://www.unionbankofindia.bank.in/en/common/recruitment', 'https://www.unionbankofindia.bank.in/en/common/recruitment',
   'not:^click here|^extension of last date ;; first:8 ;; keep:yes', 'unionbankofindia.bank.in', false, 1, null),
  ('Indian Bank', 'psu', 'https://indianbank.bank.in/en/career', 'https://indianbank.bank.in/en/career',
   'not:doctor|^detail advertisement$|reserve list|corrected ;; first:8 ;; keep:yes', 'indianbank.bank.in', false, 1, 'pc'),
  ('Indian Overseas Bank', 'psu', 'https://www.iob.bank.in/Careers', 'https://www.iob.bank.in/Careers',
   'not:notification on remote ;; first:6 ;; keep:yes', 'iob.bank.in', false, 1, null),
  ('UCO Bank', 'psu', 'https://www.uco.bank.in/en/job-opportunities', 'https://www.uco.bank.in/en/job-opportunities',
   'not:^click here|^notice exam ;; first:8 ;; keep:yes', 'uco.bank.in', false, 1, null),
  ('Punjab and Sind Bank', 'psu', 'https://punjabandsind.bank.in/content/recruitment', 'https://punjabandsind.bank.in/content/recruitment',
   'not:extension ;; first:8 ;; keep:yes', 'punjabandsind.bank.in', false, 1, null),
  ('India Post Payments Bank', 'psu', 'https://ippbonline.bank.in/web/ippb/current-openings', 'https://ippbonline.bank.in/web/ippb/current-openings',
   'box:.data ;; title:.career-head-title', 'ippbonline.bank.in', false, 1, null),
  ('EXIM Bank', 'psu', 'https://www.eximbankindia.in/careers', 'https://www.eximbankindia.in/careers',
   'first:6 ;; keep:yes', 'eximbankindia.in', false, 1, null),
  ('National Housing Bank', 'psu', 'https://www.nhb.org.in/oppurtunitiesnhb/', 'https://www.nhb.org.in/oppurtunitiesnhb/',
   null, 'nhb.org.in', false, 1, null),
  ('NaBFID', 'psu', 'https://nabfid.org/careers', 'https://nabfid.org/careers',
   null, 'nabfid.org', false, 1, null),
  ('SEBI', 'psu', 'https://www.sebi.gov.in/sebiweb/about/AboutAction.do?doVacancies=yes', 'https://www.sebi.gov.in/sebiweb/about/AboutAction.do?doVacancies=yes',
   null, 'sebi.gov.in', false, 1, null),
  ('PFRDA', 'psu', 'https://www.pfrda.org.in/get-to-know/careers/vacancies', 'https://www.pfrda.org.in/get-to-know/careers/vacancies',
   'box:.basic-card ;; title:h2', 'pfrda.org.in', false, 1, null),
  ('IFSCA', 'psu', 'https://ifsca.gov.in/Career/Index?MId=2-DsiKaFzcA=', 'https://ifsca.gov.in/Career/Index?MId=2-DsiKaFzcA=',
   null, 'ifsca.gov.in', false, 1, null),
  ('LIC', 'psu', 'https://licindia.in/careers', 'https://licindia.in/careers',
   null, 'licindia.in', false, 1, null),
  ('GIC Re', 'psu', 'https://www.gicre.in/en/people-resources/career-en', 'https://www.gicre.in/en/people-resources/career-en',
   'not:registration link|link to training|hindi notification|\b2025$', 'gicre.in', false, 1, null),
  ('New India Assurance', 'psu', 'https://www.newindia.co.in/recruitment/list', 'https://www.newindia.co.in/recruitment/list',
   null, 'newindia.co.in', false, 1, null),
  ('United India Insurance', 'psu', 'https://uiic.co.in/web/careers/recruitment', 'https://uiic.co.in/web/careers/recruitment',
   'not:^recruitment training', 'uiic.co.in', false, 1, null),
  ('National Insurance', 'psu', 'https://nationalinsurance.nic.co.in/recruitment', 'https://nationalinsurance.nic.co.in/recruitment',
   'first:8 ;; keep:yes', 'nationalinsurance.nic.co.in', false, 1, null),
  ('Indian Navy', 'psu', 'https://www.joinindiannavy.gov.in/en/page/current-events', 'https://www.joinindiannavy.gov.in/en/page/current-events',
   'online application|entry|recruitment ;; not:- closed|^(?:avr|ssr) \(apprentice', 'joinindiannavy.gov.in', false, 1, null),
  ('Indian Army (officer entries)', 'psu', 'https://www.joinindianarmy.nic.in/n/officers-notifications.htm', 'https://www.joinindianarmy.nic.in/n/officers-notifications.htm',
   'not:^(?:flash|officers selection|rally notifications|recruitment in indian army|officers entry)', 'joinindianarmy.nic.in', false, 1, null),
  ('Indian Air Force (AFCAT)', 'psu', 'https://afcat.edcil.co.in/', 'https://afcat.edcil.co.in/',
   '^notification', 'afcat.edcil.co.in', false, 1, null),
  ('Indian Air Force (Agniveervayu)', 'psu', 'https://iafrecruitment.edcil.co.in/agniveervayu', 'https://iafrecruitment.edcil.co.in/agniveervayu',
   null, 'iafrecruitment.edcil.co.in', false, 1, null),
  ('Indian Coast Guard', 'psu', 'https://indiancoastguard.gov.in/recruitment', 'https://indiancoastguard.gov.in/recruitment',
   null, 'indiancoastguard.gov.in', false, 1, 'pc'),
  ('BSF', 'psu', 'https://rectt.bsf.gov.in/recruitment', 'https://rectt.bsf.gov.in/recruitment',
   null, 'rectt.bsf.gov.in', false, 1, null),
  ('CRPF', 'psu', 'https://rect.crpf.gov.in/', 'https://rect.crpf.gov.in/',
   null, 'crpf.gov.in', false, 1, null),
  ('CISF', 'psu', 'https://cisfrectt.cisf.gov.in/', 'https://cisfrectt.cisf.gov.in/',
   'box:.lp-alert-item ;; title:.lp-alert__title ;; id:title ;; not:revision of vacanc', 'cisf.gov.in', false, 1, null),
  ('ITBP', 'psu', 'https://recruitment.itbpolice.nic.in/', 'https://recruitment.itbpolice.nic.in/',
   null, 'recruitment.itbpolice.nic.in', false, 1, null),
  ('SSB (Sashastra Seema Bal)', 'psu', 'https://recruitment.ssb.gov.in/advertisementsUrl', 'https://recruitment.ssb.gov.in/advertisementsUrl',
   'box:tr ;; title:3 ;; link:no', 'ssb.gov.in', false, 1, null),
  ('Home Ministry (MHA, Intelligence Bureau)', 'psu', 'https://www.mha.gov.in/vacancies', 'https://www.mha.gov.in/vacancies',
   'box:.vacanciesBox ;; title:.vacanciesTitle', 'mha.gov.in', false, 1, null),
  ('UPSC', 'psu', 'https://www.upsc.gov.in/active-examinations/', 'https://www.upsc.gov.in/active-examinations/',
   'box:.exam-card-link ;; title:h3 ;; not:\(main\)', 'upsc.gov.in', false, 1, null),
  ('SSC (Staff Selection Commission)', 'psu', 'https://ssc.gov.in/api/general-website/portal/records?page=1&limit=20&contentType=notice-boards&key=createdAt&order=DESC&isAttachment=true&language=english&attributes=id,headline,examId,contentType,startDate,endDate,language,createdAt', 'https://ssc.gov.in/',
   'json:title=headline, last=endDate, date=createdAt, file=attachments.path, base=https://ssc.gov.in/api/attachment/ ;; ^\W*(?:notice of|notification for recruitment|advertisement|filling up|recruitment of)\b ;; keep:yes', 'ssc.gov.in', false, 1, null),
  ('Railway Recruitment Boards (RRB)', 'psu', 'https://rrb.indianrailways.gov.in/bengaluru', 'https://rrb.indianrailways.gov.in/bengaluru',
   'box:li ;; take:\((\d\d/20\d\d)\)\s+(?:Indicative Notice|Notification) ;; say:Railway Recruitment Boards (RRB): recruitment notice CEN {} ;; days:45 ;; link:no', 'rrb.indianrailways.gov.in', false, 1, null),
  ('India Post', 'psu', 'https://www.indiapost.gov.in/vacancies/recruitments', 'https://www.indiapost.gov.in/vacancies/recruitments',
   'box:div.gap-y-2 ;; title:p ;; days:60 ;; link:no', 'indiapost.gov.in', false, 1, null),
  ('ONGC', 'psu', 'https://ongcindia.com/web/eng/career/recruitment-notice', 'https://ongcindia.com/web/eng/career/recruitment-notice',
   'not:mentors', 'ongcindia.com', false, 1, null),
  ('BPCL', 'psu', 'https://www.bharatpetroleum.in/careers/current-openings', 'https://www.bharatpetroleum.in/careers/current-openings',
   null, 'bharatpetroleum.in', false, 1, null),
  ('Oil India', 'psu', 'https://www.oil-india.com/advertisement-list', 'https://www.oil-india.com/advertisement-list',
   'box:tr ;; title:2', 'oil-india.com', false, 1, null),
  ('Engineers India (EIL)', 'psu', 'https://recruitment.eil.co.in/', 'https://recruitment.eil.co.in/',
   'not:^associate', 'engineersindia.com', false, 1, null),
  ('Coal India', 'psu', 'https://www.coalindia.in/career-cil/jobs-coal-india/', 'https://www.coalindia.in/career-cil/jobs-coal-india/',
   'not:regular executive cadre ;; first:6 ;; keep:yes', 'coalindia.in', false, 1, null),
  ('NHPC', 'psu', 'https://www.nhpcindia.com/welcome/language/en/job', 'https://www.nhpcindia.com/welcome/language/en/job',
   null, 'nhpcindia.com', false, 1, null),
  ('NPCIL', 'psu', 'https://www.npcil.nic.in/Content/289_1_Opportunities.aspx', 'https://www.npcil.nic.in/Content/289_1_Opportunities.aspx',
   'box:tr ;; title:3 ;; last:4 ;; days:90 ;; recruit|appoint|engage|interview|trainee|apprentic', 'npcil.nic.in', false, 1, null),
  ('NALCO', 'psu', 'https://nalcoindia.com/careers/', 'https://nalcoindia.com/careers/',
   'box:.left-section ;; title:p ;; not:^notice ;; first:8', 'nalcoindia.com', false, 1, 'pc'),
  ('Bharat Dynamics (BDL)', 'psu', 'https://bdl-india.in/recruitments', 'https://bdl-india.in/recruitments',
   null, 'bdl-india.in', false, 1, null),
  ('Mazagon Dock (executives)', 'psu', 'https://mazagondock.in/English/career/Career-Executives', 'https://mazagondock.in/English/career/Career-Executives',
   'not:^important info', 'mazagondock.in', false, 1, null),
  ('Mazagon Dock (non-executives)', 'psu', 'https://mazagondock.in/English/career/Career-Non-Executives', 'https://mazagondock.in/English/career/Career-Non-Executives',
   'not:^important info', 'mazagondock.in', false, 1, null),
  ('Mazagon Dock (apprentices)', 'psu', 'https://mazagondock.in/English/career/Career-Apprentice', 'https://mazagondock.in/English/career/Career-Apprentice',
   'not:^important info|^career', 'mazagondock.in', false, 1, null),
  ('GRSE', 'psu', 'https://grse.in/career/', 'https://grse.in/career/',
   'box:.job ;; title:.auto-style-3 ;; not:^detailed_', 'grse.in', false, 1, null),
  ('Cochin Shipyard', 'psu', 'https://cochinshipyard.in/careersummary/career_locations/1', 'https://cochinshipyard.in/careersummary/career_locations/1',
   'not:^SAP', 'cochinshipyard.in', false, 1, null),
  ('RailTel', 'psu', 'https://www.railtel.in/careers.html', 'https://www.railtel.in/careers.html',
   'first:8 ;; keep:yes', 'railtel.in', false, 1, 'edge'),
  -- Group 2: defence production, energy, metals, railways and metros, airports, ports (43)
  ('DRDO RAC (scientists)', 'psu', 'https://rac.gov.in/', 'https://rac.gov.in/',
   'not:^ongoing|^requirement of valid', 'rac.gov.in', false, 2, null),
  ('Munitions India', 'psu', 'https://munitionsindia.in/career/', 'https://munitionsindia.in/career/',
   null, 'munitionsindia.in', false, 2, null),
  ('Armoured Vehicles Nigam (ordnance factories)', 'psu', 'https://ddpdoo.gov.in/en/main/vacancies', 'https://ddpdoo.gov.in/en/main/vacancies',
   null, 'avnl.co.in', false, 2, null),
  ('AWEIL (ordnance factories)', 'psu', 'https://www.aweil.in/career?lang=en', 'https://www.aweil.in/career?lang=en',
   null, 'aweil.in', false, 2, null),
  ('Yantra India', 'psu', 'https://yantraindia.co.in/en/career', 'https://yantraindia.co.in/en/career',
   null, 'yantraindia.co.in', false, 2, null),
  ('India Optel', 'psu', 'https://indiaoptel.in/current-advertisements', 'https://indiaoptel.in/current-advertisements',
   null, 'indiaoptel.in', false, 2, null),
  ('Goa Shipyard', 'psu', 'https://goashipyard.in/notice-board/career/advertisement', 'https://goashipyard.in/notice-board/career/advertisement',
   'not:^selection for the post|hindi version ;; first:8 ;; keep:yes', 'goashipyard.in', false, 2, 'pc'),
  ('CPCL', 'psu', 'https://www.cpcl.co.in/company/people/careers/', 'https://www.cpcl.co.in/company/people/careers/',
   null, 'cpcl.co.in', false, 2, null),
  ('SECL', 'psu', 'https://secl-cil.in/jobs_secl', 'https://secl-cil.in/jobs_secl',
   'not:PESB', 'secl-cil.in', false, 2, null),
  ('MCL', 'psu', 'https://www.mahanadicoal.in/Careers', 'https://www.mahanadicoal.in/Careers',
   null, 'mahanadicoal.in', false, 2, null),
  ('Damodar Valley Corporation (DVC)', 'psu', 'https://www.dvc.gov.in/cms-web/recruitment-notices', 'https://www.dvc.gov.in/cms-web/recruitment-notices',
   'not:^new recruitment notice|extension of date|^notice for interview|^upcoming', 'dvc.gov.in', false, 2, null),
  ('SJVN', 'psu', 'https://sjvn.nic.in/en/current-job', 'https://sjvn.nic.in/en/current-job',
   'box:.views-row ;; title:th', 'sjvn.nic.in', false, 2, null),
  ('SECI', 'psu', 'https://www.seci.co.in/jobs', 'https://www.seci.co.in/jobs',
   'box:tr ;; title:1 ;; link:no', 'seci.co.in', false, 2, null),
  ('Hindustan Copper', 'psu', 'https://www.hindustancopper.com/Page/Career_new', 'https://www.hindustancopper.com/Page/Career_new',
   null, 'hindustancopper.com', false, 2, 'pc'),
  ('HMT', 'psu', 'https://www.hmtindia.com/careers/', 'https://www.hmtindia.com/careers/',
   null, 'hmtindia.com', false, 2, null),
  ('HEC', 'psu', 'https://hecltd.com/jobs-at-hec.php', 'https://hecltd.com/jobs-at-hec.php',
   null, 'hecltd.com', false, 2, null),
  ('IREL', 'psu', 'https://www.irel.co.in/careers', 'https://www.irel.co.in/careers',
   'box:.panel-default ;; title:.panel-title ;; not:^disclaimer|^notice for', 'irel.co.in', false, 2, null),
  ('Nuclear Fuel Complex', 'psu', 'https://www.nfc.gov.in/recruitment.html', 'https://www.nfc.gov.in/recruitment.html',
   'not:^post code|^teaching staff|^non-teaching', 'nfc.gov.in', false, 2, 'pc'),
  ('Heavy Water Board', 'psu', 'https://www.hwb.gov.in/recruitment-advertisement', 'https://www.hwb.gov.in/recruitment-advertisement',
   'not:^HWBF|^RE-|re-engagement', 'hwb.gov.in', false, 2, null),
  ('Bridge and Roof', 'psu', 'https://www.bridgeroof.co.in/CAREER_NEW_2026', 'https://www.bridgeroof.co.in/CAREER_NEW_2026',
   'box:tr ;; title:2', 'bridgeroof.co.in', false, 2, null),
  ('SPMCIL', 'psu', 'https://www.spmcil.com/discover-spmcil/', 'https://www.spmcil.com/discover-spmcil/',
   null, 'spmcil.com', false, 2, null),
  ('BRBNMPL', 'psu', 'https://www.brbnmpl.co.in/careers/', 'https://www.brbnmpl.co.in/careers/',
   null, 'brbnmpl.co.in', false, 2, null),
  ('RVNL', 'psu', 'https://rvnl.org/RVNL_cms/frontend/getJobData/en', 'https://rvnl.org/',
   'json:title=subject, last=closing_date, date=issue_date, file=career_file, base=https://rvnl.org/RVNL_cms/uploads/careers/', 'rvnl.org', false, 2, null),
  ('IRCON (contract posts)', 'psu', 'https://www.ircon.org/career-ircon/contract-employment', 'https://www.ircon.org/career-ircon/contract-employment',
   'first:5 ;; keep:yes', 'ircon.org', false, 2, null),
  ('IRCON (regular posts)', 'psu', 'https://www.ircon.org/career-ircon/regular-employment', 'https://www.ircon.org/career-ircon/regular-employment',
   null, 'ircon.org', false, 2, null),
  ('DFCCIL', 'psu', 'https://dfccil.com/Carrer/index?Id=1', 'https://dfccil.com/Carrer/index?Id=1',
   null, 'dfccil.com', false, 2, null),
  ('IRCTC', 'psu', 'https://www.irctc.com/new-openings.php', 'https://www.irctc.com/new-openings.php',
   'first:6 ;; keep:yes', 'irctc.com', false, 2, null),
  ('NHSRCL (bullet train)', 'psu', 'https://www.nhsrcl.in/vacancy-notice.aspx', 'https://www.nhsrcl.in/vacancy-notice.aspx',
   'box:.vacancy-card ;; title:.vacancy-title', 'nhsrcl.in', false, 2, null),
  ('Chennai Metro (CMRL)', 'psu', 'https://chennaimetrorail.org/job-notifications/', 'https://chennaimetrorail.org/job-notifications/',
   null, 'chennaimetrorail.org', false, 2, null),
  ('Gujarat Metro', 'psu', 'https://www.gujaratmetrorail.com/careers/', 'https://www.gujaratmetrorail.com/careers/',
   'first:15 ;; keep:yes', 'gujaratmetrorail.com', false, 2, null),
  ('Kochi Metro', 'psu', 'https://kochimetro.org/careers/kmrl_vacancy.php?vac_type=jobs&company=KMRL', 'https://kochimetro.org/careers/kmrl_vacancy.php?vac_type=jobs&company=KMRL',
   'not:^internship @', 'kochimetro.org', false, 2, null),
  ('Integral Coach Factory', 'psu', 'https://pb.icf.gov.in/', 'https://pb.icf.gov.in/',
   'not:mandapam', 'icf.indianrailways.gov.in', false, 2, null),
  ('Railway Recruitment Cell, Western Railway', 'psu', 'https://www.rrc-wr.com/', 'https://www.rrc-wr.com/',
   '^notification for', 'rrc-wr.com', false, 2, null),
  ('AAICLAS', 'psu', 'https://aaiclas.aero/career', 'https://aaiclas.aero/career',
   null, 'aaiclas.aero', false, 2, null),
  ('AI Airport Services (AIASL)', 'psu', 'https://www.aiasl.in/backend/api/recruitment', 'https://www.aiasl.in/',
   'json:title=name, last=last_date, date=published_date, file=file, base=https://www.aiasl.in/backend/, only=is_archived:false', 'aiasl.in', false, 2, 'pc'),
  ('Pawan Hans', 'psu', 'https://www.pawanhans.co.in/english/career.aspx', 'https://www.pawanhans.co.in/english/career.aspx',
   'box:tr ;; title:2', 'pawanhans.co.in', false, 2, null),
  ('NBCC', 'psu', 'https://www.nbccindia.in/webEnglish/jobs', 'https://www.nbccindia.in/webEnglish/jobs',
   null, 'nbccindia.in', false, 2, null),
  ('WAPCOS', 'psu', 'https://rep.wapcos.co.in/careers/', 'https://rep.wapcos.co.in/careers/',
   null, 'wapcos.co.in', false, 2, null),
  ('EPIL', 'psu', 'https://epi.gov.in/career', 'https://epi.gov.in/career',
   null, 'epi.gov.in', false, 2, 'pc'),
  ('Jawaharlal Nehru Port (JNPA)', 'psu', 'https://www.jnport.gov.in/page/careers/blFJVkdZUThLQzc4ZWdXWk4xMkZ0UT09', 'https://www.jnport.gov.in/page/careers/blFJVkdZUThLQzc4ZWdXWk4xMkZ0UT09',
   null, 'jnport.gov.in', false, 2, 'pc'),
  ('Visakhapatnam Port', 'psu', 'https://vpt.shipping.gov.in/Template/navigateTemplate/gnt/Q2FyZWVycw==', 'https://vpt.shipping.gov.in/Template/navigateTemplate/gnt/Q2FyZWVycw==',
   'not:^no\. ;; first:6 ;; keep:yes', 'vpt.shipping.gov.in', false, 2, null),
  ('New Mangalore Port', 'psu', 'https://newmangaloreport.gov.in/vacancy', 'https://newmangaloreport.gov.in/vacancy',
   null, 'newmangaloreport.gov.in', false, 2, null),
  ('Mumbai Port', 'psu', 'https://mumbaiport.gov.in/cmsapi/api/people-career-jobs-advertisements', 'https://mumbaiport.gov.in/',
   'json:title=advertisement_content, date=advertisement_date, page=https://mumbaiport.gov.in/, only=OpenOrClose:Open ;; days:90', 'mumbaiport.gov.in', false, 2, null),
  -- Group 3: electronics, space, research, others (31)
  ('BSNL', 'psu', 'https://externalexam.bsnl.co.in/', 'https://externalexam.bsnl.co.in/',
   'not:^examination', 'bsnl.co.in', false, 3, null),
  ('TCIL', 'psu', 'https://www.tcil.net.in/current_opening.php', 'https://www.tcil.net.in/current_opening.php',
   null, 'tcil.net.in', false, 3, null),
  ('Central Electronics (CEL)', 'psu', 'https://celindia.co.in/career-opportunity', 'https://celindia.co.in/career-opportunity',
   null, 'celindia.co.in', false, 3, 'pc'),
  ('NIC', 'psu', 'https://recruitment.nic.in/index_new.php', 'https://recruitment.nic.in/index_new.php',
   '^detailed adv', 'nic.in', false, 3, null),
  ('NICSI', 'psu', 'https://nicsi.nic.in/nicsi/vacancies/', 'https://nicsi.nic.in/nicsi/vacancies/',
   null, 'nicsi.nic.in', false, 3, null),
  ('Digital India Corporation', 'psu', 'https://dic.gov.in/careers/', 'https://dic.gov.in/careers/',
   'box:.jobgrid ;; title:.job-title', 'dic.gov.in', false, 3, null),
  ('ISRO VSSC', 'psu', 'https://www.vssc.gov.in/careers.html', 'https://www.vssc.gov.in/careers.html',
   'not:employment exchange ;; first:6 ;; keep:yes', 'vssc.gov.in', false, 3, null),
  ('ISRO URSC', 'psu', 'https://www.ursc.gov.in/jobs/jobs.jsp', 'https://www.ursc.gov.in/jobs/jobs.jsp',
   null, 'ursc.gov.in', false, 3, null),
  ('ISRO SAC', 'psu', 'https://www.sac.gov.in/careers/', 'https://www.sac.gov.in/careers/',
   'not:^post code wise', 'sac.gov.in', false, 3, null),
  ('ISRO SDSC SHAR', 'psu', 'https://apps.shar.gov.in/sdscshar/result1.jsp', 'https://apps.shar.gov.in/sdscshar/result1.jsp',
   'not:^official adv', 'shar.gov.in', false, 3, null),
  ('ISRO NRSC', 'psu', 'https://www.nrsc.gov.in/nrscnew/Advt_Active.php', 'https://www.nrsc.gov.in/nrscnew/Advt_Active.php',
   null, 'nrsc.gov.in', false, 3, null),
  ('Physical Research Laboratory (PRL)', 'psu', 'https://www.prl.res.in/prl-eng/advertisement', 'https://www.prl.res.in/prl-eng/advertisement',
   'first:8 ;; keep:yes', 'prl.res.in', false, 3, null),
  ('IGCAR', 'psu', 'https://www.igcar.gov.in/recruitment.html', 'https://www.igcar.gov.in/recruitment.html',
   null, 'igcar.gov.in', false, 3, null),
  ('VECC', 'psu', 'https://www.vecc.gov.in/recruitment', 'https://www.vecc.gov.in/recruitment',
   'not:^last date', 'vecc.gov.in', false, 3, null),
  ('Institute for Plasma Research', 'psu', 'https://www.ipr.res.in/careers', 'https://www.ipr.res.in/careers',
   'advt no|post of|apprentice', 'ipr.res.in', false, 3, 'pc'),
  ('CSIR (headquarters)', 'psu', 'https://www.csir.res.in/en/career-opportunities/recruitment', 'https://www.csir.res.in/en/career-opportunities/recruitment',
   null, 'csir.res.in', false, 3, null),
  ('NIOT', 'psu', 'https://www.niot.res.in/careers', 'https://www.niot.res.in/careers',
   'not:^last date', 'niot.res.in', false, 3, null),
  ('ICMR', 'psu', 'https://www.icmr.gov.in/employment-opportunities', 'https://www.icmr.gov.in/employment-opportunities',
   null, 'icmr.gov.in', false, 3, null),
  ('ESIC', 'psu', 'https://www.esic.gov.in/recruitments', 'https://www.esic.gov.in/recruitments',
   null, 'esic.gov.in', false, 3, null),
  ('Bureau of Indian Standards (BIS)', 'psu', 'https://www.bis.gov.in/career-opportunities/1961-2/?lang=en', 'https://www.bis.gov.in/career-opportunities/1961-2/?lang=en',
   null, 'bis.gov.in', false, 3, null),
  ('TRAI', 'psu', 'https://trai.gov.in/vacancies', 'https://trai.gov.in/vacancies',
   'not:^date of release', 'trai.gov.in', false, 3, null),
  ('IREDA', 'psu', 'https://www.ireda.in/IredaWebPortal/careers', 'https://www.ireda.in/IredaWebPortal/careers',
   null, 'ireda.in', false, 3, null),
  ('IRFC', 'psu', 'https://irfc.co.in/page/active-jobs', 'https://irfc.co.in/page/active-jobs',
   null, 'irfc.co.in', false, 3, null),
  ('National Fertilizers (NFL)', 'psu', 'https://careers.nfl.co.in/', 'https://careers.nfl.co.in/',
   'box:tr ;; title:3', 'nationalfertilizers.com', false, 3, 'pc'),
  ('RCF', 'psu', 'https://www.rcfltd.com/hrrecruitment/recruitment-1', 'https://www.rcfltd.com/hrrecruitment/recruitment-1',
   'box:.card-rti ;; title:.card-title ;; not:awareness|corruption', 'rcfltd.com', false, 3, null),
  ('FACT', 'psu', 'https://fact.co.in/home/Dynamicpages?MenuId=90', 'https://fact.co.in/home/Dynamicpages?MenuId=90',
   null, 'fact.co.in', false, 3, null),
  ('HLL Lifecare', 'psu', 'https://www.lifecarehll.com/careers', 'https://www.lifecarehll.com/careers',
   null, 'lifecarehll.com', false, 3, null),
  ('Spices Board', 'psu', 'https://www.indianspices.com/opportunities.html', 'https://www.indianspices.com/opportunities.html',
   null, 'indianspices.com', false, 3, null),
  ('Quality Council of India', 'psu', 'https://qcin.org/careers/', 'https://qcin.org/careers/',
   null, 'qcin.org', false, 3, null),
  ('Prasar Bharati', 'psu', 'https://prasarbharati.gov.in/pbvacancies/', 'https://prasarbharati.gov.in/pbvacancies/',
   null, 'prasarbharati.gov.in', false, 3, null),
  ('EdCIL', 'psu', 'https://www.edcilindia.co.in/en/current-opening', 'https://www.edcilindia.co.in/en/current-opening',
   'box:tr ;; title:2', 'edcilindia.co.in', false, 3, 'pc')
on conflict (ats_type, ats_slug) do nothing;

-- 5. A row that was already there only gets an empty website filled.
update public.companies c set website = v.website
  from (values
    ('https://sbi.co.in/web/careers/current-openings', 'sbi.co.in'),
    ('https://www.ibps.in/index.php/recruitment', 'ibps.in'),
    ('https://pnb.bank.in/Recruitments.aspx', 'pnb.bank.in'),
    ('https://www.canarabank.bank.in/pages/recruitment', 'canarabank.bank.in'),
    ('https://www.unionbankofindia.bank.in/en/common/recruitment', 'unionbankofindia.bank.in'),
    ('https://indianbank.bank.in/en/career', 'indianbank.bank.in'),
    ('https://www.iob.bank.in/Careers', 'iob.bank.in'),
    ('https://www.uco.bank.in/en/job-opportunities', 'uco.bank.in'),
    ('https://punjabandsind.bank.in/content/recruitment', 'punjabandsind.bank.in'),
    ('https://ippbonline.bank.in/web/ippb/current-openings', 'ippbonline.bank.in'),
    ('https://www.eximbankindia.in/careers', 'eximbankindia.in'),
    ('https://www.nhb.org.in/oppurtunitiesnhb/', 'nhb.org.in'),
    ('https://nabfid.org/careers', 'nabfid.org'),
    ('https://www.sebi.gov.in/sebiweb/about/AboutAction.do?doVacancies=yes', 'sebi.gov.in'),
    ('https://www.pfrda.org.in/get-to-know/careers/vacancies', 'pfrda.org.in'),
    ('https://ifsca.gov.in/Career/Index?MId=2-DsiKaFzcA=', 'ifsca.gov.in'),
    ('https://licindia.in/careers', 'licindia.in'),
    ('https://www.gicre.in/en/people-resources/career-en', 'gicre.in'),
    ('https://www.newindia.co.in/recruitment/list', 'newindia.co.in'),
    ('https://uiic.co.in/web/careers/recruitment', 'uiic.co.in'),
    ('https://nationalinsurance.nic.co.in/recruitment', 'nationalinsurance.nic.co.in'),
    ('https://www.joinindiannavy.gov.in/en/page/current-events', 'joinindiannavy.gov.in'),
    ('https://www.joinindianarmy.nic.in/n/officers-notifications.htm', 'joinindianarmy.nic.in'),
    ('https://afcat.edcil.co.in/', 'afcat.edcil.co.in'),
    ('https://iafrecruitment.edcil.co.in/agniveervayu', 'iafrecruitment.edcil.co.in'),
    ('https://indiancoastguard.gov.in/recruitment', 'indiancoastguard.gov.in'),
    ('https://rectt.bsf.gov.in/recruitment', 'rectt.bsf.gov.in'),
    ('https://rect.crpf.gov.in/', 'crpf.gov.in'),
    ('https://cisfrectt.cisf.gov.in/', 'cisf.gov.in'),
    ('https://recruitment.itbpolice.nic.in/', 'recruitment.itbpolice.nic.in'),
    ('https://recruitment.ssb.gov.in/advertisementsUrl', 'ssb.gov.in'),
    ('https://www.mha.gov.in/vacancies', 'mha.gov.in'),
    ('https://www.upsc.gov.in/active-examinations/', 'upsc.gov.in'),
    ('https://ssc.gov.in/api/general-website/portal/records?page=1&limit=20&contentType=notice-boards&key=createdAt&order=DESC&isAttachment=true&language=english&attributes=id,headline,examId,contentType,startDate,endDate,language,createdAt', 'ssc.gov.in'),
    ('https://rrb.indianrailways.gov.in/bengaluru', 'rrb.indianrailways.gov.in'),
    ('https://www.indiapost.gov.in/vacancies/recruitments', 'indiapost.gov.in'),
    ('https://ongcindia.com/web/eng/career/recruitment-notice', 'ongcindia.com'),
    ('https://www.bharatpetroleum.in/careers/current-openings', 'bharatpetroleum.in'),
    ('https://www.oil-india.com/advertisement-list', 'oil-india.com'),
    ('https://recruitment.eil.co.in/', 'engineersindia.com'),
    ('https://www.coalindia.in/career-cil/jobs-coal-india/', 'coalindia.in'),
    ('https://www.nhpcindia.com/welcome/language/en/job', 'nhpcindia.com'),
    ('https://www.npcil.nic.in/Content/289_1_Opportunities.aspx', 'npcil.nic.in'),
    ('https://nalcoindia.com/careers/', 'nalcoindia.com'),
    ('https://bdl-india.in/recruitments', 'bdl-india.in'),
    ('https://mazagondock.in/English/career/Career-Executives', 'mazagondock.in'),
    ('https://mazagondock.in/English/career/Career-Non-Executives', 'mazagondock.in'),
    ('https://mazagondock.in/English/career/Career-Apprentice', 'mazagondock.in'),
    ('https://grse.in/career/', 'grse.in'),
    ('https://cochinshipyard.in/careersummary/career_locations/1', 'cochinshipyard.in'),
    ('https://www.railtel.in/careers.html', 'railtel.in'),
    ('https://rac.gov.in/', 'rac.gov.in'),
    ('https://munitionsindia.in/career/', 'munitionsindia.in'),
    ('https://ddpdoo.gov.in/en/main/vacancies', 'avnl.co.in'),
    ('https://www.aweil.in/career?lang=en', 'aweil.in'),
    ('https://yantraindia.co.in/en/career', 'yantraindia.co.in'),
    ('https://indiaoptel.in/current-advertisements', 'indiaoptel.in'),
    ('https://goashipyard.in/notice-board/career/advertisement', 'goashipyard.in'),
    ('https://www.cpcl.co.in/company/people/careers/', 'cpcl.co.in'),
    ('https://secl-cil.in/jobs_secl', 'secl-cil.in'),
    ('https://www.mahanadicoal.in/Careers', 'mahanadicoal.in'),
    ('https://www.dvc.gov.in/cms-web/recruitment-notices', 'dvc.gov.in'),
    ('https://sjvn.nic.in/en/current-job', 'sjvn.nic.in'),
    ('https://www.seci.co.in/jobs', 'seci.co.in'),
    ('https://www.hindustancopper.com/Page/Career_new', 'hindustancopper.com'),
    ('https://www.hmtindia.com/careers/', 'hmtindia.com'),
    ('https://hecltd.com/jobs-at-hec.php', 'hecltd.com'),
    ('https://www.irel.co.in/careers', 'irel.co.in'),
    ('https://www.nfc.gov.in/recruitment.html', 'nfc.gov.in'),
    ('https://www.hwb.gov.in/recruitment-advertisement', 'hwb.gov.in'),
    ('https://www.bridgeroof.co.in/CAREER_NEW_2026', 'bridgeroof.co.in'),
    ('https://www.spmcil.com/discover-spmcil/', 'spmcil.com'),
    ('https://www.brbnmpl.co.in/careers/', 'brbnmpl.co.in'),
    ('https://rvnl.org/RVNL_cms/frontend/getJobData/en', 'rvnl.org'),
    ('https://www.ircon.org/career-ircon/contract-employment', 'ircon.org'),
    ('https://www.ircon.org/career-ircon/regular-employment', 'ircon.org'),
    ('https://dfccil.com/Carrer/index?Id=1', 'dfccil.com'),
    ('https://www.irctc.com/new-openings.php', 'irctc.com'),
    ('https://www.nhsrcl.in/vacancy-notice.aspx', 'nhsrcl.in'),
    ('https://chennaimetrorail.org/job-notifications/', 'chennaimetrorail.org'),
    ('https://www.gujaratmetrorail.com/careers/', 'gujaratmetrorail.com'),
    ('https://kochimetro.org/careers/kmrl_vacancy.php?vac_type=jobs&company=KMRL', 'kochimetro.org'),
    ('https://pb.icf.gov.in/', 'icf.indianrailways.gov.in'),
    ('https://www.rrc-wr.com/', 'rrc-wr.com'),
    ('https://aaiclas.aero/career', 'aaiclas.aero'),
    ('https://www.aiasl.in/backend/api/recruitment', 'aiasl.in'),
    ('https://www.pawanhans.co.in/english/career.aspx', 'pawanhans.co.in'),
    ('https://www.nbccindia.in/webEnglish/jobs', 'nbccindia.in'),
    ('https://rep.wapcos.co.in/careers/', 'wapcos.co.in'),
    ('https://epi.gov.in/career', 'epi.gov.in'),
    ('https://www.jnport.gov.in/page/careers/blFJVkdZUThLQzc4ZWdXWk4xMkZ0UT09', 'jnport.gov.in'),
    ('https://vpt.shipping.gov.in/Template/navigateTemplate/gnt/Q2FyZWVycw==', 'vpt.shipping.gov.in'),
    ('https://newmangaloreport.gov.in/vacancy', 'newmangaloreport.gov.in'),
    ('https://mumbaiport.gov.in/cmsapi/api/people-career-jobs-advertisements', 'mumbaiport.gov.in'),
    ('https://externalexam.bsnl.co.in/', 'bsnl.co.in'),
    ('https://www.tcil.net.in/current_opening.php', 'tcil.net.in'),
    ('https://celindia.co.in/career-opportunity', 'celindia.co.in'),
    ('https://recruitment.nic.in/index_new.php', 'nic.in'),
    ('https://nicsi.nic.in/nicsi/vacancies/', 'nicsi.nic.in'),
    ('https://dic.gov.in/careers/', 'dic.gov.in'),
    ('https://www.vssc.gov.in/careers.html', 'vssc.gov.in'),
    ('https://www.ursc.gov.in/jobs/jobs.jsp', 'ursc.gov.in'),
    ('https://www.sac.gov.in/careers/', 'sac.gov.in'),
    ('https://apps.shar.gov.in/sdscshar/result1.jsp', 'shar.gov.in'),
    ('https://www.nrsc.gov.in/nrscnew/Advt_Active.php', 'nrsc.gov.in'),
    ('https://www.prl.res.in/prl-eng/advertisement', 'prl.res.in'),
    ('https://www.igcar.gov.in/recruitment.html', 'igcar.gov.in'),
    ('https://www.vecc.gov.in/recruitment', 'vecc.gov.in'),
    ('https://www.ipr.res.in/careers', 'ipr.res.in'),
    ('https://www.csir.res.in/en/career-opportunities/recruitment', 'csir.res.in'),
    ('https://www.niot.res.in/careers', 'niot.res.in'),
    ('https://www.icmr.gov.in/employment-opportunities', 'icmr.gov.in'),
    ('https://www.esic.gov.in/recruitments', 'esic.gov.in'),
    ('https://www.bis.gov.in/career-opportunities/1961-2/?lang=en', 'bis.gov.in'),
    ('https://trai.gov.in/vacancies', 'trai.gov.in'),
    ('https://www.ireda.in/IredaWebPortal/careers', 'ireda.in'),
    ('https://irfc.co.in/page/active-jobs', 'irfc.co.in'),
    ('https://careers.nfl.co.in/', 'nationalfertilizers.com'),
    ('https://www.rcfltd.com/hrrecruitment/recruitment-1', 'rcfltd.com'),
    ('https://fact.co.in/home/Dynamicpages?MenuId=90', 'fact.co.in'),
    ('https://www.lifecarehll.com/careers', 'lifecarehll.com'),
    ('https://www.indianspices.com/opportunities.html', 'indianspices.com'),
    ('https://qcin.org/careers/', 'qcin.org'),
    ('https://prasarbharati.gov.in/pbvacancies/', 'prasarbharati.gov.in'),
    ('https://www.edcilindia.co.in/en/current-opening', 'edcilindia.co.in')
  ) as v(ats_slug, website)
 where c.ats_type = 'psu' and c.ats_slug = v.ats_slug and c.website is null;

-- Check afterwards:
--   select psu_group, active, count(*), count(last_checked_at) as checked, min(last_checked_at) as oldest
--   from public.companies where ats_type = 'psu' group by 1, 2 order by 1, 2;

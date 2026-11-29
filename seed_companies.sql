-- Companies to watch. Run in the Supabase SQL editor.
--
-- ats_type 'eightfold': ats_slug = website/domain, e.g. careers.qualcomm.com/qualcomm.com
--                      fetch_filter = a location such as India.
-- ats_type 'workday':  ats_slug = tenant/server/site, e.g. qualcomm/wd12/External
--                      (open a job on the company's Workday page; the address is
--                       https://<tenant>.<server>.myworkdayjobs.com/<site>/job/...)
--                      fetch_filter = search word, e.g. India, so we only read that slice.
-- ats_type 'webpage':  ats_slug = the address of a notices/recruitment page,
--                      fetch_filter = a word pattern the link text must match.
-- ats_type 'greenhouse' / 'lever': ats_slug from boards.greenhouse.io/<slug> or jobs.lever.co/<slug>.

insert into companies (name, ats_type, ats_slug, careers_url, fetch_filter) values
  ('Qualcomm', 'eightfold', 'careers.qualcomm.com/qualcomm.com', 'https://careers.qualcomm.com/careers', 'India'),
  ('NVIDIA',   'eightfold', 'nvidia.eightfold.ai/nvidia.com',    'https://nvidia.eightfold.ai/careers',    'India')
on conflict (ats_type, ats_slug) do nothing;
-- Running this file twice is safe: companies already in the table are skipped.
-- NVIDIA's address is my best guess: test it with check_feed.py before relying on it.

-- Add these once you have confirmed the address (see the chat message):
--   Intel      -> check whether its careers page is on myworkdayjobs.com
--   BEL        -> 'webpage', the address of BEL's Careers > Recruitment advertisements page, filter 'recruit|engineer|trainee|apprentice'
--   DRDO       -> 'webpage', the address of DRDO's recruitment notices page, same style of filter
-- Google, Microsoft, Infosys, BMW: not supported yet (no feed we can read reliably).

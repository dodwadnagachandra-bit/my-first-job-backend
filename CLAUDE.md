# My First Job: project guide for Claude Code

## What this is
King's startup app "My First Job" (public Android app on Google Play). It watches company career
pages and, when a NEW opening appears, sends a push notification and an email. Later ideas:
AI-drafted applications that the user reviews and submits; a community feed of Google Forms links
shared on LinkedIn/WhatsApp. This repo is the **backend job watcher**; the Android app is not built yet.

## About the owner (how to work with him)
* King is a recent ECE graduate in Bengaluru (IST), still learning to code. Windows PC, runs
  commands in Command Prompt from `N:\My_First_Job`.
* ALWAYS explain code in detail, line by line, in plain language. Keep a `STEPn_WALKTHROUGH.md`
  per step (existing ones: CODE_, STEP2_ to STEP5_).
* Give small numbered steps with exact commands and exact button names. Say how long things take.
* Never ask him to paste secrets in chat. Never commit `.env`.

## Layout
* `watcher/fetchers.py`: one reader per hiring system (FETCHERS dict): greenhouse, lever, workday,
  eightfold, smartrecruiters, oraclecloud, icims, webpage. Each returns `Job` objects (models.py).
* `watcher/detector.py`: compare previous vs fetched jobs -> new / closed. First check of a company
  stores jobs WITHOUT notifying. An empty feed is not treated as "everything closed".
* `watcher/checker.py`: `run_all` loops active companies; `ONLY_ATS` / `SKIP_ATS` env vars choose systems.
* `watcher/repository.py`: Supabase access. `watcher/config.py`: reads `.env`.
* `run_once.py`: one full check. `check_feed.py <ats_type> <slug> [filter] [days]`: test one company.
* `probe_careers.py` + `career_links.csv`: detects which system each career page uses (run on GitHub).
* `test_candidates.py` + `candidates.csv`: tries readers on real sites (run on GitHub, writes test_results.csv).
* `schema.sql`, `migration_step3.sql`, `migration_step5.sql`, `seed_companies.sql`: database.
* Tests: `python -m unittest discover -s tests` (29 tests, all offline). Run before every commit.

## Running it
* GitHub Actions `Check career pages` (`.github/workflows/check-jobs.yml`): every 15 min, skips Workday.
  Secrets `SUPABASE_URL`, `SUPABASE_SECRET_KEY` are set on the repo. Repo is public (free minutes).
* King's PC: `run_workday.bat` (ONLY_ATS=workday) every 15 min via Windows Task Scheduler
  (`schtasks /Create /SC MINUTE /MO 15 /TN "MyFirstJob Workday" /TR "N:\My_First_Job\run_workday.bat"`).
  Log: `workday_log.txt`. Only runs while the PC is on.
* Manual GitHub workflows: `Probe career pages`, `Test new companies` (they commit result CSVs).

## Database (Supabase, project id jycbjzjclojsciozgitd)
Tables `companies` (ats_type, ats_slug, careers_url, fetch_filter, active, last_checked_at) and
`jobs` (unique company_id+external_id, is_open, posted_at). RLS on. The backend uses the SECRET key
(server only, never in the app). To add a company: insert a row into `companies`, then keep
`seed_companies.sql` in step.

## Slug formats (ats_slug) and filter
* workday `tenant/wdN/Site` | eightfold `host/domain` | oraclecloud `host/siteNumber`
* smartrecruiters `CompanyId` (filter = 2-letter country, e.g. in) | greenhouse/lever board name
* icims portal host | webpage = full URL (filter = regex on link text)
* fetch_filter is usually `India`. Only jobs posted in the last 2 days (MAX_AGE_DAYS) are kept;
  jobs without a date are kept.

## Status (1 Dec 2026)
Watching 16 companies: Qualcomm, NVIDIA, Micron, Lam Research (eightfold); Texas Instruments,
Honeywell, onsemi, Emerson, KPMG India, Zensar (oraclecloud); Renesas (smartrecruiters);
Accenture, Intel, Genpact, Marvell, Valeo (workday, from the PC; Genpact/Marvell/Valeo untested).

## Known problems
* Workday answers 429 to GitHub's servers (works from King's PC). Need an always-on host whose IP
  Workday accepts (test a small server before launch).
* Arm: `earlycareers-arm.icims.com` is behind an AWS robot check. The real site `careers.arm.com`
  works but uses a Radancy/TalentBrew-style site: links `/job/<city>/<title>/<id>`, no dates,
  paginated. Needs a new reader (the same reader would serve other companies).
* 71 of 100 career pages in `probe_results.csv` are "unknown" (JavaScript-built, own portals or
  blocked 403: Infosys, TCS, Cognizant, Wipro, HCLTech, Google, Microsoft, BMW...). Big IT firms hire in
  drives, so watch their fresher/off-campus announcement pages with the `webpage` reader.
* Renesas shows a placeholder city "Dummy" on some jobs (their data).

## Next steps
1. Alerts: email via Resend, then push via Firebase Cloud Messaging; per-user watch lists and accounts.
2. Arm and the unknown pages; DRDO, BEL, ISRO, HAL, BARC notice pages with the `webpage` reader.
3. Android app (React Native / Expo), Google Play release (developer account, closed testing,
   privacy policy, DPDP compliance, in-app account deletion), AI application drafts (Claude API),
   Google Forms community feed, Play Billing subscription.
4. Design screens and the final logo already exist in Canva (design id DAHbwdibrCs) and a design canvas.

## Conventions
* Python 3.12 on GitHub, 3.13 on King's PC. Libraries: requests, supabase, python-dotenv.
* Retry 429 politely; page delay 1 second; never hammer a site.
* Commit messages end with the Co-Authored-By line used in this repo.

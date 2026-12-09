# To do

## 1. Renew the timer's GitHub token before 4 Jan 2027 (about 5 minutes)
The token `cron-job-trigger` used by cron-job.org expires on 4 Jan 2027. After that the timer fails with 401.
1. github.com: your photo, **Settings**, **Developer settings**, **Personal access tokens**, **Fine-grained tokens**,
   `cron-job-trigger`, **Regenerate token**. Expiration: **Custom**, one year ahead. Copy the new token.
2. cron-job.org: **Cronjobs**, **EDIT** on "My First Job check", **ADVANCED** tab, `Authorization` header =
   `Bearer ` + new token. Then **SAVE** (Test run alone saves nothing). Check that the job is not "Inactive".

## 2. Switch to per-user alert emails (about 20 minutes, after the review)
Every app user then gets only THEIR jobs (their companies or roles), at most one email an hour. Your own
"all new jobs" email stops; you get your matches like every other user.
**Important: your PC already runs the NEW code** (it runs straight from this folder). Until step 1 is done, the PC's
runs send NO alert emails at all (their new jobs get push only; the log says "Is
database/migration_step18_user_emails.sql applied?"). GitHub keeps sending the old all-jobs email until step 2.
So do step 1 first and as soon as possible, and step 2 right after it.
1. Supabase, **SQL Editor**, **New query**: paste all of `database/migration_step18_user_emails.sql`, **Run**
   (a few seconds; safe to run twice).
2. Upload the changed backend files to GitHub (never `.env`): `code/run_once.py`, `code/watcher/config.py`,
   `code/watcher/notifier.py`, `code/watcher/repository.py`, the new `code/watcher/email_alerts.py`,
   `code/tests/test_notifier.py`, `code/tests/test_run_once.py`, `code/tests/test_alert_queue.py`,
   the new `code/tests/test_email_alerts.py`,
   `.github/workflows/check-jobs.yml`, `.env.example`, `database/migration_step18_user_emails.sql`,
   `supabase/functions/tests/user_emails_sql_test.ts`.
3. GitHub repo, **Settings**, **Secrets and variables**, **Actions**: delete the secret `ALERT_EMAIL_TO` (no longer
   used). Keep `RESEND_API_KEY`.
4. In `N:\My_Project\My_First_Job\.env` you may delete the `ALERT_EMAIL_TO=` line (it is ignored now; the log
   says "ALERT_EMAIL_TO is no longer used" while it is there). Keep `RESEND_API_KEY`.
5. In the app (Profile), check that **Email alerts** shows a tick. On the next run with a new job for your
   companies or roles, the email comes to your sign-in address.
6. Later: with the test sender `onboarding@resend.dev`, Resend refuses every address except your own (the log
   shows "Alert email for user xxxxxxxx NOT sent (HTTP 403 ...)"). For other users, verify your own domain in
   Resend and set `ALERT_EMAIL_FROM` (GitHub secret and `.env`), e.g. `My First Job <alerts@your-domain.com>`.

## Done
* 7 Dec 2026: checked after adding 32 companies. PC run 10:55 read 65 companies in 19.5 min (0 failed); GitHub run
  10:45 read 87 companies (0 failed), Microsoft works from GitHub (no 429). If a PC run ever passes 25 min, switch off
  Motorola Solutions and P&G first.
* 6 Dec 2026: cron-job.org timer "My First Job check" starts the GitHub check every 15 minutes (first scheduled 204
  at 5:00 PM IST). cron-job.org turns a job **Inactive** after many failures: then fix it, enable it and SAVE.
* 6 Dec 2026: email alerts on. Resend key in `.env` and in the GitHub secrets `RESEND_API_KEY`, `ALERT_EMAIL_TO`.
  Free limit: 100 emails a day, 3,000 a month.

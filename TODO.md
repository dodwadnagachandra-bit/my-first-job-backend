# To do

## 1. Renew the timer's GitHub token before 4 Jan 2027 (about 5 minutes)
The token `cron-job-trigger` used by cron-job.org expires on 4 Jan 2027. After that the timer fails with 401.
1. github.com: your photo, **Settings**, **Developer settings**, **Personal access tokens**, **Fine-grained tokens**,
   `cron-job-trigger`, **Regenerate token**. Expiration: **Custom**, one year ahead. Copy the new token.
2. cron-job.org: **Cronjobs**, **EDIT** on "My First Job check", **ADVANCED** tab, `Authorization` header =
   `Bearer ` + new token. Then **SAVE** (Test run alone saves nothing). Check that the job is not "Inactive".

## 2. Check the first runs after adding 32 companies (7 Dec 2026, about 5 minutes)
1. PC: open `workday_log.txt`. The two newest runs should each take **under 25 minutes** (start and end times).
   If longer, tell Claude: Motorola Solutions and P&G can be switched off first.
2. GitHub: open the newest **Check career pages** run. If **Microsoft** shows `429`, tell Claude to switch it off
   (`update companies set active = false where ats_type = 'eightfold' and ats_slug = 'apply.careers.microsoft.com/microsoft.com';`).

## Done
* 6 Dec 2026: cron-job.org timer "My First Job check" starts the GitHub check every 15 minutes (first scheduled 204
  at 5:00 PM IST). cron-job.org turns a job **Inactive** after many failures: then fix it, enable it and SAVE.
* 6 Dec 2026: email alerts on. Resend key in `.env` and in the GitHub secrets `RESEND_API_KEY`, `ALERT_EMAIL_TO`.
  Free limit: 100 emails a day, 3,000 a month.

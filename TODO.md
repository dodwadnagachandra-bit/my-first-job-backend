# To do

## 1. Renew the timer's GitHub token before 4 Jan 2027 (about 5 minutes)
The token `cron-job-trigger` used by cron-job.org expires on 4 Jan 2027. After that the timer fails with 401.
1. github.com: your photo, **Settings**, **Developer settings**, **Personal access tokens**, **Fine-grained tokens**,
   `cron-job-trigger`, **Regenerate token**. Expiration: **Custom**, one year ahead. Copy the new token.
2. cron-job.org: **Cronjobs**, **EDIT** on "My First Job check", **ADVANCED** tab, `Authorization` header =
   `Bearer ` + new token. Then **SAVE** (Test run alone saves nothing). Check that the job is not "Inactive".

## 2. Every month: empty the Sent folder of the alert Gmail (about 1 minute)
Why: the privacy policy promises that copies of alert emails are deleted within about 60 days.
1. Sign in to Gmail as `myfirstjob.alerts@gmail.com`, open **Sent**, select all, **Delete**.
2. Open **Bin** (or **Trash**), **Empty Bin now**. Set a monthly reminder on your phone.

## 3. Google Play (in this order)
1. Make a new app build (the `allowBackup` setting needs one).
2. Google Play developer account (about $25, once; your real name and ID are needed).
3. Closed test: at least 12 testers who stay in the test for 14 days in a row.
4. Data safety form and store page, with the links of the privacy policy and the delete-account page.

## Done
* 20 Dec 2026: privacy policy, delete-account and terms pages online (GitHub Pages, folder `docs`); phone push alerts
  work; database addresses and user ids no longer written to the run logs.
* Per-user alert emails (migration 18) and sending through Gmail, also for the sign-in codes. Optional: delete the
  unused `ALERT_EMAIL_TO=` line in `.env`.
* 7 Dec 2026: checked after adding 32 companies. PC run 10:55 read 65 companies in 19.5 min (0 failed); GitHub run
  10:45 read 87 companies (0 failed), Microsoft works from GitHub (no 429). If a PC run ever passes 25 min, switch off
  Motorola Solutions and P&G first.
* 6 Dec 2026: cron-job.org timer "My First Job check" starts the GitHub check every 15 minutes (first scheduled 204
  at 5:00 PM IST). cron-job.org turns a job **Inactive** after many failures: then fix it, enable it and SAVE.
* 6 Dec 2026: email alerts on. Resend key in `.env` and in the GitHub secrets `RESEND_API_KEY`, `ALERT_EMAIL_TO`.
  Free limit: 100 emails a day, 3,000 a month.

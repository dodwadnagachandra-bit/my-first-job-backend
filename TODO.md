# To do

## 1. Turn on email alerts (about 10 minutes)
The code is ready on the PC (not uploaded to GitHub yet). It sends one email per run when new jobs appear.
A and B done 6 Dec 2026 (test email arrived). Still to do: C, if not done yet.

### A. Resend account and key
1. https://resend.com, **Sign up** with the Gmail that should get the alerts (the free test sender only
   delivers to the account owner's own email until we add our own domain).
2. **API Keys**, **Create API Key**. Name `my-first-job`, permission **Sending access**, **Add**.
3. Copy the key (starts with `re_`, shown once). Never paste it in chat.

### B. On the PC
1. Open `.env` (this folder) in Notepad and add two lines at the end:
   `RESEND_API_KEY=re_your_key` and `ALERT_EMAIL_TO=your_gmail`. No spaces, no quotes. Save.

### C. On GitHub
1. Repo `my-first-job-backend`, **Settings**, **Secrets and variables**, **Actions**, **New repository secret**.
2. Name `RESEND_API_KEY`, the key as the secret, **Add secret**. Again: `ALERT_EMAIL_TO`, your Gmail.

Free limit: 100 emails a day, 3,000 a month.

## Done
* 6 Dec 2026: cron-job.org timer "My First Job check" starts the GitHub check every 15 minutes (test run gave 204).
  Its GitHub token `cron-job-trigger` expires in about Dec 2027: regenerate it then and paste it into the
  cron-job.org Authorization header (`Bearer ` + token). If the job starts failing with 401, the token expired.

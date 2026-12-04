# To do

## 1. Make GitHub check every 15 minutes (about 15 minutes)
GitHub's own timer skips many runs, so the free site cron-job.org will start the check instead.

### Make a GitHub token that can only start workflows in this repo
1. github.com: your photo, **Settings**, **Developer settings**, **Personal access tokens**, **Fine-grained tokens**,
   **Generate new token**.
2. Name: `cron-job-trigger`. Expiration: 1 year.
3. Repository access: **Only select repositories**, then `my-first-job-backend`.
4. Repository permissions: set **Actions** to **Read and write**. Leave the rest.
5. **Generate token** and copy it (shown only once). Put it only in cron-job.org, never in chat.

### Create the timer
1. Sign up at https://cron-job.org, then **Dashboard**, **Create cronjob**.
2. Title: `My First Job check`. Schedule: **Every 15 minutes**. URL:
   `https://api.github.com/repos/dodwadnagachandra-bit/my-first-job-backend/actions/workflows/check-jobs.yml/dispatches`
3. **Advanced** tab: method **POST**, request body `{"ref":"main"}`, and these headers:
   * `Accept` = `application/vnd.github+json`
   * `Authorization` = `Bearer ` followed by your token
   * `X-GitHub-Api-Version` = `2022-11-28`
   * `Content-Type` = `application/json`
4. **Create**, then **Test run**. **204 No Content** means it works. 401 = wrong or expired token.
   403 or 404 = the token lacks the Actions permission, or the repo name is wrong.

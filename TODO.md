# To do

## 1. Put the tidied folder on GitHub (about 20 minutes)
GitHub still has the old layout and keeps running it until you finish step 2. Do these in order.
Repo: `my-first-job-backend`. NEVER upload `.env` or the `downloads` folder.

1. **Upload the new folders.** First delete the `__pycache__` folders inside `code\watcher` and `code\tests` on your PC
   (Python makes them again by itself). If the repo's main page has `probe_results.csv` or `test_results.csv`, download
   them into your `data` folder. Then on the repo's main page click **Add file**, then **Upload files**. Drag in the folders
   `code`, `data` and `database`, plus the files `CLAUDE.md`, `TODO.md`, `run_workday.bat` and `run_workday_hidden.vbs`.
   Click **Commit changes**.
2. **Update the 3 workflow files.** On GitHub open `.github/workflows/check-jobs.yml` and click the pencil icon.
   Replace everything with the text of the same file on your PC, then click **Commit changes**.
   Do the same for `probe-careers.yml` and `test-companies.yml`.
3. **Check it works.** Open **Actions**, then **Check career pages**, then **Run workflow**. Wait for the green tick.
4. **Only after the green tick, delete the old copies on GitHub:** the `watcher` and `tests` folders on the main page, and
   the old `.py`, `.sql`, `.csv`, `requirements.txt` and `..._WALKTHROUGH.md` files on the main page.
   Open the folder or file, click the **...** menu (top right), choose **Delete directory** or **Delete file**, then
   **Commit changes**. Keep everything else: `.github`, `code`, `data`, `database`, `CLAUDE.md`, `TODO.md`,
   `run_workday.bat`, `run_workday_hidden.vbs`, `.gitignore` and `.env.example`.
5. Tell Claude "uploaded". Claude will switch on the 53 waiting companies.

## 2. Make GitHub check every 15 minutes (about 15 minutes)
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

# Step 4 – Running the checker automatically (GitHub Actions): line-by-line walkthrough

New file: `.github/workflows/check-jobs.yml`. GitHub reads any file in that exact folder and runs it for you
on GitHub's own computers, so your PC can be off.

- `name: Check career pages` – the label shown in GitHub's "Actions" tab.

## on: (when it runs)
- `schedule:` / `- cron: "*/15 * * * *"` – a cron timer. Five fields: minute, hour, day, month, weekday.
  `*/15` in the minute field means "every 15 minutes"; the other four `*` mean "any". Times are UTC.
  GitHub may start a run a few minutes late when it is busy.
- `workflow_dispatch:` – adds a "Run workflow" button so you can start it by hand to test.

## concurrency: (never two at once)
- `group: check-jobs` – all runs share one name.
- `cancel-in-progress: false` – if a run is still going when the next timer fires, the new one waits instead of
  killing the old one. This stops two runs saving the same jobs at the same moment.

## jobs: check:
- `runs-on: ubuntu-latest` – a fresh Linux computer is created for every run.
- `timeout-minutes: 10` – if something hangs, GitHub stops it after 10 minutes.

## steps:
1. `uses: actions/checkout@v4` – copies your repository's files onto that computer.
2. `uses: actions/setup-python@v5` with `python-version: "3.12"` installs Python 3.12; `cache: pip` remembers
   the downloaded libraries so later runs start faster.
3. `run: pip install -r requirements.txt` – installs requests, supabase and python-dotenv (same as on your PC).
4. `run: python run_once.py` – the same command you ran by hand. `env:` hands it the settings:
   - `${{ secrets.SUPABASE_URL }}` and `${{ secrets.SUPABASE_SECRET_KEY }}` are read from GitHub's encrypted
     "Secrets" store, which you fill in once. They are hidden in logs and never stored in the code.
   - `MAX_AGE_DAYS: "2"` – the 2-day window. Quotes keep it as text, which the code converts to a number.
There is no `.env` file on that computer. The code's `load_dotenv()` quietly finds nothing and uses these settings.

# Step 2 – Saving jobs to the database: line-by-line walkthrough

New files: `watcher/config.py`, `watcher/repository.py`, `watcher/checker.py`, `run_once.py`,
`tests/test_checker.py`, `requirements.txt`, `.env.example`, `.gitignore`, `seed_companies.sql`.

## requirements.txt
The libraries to install with `pip install -r requirements.txt`:
- `requests` – web requests (used in step 1).
- `supabase` – the official Python client for your database.
- `python-dotenv` – reads secret settings from a `.env` file.

## .env.example and .gitignore
- `.env.example` is a template. You copy it to `.env` and put your real project address and secret key in. The template has fake values so it is safe to share.
- `SUPABASE_URL` – your project's address. `SUPABASE_SECRET_KEY` – the server-only key that can write to the database. Treat it like a password: never put it in the Android app, in chat, or in GitHub.
- `.gitignore` tells the Git version-control tool to never upload `.env` (or the temporary `__pycache__` folders).

## watcher/config.py
- `import os` – lets Python read environment variables.
- `from dotenv import load_dotenv` – the helper that loads `.env`.
- `def load_settings():` – one function that returns the two settings.
- `load_dotenv()` – reads `.env` and puts its lines into the environment.
- `os.environ.get("SUPABASE_URL")` – reads one setting; returns nothing (None) if absent instead of crashing.
- `if not url or not key:` – if either is missing, stop with a clear message telling you what to do.
- `return url, key`.

## watcher/repository.py
A "repository" is the one class that talks to the database. Everything else asks it for data and never writes database commands itself. This keeps the rest of the code simple and testable.
- `PAGE_SIZE = 1000` – Supabase returns at most 1000 rows per request, so bigger lists are fetched in pages.
- `CHUNK_SIZE = 100` – when updating many jobs at once we send them 100 at a time, because very long web addresses get rejected.
- `class SupabaseRepository:` / `def __init__(self, client):` – stores the database connection (`client`) for later.

`get_active_companies`
- `self.client.table("companies").select("*").eq("active", True).execute()` – reads like a sentence: from the companies table, select all columns, where active is true, run it.
- `return response.data` – the rows, as a list of dictionaries.

`get_open_job_ids(company_id)`
- Returns the IDs of this company's jobs that are currently open.
- `ids = set()` – a set holds each ID once. `start = 0` – where the current page begins.
- `while True:` – loop until we've read every page.
- `.select("external_id")` – we only need that one column. `.eq("company_id", ...)` and `.eq("is_open", True)` – this company, open jobs only.
- `.range(start, start + PAGE_SIZE - 1)` – rows 0–999, then 1000–1999, and so on.
- `ids.update(row["external_id"] for row in rows)` – adds this page's IDs.
- `if len(rows) < PAGE_SIZE: break` – a short page means it was the last one.
- `start += PAGE_SIZE` – move to the next page.

`save_jobs(company_id, jobs)`
- `if not jobs: return` – nothing to save.
- The list comprehension turns each `Job` into a dictionary whose keys match the table's column names (`url` becomes `apply_url`).
- `"is_open": True` – a saved job is open.
- `.upsert(rows, on_conflict="company_id,external_id")` – "insert, or update if it already exists". The pair `company_id,external_id` is the unique rule from the schema. If a job that was closed comes back, this reopens it instead of crashing. We don't send `first_seen_at`, so the original date is kept.

`mark_closed(company_id, external_ids)`
- `ids = list(external_ids)` – sets can't be sliced, lists can.
- `for i in range(0, len(ids), CHUNK_SIZE):` – steps 0, 100, 200…
- `chunk = ids[i : i + CHUNK_SIZE]` – the next 100.
- `.update({"is_open": False}).eq("company_id", ...).in_("external_id", chunk)` – set is_open to false for this company's jobs whose ID is in the chunk. (`in_` has an underscore because `in` is a reserved word in Python.)

`mark_checked(company_id)`
- Writes the current UTC time into the company's `last_checked_at`. Having a value there is how the checker knows the first check is over.

`create_repository(url, key)`
- `from supabase import create_client` is inside the function so that tests, which use a fake database, don't need the library installed.
- Builds the connection and wraps it in the repository.

## watcher/checker.py
- `import logging` – Python's standard way of writing status messages. `log = logging.getLogger("watcher")` – our named logger.
- `from .detector import compare` and `from .fetchers import fetch_jobs` – the step 1 pieces.

`def check_company(company, repo, fetch=fetch_jobs):` – checks one company.
- `fetch=fetch_jobs` – the downloading function is passed in. Normally it downloads from the web, and tests pass a fake one.
- `fetched = fetch(company["ats_type"], company["ats_slug"])` – download the current jobs.
- `previous_ids = repo.get_open_job_ids(company["id"])` – what we had open before.
- `is_first_check = company["last_checked_at"] is None` – never checked means first check.
- `result = compare(...)` – the step 1 decision logic.
- `if result.suspicious_empty:` – log a warning and return early. We do NOT mark the company as checked and change nothing, so the next run tries again.
- Otherwise: save new jobs, mark vanished jobs closed, mark the company checked, and return the result.
- The order matters. If the program stops halfway, the company is not marked checked, so the next run repeats the work safely (saving is an upsert, so no duplicates).

`def run_all(repo, fetch=fetch_jobs):` – checks every active company.
- `summary = {"checked": 0, "failed": 0, "new_jobs": []}` – counters and a list of new jobs.
- `for company in repo.get_active_companies():` – loop over the companies.
- `try: ... except Exception:` – if one company errors (feed down, bad slug), `log.exception` records the full error, we count a failure, and `continue` moves on. One bad company never stops the rest.
- After a success we count it and add each job in `result.to_notify` to the summary together with the company name. The notification step will use this list.

## run_once.py
- The file you run: `python run_once.py`.
- `logging.basicConfig(...)` – turns logging on, with a timestamp and level on each line.
- `load_settings()` → `create_repository(url, key)` → `run_all(repo)` – load the settings, connect, check everything.
- The `print` lines give a one-line summary plus one line per new job.
- `if __name__ == "__main__": main()` – only runs when you start this file directly, not when another file imports it.

## tests/test_checker.py
- `FakeRepository` is a pretend database kept in Python dictionaries, with the same method names as the real one. `self.jobs` maps (company, job ID) to open or closed.
- Test 1: first run stores jobs without notifying, then a new job triggers exactly one notification.
- Test 2: a job that disappears is marked closed.
- Test 3: an empty feed changes nothing.
- Test 4: one failing company is counted as failed, the other still succeeds, and the failed one is not marked checked.
The log line "RuntimeError: feed down" printed during tests is test 4 on purpose.

Run all 11 tests: `python -m unittest discover -s tests -t . -v`

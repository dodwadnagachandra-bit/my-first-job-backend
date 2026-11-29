# My First Job – Backend Step 1: Line-by-line walkthrough

Folder layout
- `schema.sql` – the database tables
- `watcher/models.py` – the shape of one job
- `watcher/fetchers.py` – downloads jobs from a company's career-page feed
- `watcher/detector.py` – decides which jobs are new
- `tests/test_watcher.py` – 7 automatic checks (all pass)

---------------------------------------------------------------
## 1. schema.sql
`create table companies (` – makes a table named companies. One row per company we watch.
- `id uuid primary key default gen_random_uuid()` – a unique random ID for every row. "primary key" means no two rows can share it. "default" means the database fills it in for us.
- `name text not null` – the company's display name. "not null" means it must be given.
- `ats_type text not null check (ats_type in ('greenhouse','lever'))` – which hiring platform the company uses. The `check` rejects any other value, so a typo can't get in.
- `ats_slug text not null` – the company's short name on that platform (the part of the feed URL that identifies it).
- `careers_url text` – the company's normal careers page, for showing to users. Optional.
- `active boolean not null default true` – lets us pause watching a company without deleting it.
- `last_checked_at timestamptz` – when we last read its feed. It is empty until the first check, and the code uses that to know a company is new.
- `unique (ats_type, ats_slug)` – the same company can't be added twice.

`create table jobs (` – one row per job opening.
- `id` – same idea as above.
- `company_id uuid not null references companies(id) on delete cascade` – links the job to its company. "references" stops us pointing at a company that doesn't exist. "on delete cascade" deletes a company's jobs automatically if the company is deleted.
- `external_id text not null` – the job's ID on the company's platform. This is how we recognise a job we've already seen.
- `title`, `location` – what the user sees.
- `apply_url text not null` – the link the "Open application page" button uses.
- `posted_at timestamptz` – date from the platform, if it gives one.
- `first_seen_at ... default now()` – when WE first saw it. This is the reliable "new" timestamp.
- `is_open boolean ... default true` – set to false when the job disappears from the feed.
- `unique (company_id, external_id)` – the same job can't be stored twice for one company.

`create index jobs_company_open_idx on jobs (company_id, is_open);` – an index, like a book's index: it makes "give me this company's open jobs" fast when there are many rows.

---------------------------------------------------------------
## 2. watcher/models.py
- `from dataclasses import dataclass` – a Python helper that writes the boring setup code for a simple data holder.
- `from typing import Optional` – lets us say a value may be missing.
- `@dataclass(frozen=True)` – turns the class below into a data holder. "frozen" makes it read-only after creation, so a job can't change by accident.
- `class Job:` – our single, platform-independent description of a job.
- `external_id: str` … `url: str` – the four fields every job must have.
- `posted_at: Optional[str] = None` – may be missing, defaults to None.

Why this exists: Greenhouse and Lever describe jobs differently. The fetchers convert both into this one shape so the rest of the app never cares which platform it came from.

---------------------------------------------------------------
## 3. watcher/fetchers.py
Imports
- `from datetime import datetime, timezone` – used to turn Lever's timestamp into a date.
- `import requests` – the library that makes web requests.
- `from .models import Job` – the job shape from step 2.

Settings
- `TIMEOUT_SECONDS = 15` – give up on a request after 15 seconds, so one slow company can't freeze the whole checker.
- `HEADERS = {"User-Agent": ...}` – tells the website who is asking. Polite bots identify themselves. Replace the email with yours.

`def _get_json(url):` – the one place that touches the network.
- `requests.get(url, headers=HEADERS, timeout=TIMEOUT_SECONDS)` – downloads the page.
- `response.raise_for_status()` – turns an error reply (404, 500) into a Python error instead of pretending it worked.
- `return response.json()` – converts the reply text into Python lists and dictionaries.
The leading underscore means "internal helper". The tests replace this one function so they never need the internet.

`def fetch_greenhouse(slug):`
- Builds the feed address from the slug and downloads it.
- `jobs = []` – the list we'll fill.
- `for item in data.get("jobs", []):` – loops over each job in the reply; `.get("jobs", [])` returns an empty list if the key is missing, instead of crashing.
- `(item.get("location") or {}).get("name", "")` – the location is a nested object. `or {}` protects against it being missing, and the final `""` is the fallback text.
- `Job(external_id=str(item["id"]), ...)` – builds our standard job. `str()` makes the ID text, because Greenhouse sends a number and Lever sends text and we want one type. `item["title"]` uses square brackets because a job without a title or link is broken data and should raise an error.
- `posted_at=item.get("updated_at")` – Greenhouse gives a last-updated time, not a creation date, so for now this is only approximate.
- `return jobs`.

`def fetch_lever(slug):`
- Lever's reply is directly a list, so we loop over `data`.
- `created_ms = item.get("createdAt")` – Lever gives milliseconds since 1970.
- `datetime.fromtimestamp(created_ms / 1000, tz=timezone.utc).isoformat()` – divides by 1000 to get seconds, converts to a UTC date and writes it as standard text like `2026-11-24T10:00:00+00:00`.
- The rest mirrors Greenhouse, using Lever's own field names: `id`, `text` (the title), `categories.location`, `hostedUrl`.

`FETCHERS = {"greenhouse": fetch_greenhouse, "lever": fetch_lever}` – a lookup table from platform name to function.

`def fetch_jobs(ats_type, slug):` – the single entry point the rest of the app calls.
- If the platform isn't in the table, raise a clear error.
- Otherwise call the right function. Adding a new platform later means writing one function and adding one table entry.

---------------------------------------------------------------
## 4. watcher/detector.py
This file is the heart of "tell me when a job is new". It does no network or database work, which makes it easy to test.

`CheckResult` – the answer `compare` returns:
- `to_store` – jobs to save in the database.
- `to_notify` – jobs to alert users about.
- `closed_ids` – IDs of jobs that have disappeared.
- `is_baseline` – True on a company's first-ever check.
- `suspicious_empty` – True if the feed suddenly came back empty.
`field(default_factory=list)` gives each result its own fresh empty list (a Python rule: never share one mutable default).

`def compare(previous_ids, fetched, is_first_check):`
- `previous_ids` – the set of job IDs already saved for this company.
- `fetched` – jobs just downloaded.
- `fetched_ids = {job.external_id for job in fetched}` – a set of the IDs we just downloaded.

Rule 1 – first check:
- `if is_first_check:` return everything as `to_store` but nothing in `to_notify`. Without this, adding a company with 200 open jobs would send 200 notifications at once. We quietly record what exists now and only alert on jobs that appear later.

Rule 2 – empty-feed guard:
- `if not fetched and previous_ids:` – if the company had jobs before and now the feed is empty, it is far more likely the platform glitched than that every job closed at once. We return a flagged result and change nothing, so we don't wrongly mark everything closed.

Rule 3 – the normal case:
- `new_jobs = [job for job in fetched if job.external_id not in previous_ids]` – jobs we haven't seen.
- `closed_ids = previous_ids - fetched_ids` – set subtraction: IDs we had that are no longer in the feed.
- Return the new jobs both to store and to notify, plus the closed IDs.

---------------------------------------------------------------
## 5. tests/test_watcher.py
- `unittest` – Python's built-in test tool. `patch.object(fetchers, "_get_json", return_value=fake)` swaps the network function for fake data during one test.
- `make_job` – builds a quick dummy job.
- Fetcher tests: a Greenhouse reply and a Lever reply are converted correctly, and an unknown platform is rejected.
- Detector tests: first check stores but doesn't notify; a new job is notified; a vanished job is reported closed; an empty feed is flagged and closes nothing.
Run them with:  `python -m unittest discover -s tests -t . -v`

What is NOT here yet: the code that reads and writes the database, the schedule that runs this every 10–15 minutes, and the notification sending. Those are the next steps.

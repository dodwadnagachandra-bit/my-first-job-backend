# Step 3 – More ways to read career pages: line-by-line walkthrough

Changed files: `watcher/fetchers.py`, `watcher/checker.py`, `schema.sql`, `migration_step3.sql`,
`seed_companies.sql`, `check_feed.py`, tests. Step 1 and 2 code is explained in the earlier walkthroughs.

## The idea: one extra setting per company (fetch_filter)
Different sites need different extra information. Qualcomm needs a location ("India"), a notices page needs a
word pattern. So every company row has one optional column, `fetch_filter`, and each reader uses it in its own way.

## watcher/checker.py (one line changed)
`fetched = fetch(company["ats_type"], company["ats_slug"], company.get("fetch_filter"))`
- Passes the company's filter to the reader. `.get("fetch_filter")` returns nothing (None) when the column is empty
  instead of crashing.

## watcher/fetchers.py
New imports
- `import re` – regular expressions, used to match words in link text.
- `from html.parser import HTMLParser` – Python's built-in reader for web page code (HTML).
- `from urllib.parse import urlencode, urljoin` – `urlencode` safely builds the "?name=value&..." part of an address;
  `urljoin` turns a relative link like `/jobs/1` into a full address.

Existing readers: `fetch_greenhouse(slug, fetch_filter=None)` and `fetch_lever(...)` now accept the extra setting
and ignore it. `=None` makes it optional. `fetch_jobs(ats_type, slug, fetch_filter=None)` passes it through.

### fetch_eightfold (this is the one Qualcomm uses)
- `host, domain = slug.split("/")` – the company's slug is two parts joined by a slash:
  `careers.qualcomm.com/qualcomm.com`. The first is the website, the second is the company's name inside the platform.
- `jobs = []`, `start = 0`, `total = None` – the results list, the position to read from, and the total job count
  (not known yet).
- `for _ in range(EIGHTFOLD_MAX_PAGES):` – read page after page, but never more than 40 pages, so a mistake can't
  loop forever. `_` means "I don't need the counter".
- `urlencode({...})` builds the question: `domain=qualcomm.com`, `query=` (empty = all jobs), `location=India`,
  `start=0` (where to begin), `sort_by=timestamp` (newest first).
- `_get_json(f"https://{host}/api/pcsx/search?{query}")` – asks the site for that page. This is the address that
  returned status 200 in your test. `.get("data", {})` takes the "data" section, or an empty one if missing.
- `if total is None: total = data.get("count")` – on the first page, remember the total number of jobs if the
  site reports it.
- `positions = data.get("positions", [])` – the jobs on this page.
- Inside the loop over positions: `posted = item.get("postedTs")` is the posting time in seconds since 1970;
  `datetime.fromtimestamp(posted, tz=timezone.utc).isoformat()` converts it to a readable date. `if posted else None`
  keeps it empty when missing.
- `locations = item.get("locations") or []` then `"; ".join(locations)` – a job can have several locations; join
  them into one text.
- `Job(external_id=str(item["id"]), title=item["name"], ..., url=f"https://{host}/careers/job/{item['id']}")` –
  builds our standard job. The link format `careers.qualcomm.com/careers/job/<id>` matches real Qualcomm job links.
- `start += len(positions)` – move the start position forward by however many jobs we just got.
- `if not positions or (total is not None and start >= total): break` – stop when a page comes back empty, or when
  we've read all the jobs.
- `return jobs`.

### fetch_workday (kept for companies that really use Workday)
- `tenant, server, site = slug.split("/")` – e.g. `acme/wd1/External`.
- `base = f"https://{tenant}.{server}.myworkdayjobs.com"` and `api = f"{base}/wday/cxs/{tenant}/{site}/jobs"` –
  Workday's job-list address.
- Workday wants a POST (a request that carries data), not a plain GET: `_post_json(api, payload)`.
  The payload holds `limit` 20 (page size, the most it allows), `offset` (where to begin) and `searchText` (our filter).
- Total count is read only on the first page (`if total is None`), because Workday often sends it only there.
- Each job's `externalPath` is used as its ID and as the end of its link.
- `offset += 20` and the same stop rules as above (empty page, or all jobs read, or 25 pages).
- Your test showed Qualcomm's Workday site returns `"total":0`, which is why it found nothing.

### fetch_webpage (for pages that just list notices, like government recruitment pages)
- `_LinkCollector(HTMLParser)` is a small reader that walks through a web page's code and remembers every link.
  - `handle_starttag` – when it meets `<a ...>` it stores the link's address (`href`) and starts a text buffer.
  - `handle_data` – while inside a link, it collects the visible words.
  - `handle_endtag` – at `</a>` it joins the words (`" ".join(... .split())` tidies extra spaces) and saves
    (address, text).
- `fetch_webpage(url, fetch_filter)`: downloads the page, feeds it to the collector, then loops over the links.
  - `pattern = re.compile(fetch_filter, re.IGNORECASE)` – turns the filter, such as `recruit|engineer`, into a
    matcher that ignores capital letters. The `|` means "or".
  - Skips empty links, links without text, and `#`, `javascript:` and `mailto:` links.
  - Skips links whose text doesn't match the pattern.
  - `urljoin(url, href)` makes the full address; `seen` removes duplicates.
  - Each remaining link becomes a "job" whose ID is its address. A new link appearing = a new notice.

`FETCHERS` is the lookup table of names to readers: greenhouse, lever, workday, eightfold, webpage.

## SQL files
- `migration_step3.sql`: `alter table companies drop constraint companies_ats_type_check;` removes the old rule
  that only allowed two platform names; `add constraint ... check (ats_type in (...))` adds the new rule with all
  five; `add column fetch_filter text;` adds the new optional column.
- `seed_companies.sql`: inserts Qualcomm as `eightfold`, slug `careers.qualcomm.com/qualcomm.com`, filter `India`.

## check_feed.py
- Reads the platform, slug and optional filter you type after the command (`sys.argv` is the list of words typed),
  runs the matching reader, and prints how many jobs it found plus the first five. It never touches the database.

## Tests
14 tests pass. The new ones check that Eightfold pages through results, builds the right links and dates, sends the
location and start position in the request, that Workday pages correctly, and that the page watcher filters,
resolves and de-duplicates links.

---------------------------------------------------------------
## Update: handling "429 Too Many Requests" (changes in watcher/fetchers.py)
Your first Qualcomm test returned error 429, which is a website's way of saying "slow down". The fixes:
- `import time` – lets the program pause.
- `MAX_ATTEMPTS = 4` – try a request at most 4 times. `PAGE_DELAY_SECONDS = 1.0` – wait one second between pages.
- `HEADERS` now also contains `"Accept": "application/json, text/html;q=0.9"`, which says what kind of reply we
  want. The test script that worked sent this; the checker did not.
- `_retry_after_seconds(response, attempt)`: websites that rate-limit often send a `Retry-After` header saying how
  many seconds to wait. `value.isdigit()` checks it is a number; `min(int(value), 60)` uses it but never waits more
  than 60 seconds. If there is no header, wait `5 * attempt` seconds (5, 10, 15).
- `_request_with_retry(send)`: `send` is a small function that makes one request. The loop runs it up to 4 times.
  If the status is not 429, it checks for other errors (`raise_for_status`) and returns the reply. If it is 429 and
  attempts remain, it sleeps and tries again. After the last attempt it raises the error so we see it.
  `response = None` first just gives the variable a starting value.
- `_get_json`, `_post_json`, `_get_text` now wrap their request in `_request_with_retry`.
  `lambda: requests.get(...)` is a tiny nameless function that packages the request so it can be repeated.
- In the Eightfold and Workday loops, `time.sleep(PAGE_DELAY_SECONDS)` pauses between pages.
- Two new tests: a 429 followed by success works after a wait; four 429s in a row finally raise an error.

---------------------------------------------------------------
## Update: only jobs posted in the last 2 days
Why: most portals stop taking applications quickly, so a short list of fresh jobs is more useful than 400 old ones.

### watcher/fetchers.py
- `from datetime import ..., timedelta, ...` – `timedelta` is a length of time, such as "2 days".
- `DEFAULT_MAX_AGE_DAYS = 2` – the one setting that controls the window. Change it to 1 or 3 and everything follows.
- `parse_posted(posted_at)` – turns the date text into a real date.
  - `if not posted_at: return None` – no date given.
  - `posted_at.replace("Z", "+00:00")` – the letter Z means UTC time; this rewrites it in a form Python understands.
  - `datetime.fromisoformat(...)` reads it. `except ValueError: return None` – if the text is garbage, return nothing instead of crashing.
  - `if parsed.tzinfo is None:` – if the date has no time zone, assume UTC so dates can be compared safely.
- `filter_recent(jobs, max_age_days, now=None)` – keeps only recent jobs.
  - `now = now or datetime.now(timezone.utc)` – use the current time unless a test supplies one.
  - `cutoff = now - timedelta(days=max_age_days)` – the oldest allowed posting time.
  - For each job: `if posted is None or posted >= cutoff:` keep it. Jobs with no usable date are kept, because we can't prove they are old (a new link on a notices page has no date).
- Every reader now accepts `cutoff=None` (the 3rd setting). Only Eightfold uses it.
- In `fetch_eightfold`, after reading a page:
  `stamps = [item.get("postedTs") for item in positions]` lists that page's posting times;
  `if all(s and s < cutoff.timestamp() for s in stamps): break` stops paging when EVERY job on the page is older than
  the cutoff. Because the list is newest-first, nothing after that page can be recent. This cuts Qualcomm from about
  40 requests to usually 1 to 3. Requiring the whole page (not one job) to be old protects us if the sort order isn't perfect.
- `_workday_posted_at(text)` – Workday gives words, not dates: "Posted Today", "Posted Yesterday", "Posted 3 Days Ago".
  `re.search(r"(\d+)\+?\s*days?", lowered)` pulls out the number, and we subtract that many days from today's midnight.
  Anything else returns None.
- `fetch_jobs(..., cutoff=None)` passes the cutoff on.

### watcher/detector.py
- `compare(..., allow_empty=False)` – the "empty feed is suspicious" rule now only applies when `allow_empty` is False.
  With a 2-day window an empty list of recent jobs is normal (they aged out), so the checker sets it to True when the
  company's raw feed was not empty.

### watcher/checker.py
- `now = now or datetime.now(timezone.utc)` and `cutoff = now - timedelta(days=max_age_days)` – work out the window.
- `raw = fetch(..., cutoff)` – everything the reader brought back. `fetched = filter_recent(raw, max_age_days, now)` –
  only recent jobs.
- `compare(previous_ids, fetched, is_first_check, allow_empty=bool(raw))` – `bool(raw)` is True when the feed had any
  jobs at all, so a feed with only old jobs is treated as healthy, while a completely empty feed is still treated as a glitch.
- Effects: only recent jobs are saved; a job that ages past 2 days disappears from the open list (it counts as "closed"
  on the next check); an old job that suddenly appears in the list is ignored, so no false alerts.
- `run_all` also accepts `max_age_days` and `now` and passes them on.

### check_feed.py
- A 4th optional word sets the number of days: `python check_feed.py eightfold careers.qualcomm.com/qualcomm.com India 2`.
- It prints how many jobs were read and how many were within the window, then the first five recent ones.

### Tests (22 pass)
New: old/undated/garbled dates are handled; Eightfold stops when a whole page is old; Workday "Posted ..." text becomes a
date; old jobs age out and are marked closed without raising the empty-feed warning; an old job that newly appears
gives no alert; a truly empty feed is still flagged.

### Limits to know
- Qualcomm's dates are whole days (midnight UTC), so in practice you will see today's and yesterday's jobs.
- Lever dates are exact. Greenhouse only gives an "updated" time, which can change when a recruiter edits an old job,
  so its 2-day filter is approximate. Notice-page links have no date, so they stay until the link disappears.

---------------------------------------------------------------
## Update: choosing the number of days in your .env file
- `watcher/config.py`: `int(os.environ.get("MAX_AGE_DAYS", "2"))` reads the setting `MAX_AGE_DAYS` from your `.env`
  file. If it is missing, it uses "2" (the text default). `int(...)` turns the text into a number. `load_settings` now
  returns three things: the project address, the secret key, and the number of days.
- `run_once.py`: `url, key, max_age_days = load_settings()` receives all three, and
  `run_all(repo, max_age_days=max_age_days)` passes the days on. It also prints "Looking at jobs posted in the last N days"
  so you can see which window was used.
- `.env.example` has a new line `MAX_AGE_DAYS=2`.
- Two new tests check the default of 2, the override to 7, and the clear error when a key is missing.

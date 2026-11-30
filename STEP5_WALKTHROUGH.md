# Step 5: probing 100 career pages (line by line)

## career_links.csv
A plain table with three columns: `name`, `group`, `url`. It is the 100 companies from your
India_Company_Career_Links_2026.pdf, with repeated names removed (Ather, Ola, Tonbo, ideaForge,
eInfochips appeared twice) and "https://" added to every link.

## probe_careers.py

| Lines | What they do |
|---|---|
| `import csv, re, sys` | `csv` reads the company table, `re` searches text with patterns, `sys` lets us return an exit code. |
| `from concurrent.futures import ThreadPoolExecutor` | Lets us open several pages at the same time instead of one after another. |
| `import requests` | The library that downloads web pages. |
| `TIMEOUT_SECONDS = 20` | Give up on one page after 20 seconds, so one slow site cannot freeze the run. |
| `WORKERS = 8` | Open 8 pages at once. Enough to be quick, few enough to stay polite. |
| `HEADERS = {...}` | Pretend to be an ordinary Chrome browser. Many corporate sites block unknown programs. |
| `SIGNATURES = [...]` | The fingerprint list. Each entry is a system name plus a pattern. For example a Workday site always contains an address like `intel.wd1.myworkdayjobs.com/External`. The part in brackets `( )` is saved as the "hint" (the company's slug). |
| `COMPILED = [...]` | Turns each pattern into a ready-to-use search object once, so it is not rebuilt for every company. |
| `def detect(text)` | Goes through the fingerprints in order and returns the first system whose pattern appears in the text, plus its hint. Returns `unknown` if none match. |
| `def probe(row)` | Handles one company. |
| `requests.get(url, ..., allow_redirects=True)` | Downloads the page and follows redirects (many `careers` links forward to another host). |
| `trail = ...` | Collects the addresses the page redirected through, because the hiring system's address is often only visible there. |
| `haystack = f"{response.url} {trail} {response.text}"` | One big piece of text to search: final address, redirect trail and the page's own HTML. |
| `except requests.RequestException` | If the site is down, blocks us, or times out, record `unreachable` instead of crashing. |
| `def main()` | Reads the CSV, runs `probe` over all rows in parallel with `pool.map`, writes `probe_results.csv`, then prints one line per company and a count per system. |

Limit: some sites build their job list with JavaScript after the page loads, so the system
name may not appear in the HTML. Those show as `unknown`; we then check them by hand.

## .github/workflows/probe-careers.yml
* `on: workflow_dispatch` runs only when you click Run workflow. It never runs on a schedule.
* `permissions: contents: write` lets the job save the results file into the repo.
* The steps are the same as the checker (get code, Python, install libraries), then
  `python probe_careers.py`, then commit and push `probe_results.csv` as the GitHub bot.

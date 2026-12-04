"""Try every company in data/candidates.csv with the real readers and write data/test_results.csv.

Run on GitHub (workflow 'Test new companies'). Read-only: it never touches the database.
"""
import csv
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

from watcher.fetchers import BROWSER_HEADERS, fetch_jobs, filter_recent

# The data folder sits next to the code folder, so this works from any current folder.
DATA_DIR = Path(__file__).resolve().parent.parent / "data"


def save_page_snippet(row):
    """When a reader finds nothing, keep the start of the page so we can see why."""
    url = f"https://{row['slug']}/jobs/search?ss=1&in_iframe=1"
    try:
        page = requests.get(url, headers=BROWSER_HEADERS, timeout=20)
        body = f"{page.status_code} {page.url}\n{page.text[:3000]}"
    except requests.RequestException as error:
        body = f"could not fetch: {error}"
    with open(DATA_DIR / "debug_pages.txt", "a", encoding="utf-8") as handle:
        handle.write(f"===== {row['name']} =====\n{body}\n\n")


def test_one(row):
    now = datetime.now(timezone.utc)
    result = {
        "name": row["name"], "ats_type": row["ats_type"], "slug": row["slug"], "filter": row["filter"],
        "status": "ok", "read": 0, "last_2_days": 0, "last_7_days": 0, "sample": "", "error": "",
    }
    try:
        jobs = fetch_jobs(row["ats_type"], row["slug"], row["filter"] or None, now - timedelta(days=7))
        result["read"] = len(jobs)
        result["last_2_days"] = len(filter_recent(jobs, 2, now))
        recent = filter_recent(jobs, 7, now)
        result["last_7_days"] = len(recent)
        if jobs:
            first = (recent or jobs)[0]
            result["sample"] = f"{first.title} | {first.location} | {first.url}"
        else:
            result["status"] = "zero-jobs"
            save_page_snippet(row)
    except Exception as error:  # report every failure instead of stopping the whole test
        result["status"] = "error"
        result["error"] = f"{type(error).__name__}: {str(error)[:150]}"
    return result


def main():
    with open(DATA_DIR / "candidates.csv", newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    results = []
    for row in rows:
        result = test_one(row)
        results.append(result)
        print(f'{result["name"]:<24} {result["status"]:<10} read={result["read"]:<4} '
              f'2d={result["last_2_days"]:<3} 7d={result["last_7_days"]:<3} {result["error"] or result["sample"]}')
    fields = list(results[0].keys())
    with open(DATA_DIR / "test_results.csv", "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(results)


if __name__ == "__main__":
    main()

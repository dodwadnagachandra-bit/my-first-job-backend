# Measures whether Workday answers this machine (e.g. a GitHub runner or a cloud server) or blocks it with 429.
# Sends ONE plain request per company to the same Workday job search the watcher uses (first page only, no
# retries, no job pages), waits a gap between companies, and prints status, jobs on page 1, response time and
# Retry-After. Never touches the database. Needs only the `requests` library. Exits 0 even when blocked (it is a measurement);
# only wrong arguments give a non-zero exit.
#
# Usage:  python code/test_workday_access.py [--gap 60] [--slugs "visa/wd5/Visa,intel/wd1/External"] [--search India]
import argparse
import os
import re
import sys
import time

import requests

# Different Workday hosts (wd1, wd3, wd5, wd12), all companies the watcher already follows.
DEFAULT_SLUGS = [
    "intel/wd1/External",
    "novartis/wd3/Novartis_Careers",
    "visa/wd5/Visa",
    "salesforce/wd12/External_Career_Site",
]
DEFAULT_GAP_SECONDS = 60
MAX_GAP_SECONDS = 900
MAX_SLUGS = 20
MAX_TOTAL_GAP_SECONDS = 25 * 60  # the workflow stops after 30 minutes
# tenant / wdN / site. Real slugs use letters, digits, '-' and '_' only (e.g. 'pg/wd5/1000',
# 'philips/wd3/jobs-and-careers', 'zebra/wd501/Zebra_careers').
SLUG_PATTERN = re.compile(r"[A-Za-z0-9-]+/wd\d{1,3}/[A-Za-z0-9_-]+")
TIMEOUT_SECONDS = 20
PAGE_SIZE = 20
IP_URL = "https://api.ipify.org"

# Same browser-like headers as the watcher's Workday reader (watcher/fetchers.py).
BROWSER_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    ),
    "Accept": "application/json",
    "Accept-Language": "en-US,en;q=0.9",
}


def parse_slugs(text):
    """'a/wd1/X, b/wd3/Y' -> ['a/wd1/X', 'b/wd3/Y']. Empty text gives the default list.

    Raises ValueError for a slug that is not tenant/server/site.
    """
    slugs = [part.strip() for part in (text or "").replace("\n", ",").split(",") if part.strip()]
    if not slugs:
        return list(DEFAULT_SLUGS)
    if len(slugs) > MAX_SLUGS:
        raise ValueError(f"at most {MAX_SLUGS} slugs per run, got {len(slugs)}")
    for slug in slugs:
        # Strict pattern, so the request can only go to https://{tenant}.wdN.myworkdayjobs.com
        # (no dots, '?', '#', spaces or extra '/' that could change the host or the path).
        if not SLUG_PATTERN.fullmatch(slug):
            raise ValueError(f"not a Workday slug (tenant/wdN/Site): {slug!r}")
    return slugs


def check_run_length(slug_count, gap):
    """Total waiting time in seconds; ValueError if it would not fit in the workflow's 30-minute timeout."""
    waiting = max(slug_count - 1, 0) * gap
    if waiting > MAX_TOTAL_GAP_SECONDS:
        raise ValueError(f"{slug_count} companies x {gap:g} s gap = {waiting:g} s of waiting, "
                         f"more than {MAX_TOTAL_GAP_SECONDS // 60} minutes; use fewer slugs or a shorter gap")
    return waiting


def workday_request(slug, search_text):
    """Return (url, payload, headers) for page 1 of the job search, exactly as the watcher builds it."""
    tenant, server, site = slug.split("/")
    base = f"https://{tenant}.{server}.myworkdayjobs.com"
    url = f"{base}/wday/cxs/{tenant}/{site}/jobs"
    payload = {"appliedFacets": {}, "limit": PAGE_SIZE, "offset": 0, "searchText": search_text}
    headers = {**BROWSER_HEADERS, "Origin": base, "Referer": f"{base}/{site}"}
    return url, payload, headers


def classify(status):
    """Group an HTTP status (or None for a network error) for the summary."""
    if status is None:
        return "error"
    if status == 200:
        return "OK"
    if status == 429:
        return "429"
    return "other"


def check_one(slug, search_text, post=requests.post, clock=time.monotonic):
    """Send one request (no retries) and return a result dict; never raises for network or JSON problems."""
    url, payload, headers = workday_request(slug, search_text)
    result = {"slug": slug, "status": None, "jobs": None, "total": None, "seconds": None,
              "retry_after": None, "error": None}
    started = clock()
    try:
        response = post(url, json=payload, headers=headers, timeout=TIMEOUT_SECONDS)
    except requests.RequestException as error:
        result["seconds"] = clock() - started
        result["error"] = f"{type(error).__name__}: {error}"[:200]
        return result
    result["seconds"] = clock() - started
    result["status"] = response.status_code
    result["retry_after"] = response.headers.get("Retry-After")
    if response.status_code == 200:
        try:
            data = response.json()
            result["jobs"] = len(data.get("jobPostings") or [])
            result["total"] = data.get("total")
        except (ValueError, AttributeError):
            result["error"] = "answer was not Workday JSON"
    return result


def format_result(result):
    """One readable line per company."""
    parts = [result["slug"], f"status={result['status'] if result['status'] is not None else 'none'}"]
    if result["jobs"] is not None:
        parts.append(f"jobs_on_page1={result['jobs']}")
    if result["total"] is not None:
        parts.append(f"total={result['total']}")
    if result["seconds"] is not None:
        parts.append(f"time={result['seconds']:.2f}s")
    if result["retry_after"]:
        parts.append(f"retry_after={result['retry_after']}")
    if result["error"]:
        parts.append(f"error={result['error']}")
    return " | ".join(parts)


def summarize(results):
    """'Workday from this machine: OK 3/4, 429 1/4' (+ other / error counts when there are any)."""
    count = len(results)
    groups = {"OK": 0, "429": 0, "other": 0, "error": 0}
    for result in results:
        # A 200 whose body was not Workday JSON is not a real OK.
        group = classify(result["status"])
        if group == "OK" and result["error"]:
            group = "other"
        groups[group] += 1
    parts = [f"OK {groups['OK']}/{count}", f"429 {groups['429']}/{count}"]
    for name in ("other", "error"):
        if groups[name]:
            parts.append(f"{name} {groups[name]}/{count}")
    return "Workday from this machine: " + ", ".join(parts)


def public_ip(get=requests.get):
    """This machine's public IP as seen from the internet, or 'unknown'."""
    try:
        response = get(IP_URL, timeout=10)
        response.raise_for_status()
        return response.text.strip()[:64] or "unknown"
    except requests.RequestException:
        return "unknown"


def gap_seconds(text):
    """argparse type: a number of seconds between 0 and MAX_GAP_SECONDS."""
    try:
        value = float(text)
    except (TypeError, ValueError):
        raise argparse.ArgumentTypeError(f"gap must be a number of seconds, got {text!r}")
    if not 0 <= value <= MAX_GAP_SECONDS:
        raise argparse.ArgumentTypeError(f"gap must be between 0 and {MAX_GAP_SECONDS} seconds")
    return value


def main(argv=None, sleep=time.sleep):
    parser = argparse.ArgumentParser(description="One slow request per Workday company; prints 200/429 per company.")
    parser.add_argument("--gap", type=gap_seconds, default=DEFAULT_GAP_SECONDS,
                        help=f"seconds to wait between companies (default {DEFAULT_GAP_SECONDS})")
    parser.add_argument("--slugs", default="", help="comma-separated tenant/wdN/Site list (default: 4 companies)")
    parser.add_argument("--search", default="India", help="Workday search text (default India, like the watcher)")
    args = parser.parse_args(argv)
    try:
        slugs = parse_slugs(args.slugs)
    except ValueError as error:
        print(f"Bad --slugs: {error}")
        return 2  # a wrong input, not a measurement
    try:
        waiting = check_run_length(len(slugs), args.gap)
    except ValueError as error:
        print(f"Run too long: {error}")
        return 2

    if os.environ.get("RUNNER_NAME"):  # set on GitHub Actions runners
        print(f"Runner: {os.environ['RUNNER_NAME']}")
    print(f"Public IP of this machine: {public_ip()}")
    print(f"Checking {len(slugs)} Workday companies, {args.gap:g} s apart, search text {args.search!r}")
    # Each request may also take up to TIMEOUT_SECONDS.
    print(f"Expected run time: about {waiting / 60:.1f} min of waiting "
          f"(at most {(waiting + len(slugs) * TIMEOUT_SECONDS) / 60:.1f} min)", flush=True)
    results = []
    for index, slug in enumerate(slugs):
        if index:
            sleep(args.gap)
        result = check_one(slug, args.search)
        results.append(result)
        print(format_result(result), flush=True)
    print(summarize(results))
    return 0


if __name__ == "__main__":
    sys.exit(main())

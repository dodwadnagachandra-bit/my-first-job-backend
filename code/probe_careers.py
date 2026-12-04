"""Probe every career page in data/career_links.csv and guess which hiring system it uses.

Run on GitHub (workflow 'Probe career pages') because GitHub's servers can reach company sites.
Output: data/probe_results.csv  (one row per company) and a summary printed to the log.
"""
import csv
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import requests

# The data folder sits next to the code folder, so this works from any current folder.
DATA_DIR = Path(__file__).resolve().parent.parent / "data"
TIMEOUT_SECONDS = 20
WORKERS = 8
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml",
    "Accept-Language": "en-IN,en;q=0.9",
}

# (system name, regular expression). The first group in the regex, if any, is the "hint".
# Order matters: the first system that matches wins.
SIGNATURES = [
    ("workday", r"([a-z0-9-]+\.wd\d+\.myworkdayjobs\.com/(?:[a-z]{2}-[A-Z]{2}/)?[A-Za-z0-9_-]+)"),
    ("greenhouse", r"(?:boards|job-boards)\.greenhouse\.io/([a-z0-9_-]+)"),
    ("lever", r"jobs\.lever\.co/([a-z0-9_-]+)"),
    ("eightfold", r"([a-z0-9-]+\.eightfold\.ai)"),
    ("smartrecruiters", r"smartrecruiters\.com/([A-Za-z0-9_-]+)"),
    ("ashby", r"jobs\.ashbyhq\.com/([a-z0-9_-]+)"),
    ("workable", r"apply\.workable\.com/([a-z0-9_-]+)"),
    ("jobvite", r"jobs\.jobvite\.com/([a-z0-9_-]+)"),
    ("icims", r"([a-z0-9-]+\.icims\.com)"),
    ("oracle-cloud", r"([a-z0-9-]+\.fa\.[a-z0-9]+\.oraclecloud\.com(?:/hcmUI/CandidateExperience/[a-z]{2}/sites/[A-Za-z0-9_]+)?)"),
    ("successfactors", r"((?:career|jobs)[a-z0-9-]*\.successfactors\.(?:com|eu))"),
    ("taleo", r"([a-z0-9-]+\.taleo\.net)"),
    ("phenom", r"(phenompeople|phenom\.com)"),
    ("zoho-recruit", r"(zohorecruit\.[a-z]+|zrecruit\.[a-z]+)"),
    ("darwinbox", r"([a-z0-9-]+\.darwinbox\.in)"),
    ("freshteam", r"([a-z0-9-]+\.freshteam\.com)"),
    ("keka", r"([a-z0-9-]+\.keka\.com)"),
    ("recruitee", r"([a-z0-9-]+\.recruitee\.com)"),
    ("bamboohr", r"([a-z0-9-]+\.bamboohr\.com)"),
]
COMPILED = [(name, re.compile(rx)) for name, rx in SIGNATURES]


def detect(text):
    """Return (system, hint) for the first signature found in the page text."""
    for name, rx in COMPILED:
        match = rx.search(text)
        if match:
            return name, match.group(1)
    return "unknown", ""


def probe(row):
    name, group, url = row["name"], row["group"], row["url"]
    try:
        response = requests.get(url, headers=HEADERS, timeout=TIMEOUT_SECONDS, allow_redirects=True)
        # Search the final address, the redirect trail and the page itself.
        trail = " ".join(r.headers.get("Location", "") for r in response.history)
        haystack = f"{response.url} {trail} {response.text}"
        system, hint = detect(haystack)
        return {
            "name": name, "group": group, "url": url,
            "http_status": response.status_code, "final_url": response.url,
            "system": system, "hint": hint,
        }
    except requests.RequestException as error:
        return {
            "name": name, "group": group, "url": url,
            "http_status": "error", "final_url": "",
            "system": "unreachable", "hint": type(error).__name__,
        }


def main():
    with open(DATA_DIR / "career_links.csv", newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))

    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        results = list(pool.map(probe, rows))

    fields = ["name", "group", "url", "http_status", "final_url", "system", "hint"]
    with open(DATA_DIR / "probe_results.csv", "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(results)

    counts = {}
    for result in results:
        counts[result["system"]] = counts.get(result["system"], 0) + 1
        print(f'{result["name"]:<40} {result["http_status"]!s:<6} {result["system"]:<16} {result["hint"]}')
    print()
    print("Summary:", ", ".join(f"{k}={v}" for k, v in sorted(counts.items())))
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""Show the raw reply of a Workday site, so we can see what an entry really looks like.

Usage: python debug_workday_raw.py accenture/wd103/AccentureCareers India
"""
import json
import sys

import requests

from watcher.fetchers import BROWSER_HEADERS

slug = sys.argv[1]
search = sys.argv[2] if len(sys.argv) > 2 else ""
tenant, server, site = slug.split("/")
base = f"https://{tenant}.{server}.myworkdayjobs.com"
headers = {**BROWSER_HEADERS, "Origin": base, "Referer": f"{base}/{site}"}
payload = {"appliedFacets": {}, "limit": 5, "offset": 0, "searchText": search}
reply = requests.post(f"{base}/wday/cxs/{tenant}/{site}/jobs", json=payload, headers=headers, timeout=20)
print("status:", reply.status_code)
data = reply.json()
print("top-level keys:", list(data.keys()), "| total:", data.get("total"))
for number, item in enumerate(data.get("jobPostings", [])[:3], start=1):
    print(f"--- posting {number}")
    print(json.dumps(item, indent=2)[:600])

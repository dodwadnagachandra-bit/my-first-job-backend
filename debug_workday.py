import requests

HEADERS = {"User-Agent": "MyFirstJobBot/0.1 (contact: you@example.com)"}
TENANT, SITE = "qualcomm", "External"

for server in ("wd12", "wd5"):
    for search in ("India", ""):
        url = f"https://{TENANT}.{server}.myworkdayjobs.com/wday/cxs/{TENANT}/{SITE}/jobs"
        payload = {"appliedFacets": {}, "limit": 20, "offset": 0, "searchText": search}
        print(f"--- server={server} searchText={search!r}")
        try:
            r = requests.post(url, json=payload, headers=HEADERS, timeout=20)
            print("status:", r.status_code)
            print("reply starts:", r.text[:300].replace("\n", " "))
        except Exception as e:
            print("error:", type(e).__name__, str(e)[:200])

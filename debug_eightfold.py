import requests

HEADERS = {"User-Agent": "MyFirstJobBot/0.1 (contact: you@example.com)", "Accept": "application/json"}

URLS = [
    "https://careers.qualcomm.com/api/pcsx/search?domain=qualcomm.com&query=&location=India&start=0&sort_by=timestamp",
    "https://qualcomm.eightfold.ai/api/apply/v2/jobs?domain=qualcomm.com&start=0&num=10",
]

for url in URLS:
    print("---", url)
    try:
        r = requests.get(url, headers=HEADERS, timeout=20)
        print("status:", r.status_code)
        print("reply starts:", r.text[:400].replace("\n", " "))
    except Exception as e:
        print("error:", type(e).__name__, str(e)[:200])

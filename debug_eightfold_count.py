import requests

HEADERS = {"User-Agent": "MyFirstJobBot/0.1 (contact: you@example.com)", "Accept": "application/json"}
URL = "https://careers.qualcomm.com/api/pcsx/search?domain=qualcomm.com&query=&location=India&start=0&sort_by=timestamp"

r = requests.get(URL, headers=HEADERS, timeout=20)
data = r.json().get("data", {})
print("status:", r.status_code)
print("keys in data:", list(data.keys()))
print("count (total jobs the site reports):", data.get("count"))
print("jobs on this first page:", len(data.get("positions", [])))

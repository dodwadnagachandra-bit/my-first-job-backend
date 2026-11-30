import re
import time
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from urllib.parse import urlencode, urljoin

import requests

from .models import Job

TIMEOUT_SECONDS = 15
DEFAULT_MAX_AGE_DAYS = 2
MAX_ATTEMPTS = 4
PAGE_DELAY_SECONDS = 1.0
HEADERS = {
    "User-Agent": "MyFirstJobBot/0.1 (contact: you@example.com)",
    "Accept": "application/json, text/html;q=0.9",
}


def _retry_after_seconds(response, attempt):
    value = response.headers.get("Retry-After", "")
    if value.isdigit():
        return min(int(value), 60)
    return 5 * attempt


def _request_with_retry(send):
    """Call send(); if the site says 'too many requests' (429), wait and try again."""
    response = None
    for attempt in range(1, MAX_ATTEMPTS + 1):
        response = send()
        if response.status_code != 429:
            response.raise_for_status()
            return response
        if attempt < MAX_ATTEMPTS:
            time.sleep(_retry_after_seconds(response, attempt))
    response.raise_for_status()
    return response


def _get_json(url):
    response = _request_with_retry(lambda: requests.get(url, headers=HEADERS, timeout=TIMEOUT_SECONDS))
    return response.json()


BROWSER_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    ),
    "Accept": "application/json",
    "Accept-Language": "en-US,en;q=0.9",
}


def _post_json(url, payload, headers=None):
    response = _request_with_retry(
        lambda: requests.post(url, json=payload, headers=headers or HEADERS, timeout=TIMEOUT_SECONDS)
    )
    return response.json()


def _get_text(url):
    response = _request_with_retry(lambda: requests.get(url, headers=HEADERS, timeout=TIMEOUT_SECONDS))
    return response.text


def parse_posted(posted_at):
    """Turn a posting date (text) into a datetime, or None if missing or unreadable."""
    if not posted_at:
        return None
    try:
        parsed = datetime.fromisoformat(posted_at.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def filter_recent(jobs, max_age_days, now=None):
    """Keep jobs posted within the last max_age_days. Jobs with no usable date are kept."""
    now = now or datetime.now(timezone.utc)
    cutoff = now - timedelta(days=max_age_days)
    kept = []
    for job in jobs:
        posted = parse_posted(job.posted_at)
        if posted is None or posted >= cutoff:
            kept.append(job)
    return kept


def fetch_greenhouse(slug, fetch_filter=None, cutoff=None):
    data = _get_json(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs")
    jobs = []
    for item in data.get("jobs", []):
        location = (item.get("location") or {}).get("name", "")
        jobs.append(
            Job(
                external_id=str(item["id"]),
                title=item["title"],
                location=location,
                url=item["absolute_url"],
                posted_at=item.get("updated_at"),
            )
        )
    return jobs


def fetch_lever(slug, fetch_filter=None, cutoff=None):
    data = _get_json(f"https://api.lever.co/v0/postings/{slug}?mode=json")
    jobs = []
    for item in data:
        created_ms = item.get("createdAt")
        posted_at = None
        if created_ms:
            posted_at = datetime.fromtimestamp(created_ms / 1000, tz=timezone.utc).isoformat()
        location = (item.get("categories") or {}).get("location", "")
        jobs.append(
            Job(
                external_id=item["id"],
                title=item["text"],
                location=location,
                url=item["hostedUrl"],
                posted_at=posted_at,
            )
        )
    return jobs


WORKDAY_PAGE_SIZE = 20
WORKDAY_MAX_PAGES = 25


def _workday_posted_at(text):
    """Workday gives 'Posted Today', 'Posted Yesterday', 'Posted 3 Days Ago', 'Posted 30+ Days Ago'."""
    if not text:
        return None
    lowered = text.lower()
    today = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    if "today" in lowered:
        return today.isoformat()
    if "yesterday" in lowered:
        return (today - timedelta(days=1)).isoformat()
    match = re.search(r"(\d+)\+?\s*days?", lowered)
    if match:
        return (today - timedelta(days=int(match.group(1)))).isoformat()
    return None


def fetch_workday(slug, fetch_filter=None, cutoff=None):
    """slug looks like 'qualcomm/wd12/External' = tenant/server/site."""
    tenant, server, site = slug.split("/")
    base = f"https://{tenant}.{server}.myworkdayjobs.com"
    api = f"{base}/wday/cxs/{tenant}/{site}/jobs"
    headers = {**BROWSER_HEADERS, "Origin": base, "Referer": f"{base}/{site}"}
    jobs = []
    offset = 0
    total = None
    for _ in range(WORKDAY_MAX_PAGES):
        payload = {
            "appliedFacets": {},
            "limit": WORKDAY_PAGE_SIZE,
            "offset": offset,
            "searchText": fetch_filter or "",
        }
        data = _post_json(api, payload, headers=headers)
        if total is None:
            total = data.get("total", 0)
        postings = data.get("jobPostings", [])
        for item in postings:
            path = item.get("externalPath")
            if not path:
                continue  # some entries (headers, featured items) have no job link; skip them
            jobs.append(
                Job(
                    external_id=path,
                    title=item.get("title", ""),
                    location=item.get("locationsText", ""),
                    url=f"{base}/{site}{path}",
                    posted_at=_workday_posted_at(item.get("postedOn")),
                )
            )
        offset += WORKDAY_PAGE_SIZE
        if not postings or offset >= total:
            break
        time.sleep(PAGE_DELAY_SECONDS)
    return jobs


EIGHTFOLD_MAX_PAGES = 40


def fetch_eightfold(slug, fetch_filter=None, cutoff=None):
    """slug looks like 'careers.qualcomm.com/qualcomm.com' = website/domain. fetch_filter = location."""
    host, domain = slug.split("/")
    jobs = []
    start = 0
    total = None
    for _ in range(EIGHTFOLD_MAX_PAGES):
        query = urlencode(
            {
                "domain": domain,
                "query": "",
                "location": fetch_filter or "",
                "start": start,
                "sort_by": "timestamp",
            }
        )
        data = _get_json(f"https://{host}/api/pcsx/search?{query}").get("data", {})
        if total is None:
            total = data.get("count")
        positions = data.get("positions", [])
        for item in positions:
            posted = item.get("postedTs")
            posted_at = datetime.fromtimestamp(posted, tz=timezone.utc).isoformat() if posted else None
            locations = item.get("locations") or []
            jobs.append(
                Job(
                    external_id=str(item["id"]),
                    title=item["name"],
                    location="; ".join(locations),
                    url=f"https://{host}/careers/job/{item['id']}",
                    posted_at=posted_at,
                )
            )
        start += len(positions)
        if not positions or (total is not None and start >= total):
            break
        if cutoff is not None:
            stamps = [item.get("postedTs") for item in positions]
            if all(s and s < cutoff.timestamp() for s in stamps):
                break
        time.sleep(PAGE_DELAY_SECONDS)
    return jobs


class _LinkCollector(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links = []
        self._href = None
        self._text = []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self._href = dict(attrs).get("href")
            self._text = []

    def handle_data(self, data):
        if self._href is not None:
            self._text.append(data)

    def handle_endtag(self, tag):
        if tag == "a" and self._href is not None:
            text = " ".join("".join(self._text).split())
            self.links.append((self._href, text))
            self._href = None


def fetch_webpage(url, fetch_filter=None, cutoff=None):
    """Treat every link on a notices page as an 'opening'. fetch_filter is a regex on the link text."""
    collector = _LinkCollector()
    collector.feed(_get_text(url))
    pattern = re.compile(fetch_filter, re.IGNORECASE) if fetch_filter else None
    seen = set()
    jobs = []
    for href, text in collector.links:
        if not href or not text or href.startswith(("#", "javascript:", "mailto:")):
            continue
        if pattern and not pattern.search(text):
            continue
        absolute = urljoin(url, href)
        if absolute in seen:
            continue
        seen.add(absolute)
        jobs.append(Job(external_id=absolute, title=text, location="", url=absolute))
    return jobs


SMARTRECRUITERS_PAGE_SIZE = 100
SMARTRECRUITERS_MAX_PAGES = 10


def fetch_smartrecruiters(slug, fetch_filter=None, cutoff=None):
    """slug is the company id, e.g. 'RenesasElectronics'. fetch_filter is a 2-letter country code, e.g. 'in'."""
    jobs = []
    offset = 0
    for _ in range(SMARTRECRUITERS_MAX_PAGES):
        params = {"limit": SMARTRECRUITERS_PAGE_SIZE, "offset": offset}
        if fetch_filter:
            params["country"] = fetch_filter.lower()
        data = _get_json(f"https://api.smartrecruiters.com/v1/companies/{slug}/postings?{urlencode(params)}")
        items = data.get("content", [])
        for item in items:
            place = item.get("location") or {}
            parts = [place.get("city"), place.get("region"), (place.get("country") or "").upper()]
            jobs.append(
                Job(
                    external_id=str(item["id"]),
                    title=item["name"],
                    location=", ".join(part for part in parts if part),
                    url=f"https://jobs.smartrecruiters.com/{slug}/{item['id']}",
                    posted_at=item.get("releasedDate"),
                )
            )
        offset += len(items)
        if not items or offset >= data.get("totalFound", 0):
            break
        time.sleep(PAGE_DELAY_SECONDS)
    return jobs


ORACLE_PAGE_SIZE = 25
ORACLE_MAX_PAGES = 40


def fetch_oraclecloud(slug, fetch_filter=None, cutoff=None):
    """slug looks like 'edbz.fa.us2.oraclecloud.com/CX' = host/site. fetch_filter = text the location must contain."""
    host, site = slug.split("/")
    api = f"https://{host}/hcmRestApi/resources/latest/recruitingCEJobRequisitions"
    jobs = []
    offset = 0
    for _ in range(ORACLE_MAX_PAGES):
        finder = f"findReqs;siteNumber={site},limit={ORACLE_PAGE_SIZE},offset={offset},sortBy=POSTING_DATES_DESC"
        query = urlencode({"onlyData": "true", "expand": "requisitionList.secondaryLocations", "finder": finder})
        data = _get_json(f"{api}?{query}")
        block = (data.get("items") or [{}])[0]
        requisitions = block.get("requisitionList", [])
        total = block.get("TotalJobsCount", 0)
        for item in requisitions:
            location = item.get("PrimaryLocation") or ""
            if fetch_filter and fetch_filter.lower() not in location.lower():
                continue
            jobs.append(
                Job(
                    external_id=str(item["Id"]),
                    title=item["Title"],
                    location=location,
                    url=f"https://{host}/hcmUI/CandidateExperience/en/sites/{site}/job/{item['Id']}",
                    posted_at=item.get("PostedDate"),
                )
            )
        offset += len(requisitions)
        if not requisitions or offset >= total:
            break
        if cutoff is not None:
            dates = [parse_posted(item.get("PostedDate")) for item in requisitions]
            if all(d is not None and d < cutoff for d in dates):
                break
        time.sleep(PAGE_DELAY_SECONDS)
    return jobs


ICIMS_MAX_PAGES = 10


def fetch_icims(slug, fetch_filter=None, cutoff=None):
    """slug is the portal host, e.g. 'earlycareers-arm.icims.com'. fetch_filter is a regex on the job title.

    iCIMS lists show no posting date, so these jobs have none; new ones are spotted by comparison.
    """
    pattern = re.compile(fetch_filter, re.IGNORECASE) if fetch_filter else None
    found = {}
    for page in range(ICIMS_MAX_PAGES):
        url = f"https://{slug}/jobs/search?ss=1&in_iframe=1&pr={page}"
        collector = _LinkCollector()
        collector.feed(_get_text(url))
        before = len(found)
        for href, text in collector.links:
            match = re.search(r"/jobs/(\d+)/", href or "")
            if not match or not text:
                continue
            job_id = match.group(1)
            if job_id in found or (pattern and not pattern.search(text)):
                continue
            found[job_id] = Job(
                external_id=job_id,
                title=text,
                location="",
                url=f"https://{slug}/jobs/{job_id}/job",
            )
        if len(found) == before:
            break
        time.sleep(PAGE_DELAY_SECONDS)
    return list(found.values())


FETCHERS = {
    "greenhouse": fetch_greenhouse,
    "lever": fetch_lever,
    "workday": fetch_workday,
    "eightfold": fetch_eightfold,
    "smartrecruiters": fetch_smartrecruiters,
    "oraclecloud": fetch_oraclecloud,
    "icims": fetch_icims,
    "webpage": fetch_webpage,
}


def fetch_jobs(ats_type, slug, fetch_filter=None, cutoff=None):
    if ats_type not in FETCHERS:
        raise ValueError(f"Unsupported ATS type: {ats_type}")
    return FETCHERS[ats_type](slug, fetch_filter, cutoff)

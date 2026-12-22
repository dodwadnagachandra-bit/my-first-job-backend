import json
import logging
import re
import time
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from html import unescape
from html.parser import HTMLParser
from xml.etree import ElementTree
from urllib.parse import unquote, urlencode, urljoin, urlsplit

import requests

from .models import Job
from .psu import fetch_psu

log = logging.getLogger("watcher")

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


def _get_json(url, headers=None):
    response = _request_with_retry(lambda: requests.get(url, headers=headers or HEADERS, timeout=TIMEOUT_SECONDS))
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


def _location_ok(location, fetch_filter):
    """True when there is no filter, or the filter (a regex, e.g. 'India|Bengaluru') appears in the location."""
    return not fetch_filter or re.search(fetch_filter, location or "", re.IGNORECASE) is not None


def fetch_greenhouse(slug, fetch_filter=None, cutoff=None):
    """slug = board name. fetch_filter = regex the location must match."""
    data = _get_json(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs")
    jobs = []
    for item in data.get("jobs", []):
        location = (item.get("location") or {}).get("name", "")
        if not _location_ok(location, fetch_filter):
            continue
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
        location = (item.get("categories") or {}).get("location", "") or ""
        if not _location_ok(location, fetch_filter):
            continue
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
WORKDAY_MAX_PAGES = 50  # 1,000 jobs; the India search is sorted by relevance, not date, so we read all pages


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


INDIA_PLACES = re.compile(
    # 'india' not followed by a letter (IGNORECASE makes [a-z] cover capitals too), so the US places 'Indiana',
    # 'Indianapolis', 'Indian Harbour Beach' and 'Indian Trail' do not count as India
    r"india(?![a-z])|\bind\b|bengaluru|bangalore|hyderabad|pune|mumbai|chennai|gurugram|gurgaon|noida|delhi|"
    r"kolkata|ahmedabad|kochi|cochin|jaipur|coimbatore|mysuru|mysore|thiruvananthapuram|trivandrum|vadodara|"
    r"nagpur|indore|bhubaneswar|chandigarh|mohali|lucknow|visakhapatnam|vizag|gandhinagar|surat|madurai|"
    # Factory and plant towns that some companies (P&G, Unilever) write without 'India', e.g. 'Hosur Beverages
    # Factory'. Whole words only, so 'Goa' does not match inside another word.
    r"\b(?:goa|hosur|kandla|pondicherry|puducherry|baddi|haridwar|silvassa|daman|nashik|aurangabad|sanand|chakan|"
    r"manesar|bhiwadi|neemrana|sriperumbudur|guwahati|dehradun|rudrapur|raipur|ranchi|patna|khopoli|taloja)\b|"
    # Arrow-style codes 'IN-KA-Mangalore' (country-state-city). Case-sensitive, so 'US-IN-Indiana' does not match;
    # not after a letter or '-' ('US-IN-FW-Fort Wayne'), and not 'IN-US-' (Indiana, 'Fort Wayne, IN-US-46801')
    r"(?-i:(?<![\w-])IN-(?!US-)[A-Z]{2}-)",
    re.IGNORECASE,
)
# Workday shows 'Cisco: 50 Locations' instead of the places; the job's own page lists them.
WORKDAY_MANY_PLACES = re.compile(r"^\s*\d+\s+locations?\s*$", re.IGNORECASE)
WORKDAY_MAX_DETAILS = 50  # at most this many job pages per company per run, so a big company cannot flood the site


def _workday_city_from_path(path):
    """'/job/New-York-One-Manhattan-West-Corp/Some-Title_R1' -> 'New York One Manhattan West Corp'.
    Returns '' when the link has no city part."""
    parts = path.strip("/").split("/")
    if len(parts) >= 3 and parts[0] == "job":
        return parts[1].replace("-", " ")
    return ""


def _workday_india_places(detail_url, headers):
    """Read one Workday job page and return its Indian places, e.g. ['Bengaluru, India'].

    Returns [] when none of its places is in India, or None when the page could not be read.
    """
    time.sleep(PAGE_DELAY_SECONDS)
    try:
        info = _get_json(detail_url, headers=headers).get("jobPostingInfo") or {}
        places = [info.get("location")] + list(info.get("additionalLocations") or [])
        country = info.get("country")
        country = country.get("descriptor") if isinstance(country, dict) else country
    except (requests.RequestException, ValueError, AttributeError, TypeError) as error:
        log.warning("Workday job page unreadable: %s (%s). Keeping this and the other unchecked "
                    "multi-location jobs of this company without opening more job pages", detail_url, error)
        return None
    # dict.fromkeys drops repeated places but keeps their order
    matches = list(dict.fromkeys(p for p in places if isinstance(p, str) and INDIA_PLACES.search(p)))
    if not matches and isinstance(country, str) and INDIA_PLACES.search(country):
        matches = [country]
    return matches


def fetch_workday(slug, fetch_filter=None, cutoff=None, known_ids=None):
    """slug looks like 'qualcomm/wd12/External' = tenant/server/site.

    fetch_filter is Workday's search text. Its search is loose ('India' also finds 'Indianapolis'),
    so when the filter is 'India' we also drop jobs whose location is clearly not in India.
    A job shown as 'N Locations' is checked on its own page (only if it is recent enough to be kept and is not in
    known_ids, the ids already stored as open). One that could not be checked is returned with unverified=True.
    """
    india_only = (fetch_filter or "").strip().lower() == "india"
    known_ids = known_ids or set()
    if cutoff is None:
        cutoff = datetime.now(timezone.utc) - timedelta(days=DEFAULT_MAX_AGE_DAYS)
    details_read = 0
    details_stopped = False  # True after a job page fails or WORKDAY_MAX_DETAILS is reached
    tenant, server, site = slug.split("/")
    base = f"https://{tenant}.{server}.myworkdayjobs.com"
    site_api = f"{base}/wday/cxs/{tenant}/{site}"
    api = f"{site_api}/jobs"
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
            location = item.get("locationsText", "")
            # Some companies (Accenture) leave the location blank, but the link still names the city:
            # '/job/Chicago-Accenture-Tower-Corp/Title_R123'. Use that city for the India check.
            place = location or _workday_city_from_path(path)
            posted_at = _workday_posted_at(item.get("postedOn"))
            unverified = False  # True when an 'N Locations' job is kept without reading its page
            if india_only and place and WORKDAY_MANY_PLACES.match(place):
                posted = parse_posted(posted_at)
                if path in known_ids:
                    pass  # already stored, so it was checked before; its places do not change
                elif posted is not None and posted < cutoff:
                    unverified = True  # too old: filter_recent drops it anyway, so do not spend a request on it
                elif details_stopped:
                    unverified = True  # a job page failed or the limit was reached: keep the job unchecked
                elif details_read >= WORKDAY_MAX_DETAILS:
                    details_stopped = unverified = True
                    log.warning("Workday %s: over %d multi-location jobs; keeping the rest unchecked",
                                slug, WORKDAY_MAX_DETAILS)
                else:
                    details_read += 1
                    india = _workday_india_places(f"{site_api}{path}", headers)  # the job's own page
                    if india is None:
                        # the site is failing or limiting us; do not keep asking
                        details_stopped = unverified = True
                    elif not india:
                        continue  # none of its places is in India
                    else:
                        place = "; ".join(india)  # store the Indian places instead of 'N Locations'
            elif india_only and place and not INDIA_PLACES.search(place):
                continue
            jobs.append(
                Job(
                    external_id=path,
                    title=item.get("title", ""),
                    location=place,  # the city from the link when Workday gave no location
                    url=f"{base}/{site}{path}",
                    posted_at=posted_at,
                    unverified=unverified,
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


_HEADING_TAGS = ("h1", "h2", "h3", "h4", "h5", "h6")


class _LinkCollector(HTMLParser):
    """Collects (href, link text, last heading before the link, number of that heading) for every <a>."""

    def __init__(self):
        super().__init__()
        self.links = []
        self._href = None
        self._text = []
        self._in_heading = False
        self._heading_text = []
        self._last_heading = ""
        self._heading_number = 0

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self._href = dict(attrs).get("href")
            self._text = []
        elif tag in _HEADING_TAGS:
            self._in_heading = True
            self._heading_text = []

    def handle_data(self, data):
        if self._href is not None:
            self._text.append(data)
        if self._in_heading:
            self._heading_text.append(data)

    def handle_endtag(self, tag):
        if tag == "a" and self._href is not None:
            text = " ".join("".join(self._text).split())
            self.links.append((self._href, text, self._last_heading, self._heading_number))
            self._href = None
        elif tag in _HEADING_TAGS and self._in_heading:
            self._in_heading = False
            heading = " ".join("".join(self._heading_text).split())
            if heading:
                self._last_heading = heading
                self._heading_number += 1


# fetch_filter "heading:<regex>": the regex still picks the links by their text, but the job title is the nearest
# heading before the link (for pages where every job link just says "Apply Now", e.g. VyomIC). A heading is used
# for one job only; a job without a fresh heading gets a title made from its address. Existing filters without
# this prefix work exactly as before.
WEBPAGE_HEADING_OPTION = "heading:"


def _title_from_address(address):
    """'https://x.test/job-listings/satellite-systems-engineer-2' -> 'Satellite Systems Engineer'."""
    path = urlsplit(address).path.rstrip("/")
    last = path.rsplit("/", 1)[-1]
    last = re.sub(r"\.[a-z0-9]{1,5}$", "", last, flags=re.IGNORECASE)  # .html, .pdf
    words = [w for w in re.split(r"[-_+\s]+", unquote(last)) if w]
    if len(words) > 1 and words[-1].isdigit():
        words = words[:-1]  # 'engineer-2' = the second job with that name
    return " ".join(w[:1].upper() + w[1:] for w in words)


def fetch_webpage(url, fetch_filter=None, cutoff=None):
    """Treat every link on a notices page as an 'opening'. fetch_filter is a regex on the link text.

    With the prefix 'heading:' (e.g. 'heading:^Apply Now$') the title comes from the nearest heading instead.
    """
    use_heading = bool(fetch_filter) and fetch_filter.startswith(WEBPAGE_HEADING_OPTION)
    regex = fetch_filter[len(WEBPAGE_HEADING_OPTION):] if use_heading else fetch_filter
    collector = _LinkCollector()
    collector.feed(_get_text(url))
    pattern = re.compile(regex, re.IGNORECASE) if regex else None
    seen = set()
    used_headings = set()
    jobs = []
    for href, text, heading, heading_number in collector.links:
        if not href or not text or href.startswith(("#", "javascript:", "mailto:")):
            continue
        if pattern and not pattern.search(text):
            continue
        absolute = urljoin(url, href)
        if absolute in seen:
            continue
        seen.add(absolute)
        title = text
        if use_heading:
            if heading and heading_number not in used_headings:
                title = heading
                used_headings.add(heading_number)
            else:
                title = _title_from_address(absolute) or text
        jobs.append(Job(external_id=absolute, title=title, location="", url=absolute))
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
        for href, text, _heading, _number in collector.links:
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


def fetch_ashby(slug, fetch_filter=None, cutoff=None):
    """slug = board name (jobs.ashbyhq.com/<slug>). fetch_filter = regex on location, e.g. 'India|Bengaluru'."""
    data = _get_json(f"https://api.ashbyhq.com/posting-api/job-board/{slug}")
    jobs = []
    for item in data.get("jobs", []):
        if item.get("isListed") is False:
            continue
        places = [item.get("location") or ""] + [p.get("location") or "" for p in item.get("secondaryLocations") or []]
        location = "; ".join(p for p in places if p)
        if not _location_ok(location, fetch_filter):
            continue
        jobs.append(
            Job(
                external_id=item["id"],
                title=item.get("title", ""),
                location=location,
                url=item.get("jobUrl") or f"https://jobs.ashbyhq.com/{slug}/{item['id']}",
                posted_at=item.get("publishedAt"),
            )
        )
    return jobs


AMAZON_PAGE_SIZE = 100
AMAZON_MAX_PAGES = 10


def _amazon_date(text):
    """Amazon writes dates like 'December  1, 2026'."""
    try:
        return datetime.strptime(" ".join((text or "").split()), "%B %d, %Y").replace(tzinfo=timezone.utc).isoformat()
    except ValueError:
        return None


def fetch_amazon(slug, fetch_filter=None, cutoff=None):
    """slug = 3-letter country code, e.g. 'IND'. Newest jobs come first, so we stop at old pages."""
    jobs = []
    offset = 0
    for _ in range(AMAZON_MAX_PAGES):
        query = urlencode({"country": slug, "result_limit": AMAZON_PAGE_SIZE, "offset": offset, "sort": "recent"})
        data = _get_json(f"https://www.amazon.jobs/en/search.json?{query}")
        items = data.get("jobs", [])
        dates = []
        for item in items:
            posted_at = _amazon_date(item.get("posted_date"))
            dates.append(parse_posted(posted_at))
            jobs.append(
                Job(
                    external_id=str(item.get("id_icims") or item["id"]),
                    title=item.get("title", ""),
                    location=item.get("normalized_location") or item.get("location", ""),
                    url=f"https://www.amazon.jobs{item.get('job_path', '')}",
                    posted_at=posted_at,
                )
            )
        offset += len(items)
        if not items or offset >= data.get("hits", 0):
            break
        if cutoff is not None and all(d is not None and d < cutoff for d in dates):
            break
        time.sleep(PAGE_DELAY_SECONDS)
    return jobs


GOOGLE_PAGES = 3
GOOGLE_JOB_LINK = re.compile(r"jobs/results/(\d+)-([a-z0-9-]+)")


def fetch_google(slug, fetch_filter=None, cutoff=None):
    """slug = location text, e.g. 'India'. Reads the newest 3 pages (about 60 jobs). fetch_filter = regex on title."""
    jobs = {}
    for page in range(1, GOOGLE_PAGES + 1):
        query = urlencode({"location": slug, "sort_by": "date", "page": page})
        html = _get_text(f"https://www.google.com/about/careers/applications/jobs/results?{query}")
        before = len(jobs)
        for job_id, words in GOOGLE_JOB_LINK.findall(html):
            title = words.replace("-", " ").capitalize()
            if job_id in jobs or (fetch_filter and not re.search(fetch_filter, title, re.IGNORECASE)):
                continue
            jobs[job_id] = Job(
                external_id=job_id,
                title=title,
                location=slug,
                url=f"https://www.google.com/about/careers/applications/jobs/results/{job_id}-{words}",
            )
        if len(jobs) == before:
            break
        time.sleep(PAGE_DELAY_SECONDS)
    return list(jobs.values())


def fetch_successfactors(slug, fetch_filter=None, cutoff=None):
    """slug = career site host, e.g. 'careers.wipro.com'. fetch_filter = search words, e.g. 'India'.

    SAP SuccessFactors sites publish an RSS feed of the 20 newest matching jobs. The city is in the title,
    like 'Test Engineer (Pune, IND-27, IN, 411005)'.
    """
    query = urlencode({"locale": "en_US", "keywords": fetch_filter or "",
                       "sortColumn": "referencedate", "sortDirection": "desc"})
    response = _request_with_retry(lambda: requests.get(
        f"https://{slug}/services/rss/job/?{query}", headers={**BROWSER_HEADERS, "Accept": "*/*"},
        timeout=TIMEOUT_SECONDS))
    root = ElementTree.fromstring(response.content)
    jobs = []
    for item in root.iter("item"):
        full_title = (item.findtext("title") or "").strip()
        link = (item.findtext("link") or "").strip()
        match = re.match(r"(.*)\(([^()]*)\)\s*$", full_title)
        title, location = (match.group(1).strip(), match.group(2)) if match else (full_title, "")
        number = re.search(r"/(\d+)/?$", link)
        try:
            posted_at = parsedate_to_datetime(item.findtext("pubDate") or "").isoformat()
        except (TypeError, ValueError):
            posted_at = None
        jobs.append(Job(external_id=number.group(1) if number else link, title=title,
                        location=location, url=link, posted_at=posted_at))
    return jobs


def _place_ok(place, fetch_filter):
    """Like _location_ok, but 'India' also accepts Indian cities, for sites that only write 'Pune'."""
    if (fetch_filter or "").strip().lower() == "india":
        return INDIA_PLACES.search(place or "") is not None
    return _location_ok(place, fetch_filter)


def _all_old(dates, cutoff):
    """True when every date on a newest-first page is before the cutoff, so the next pages are old too."""
    return cutoff is not None and all(d is not None and d < cutoff for d in dates)


def _without_duplicates(jobs):
    """A job can appear on two pages when a new one is added while we are reading."""
    return list({job.external_id: job for job in jobs}.values())


PHENOM_PAGE_SIZE = 100
PHENOM_MAX_PAGES = 20


def fetch_phenom(slug, fetch_filter=None, cutoff=None):
    """slug looks like 'careers.nttdata.com/global/en' = host/country/language. fetch_filter = country, e.g. 'India'."""
    host, country, language = slug.split("/")
    jobs = []
    for page in range(PHENOM_MAX_PAGES):
        payload = {
            "lang": f"{language}_{country}", "deviceType": "desktop", "country": country, "pageName": "search-results",
            "ddoKey": "refineSearch", "sortBy": "Most recent", "sort": {"order": "desc", "field": "postedDate"},
            "from": page * PHENOM_PAGE_SIZE, "size": PHENOM_PAGE_SIZE, "jobs": True, "counts": True,
            "all_fields": ["country"], "clearAll": False, "jdsource": "facets", "isSliderEnable": False,
            "keywords": "", "global": True,
            "selected_fields": {"country": [fetch_filter]} if fetch_filter else {},
        }
        data = _post_json(f"https://{host}/widgets", payload, headers=BROWSER_HEADERS).get("refineSearch") or {}
        items = (data.get("data") or {}).get("jobs") or []
        dates = []
        for item in items:
            posted_at = item.get("postedDate")
            dates.append(parse_posted(posted_at))
            jobs.append(
                Job(
                    external_id=str(item.get("jobSeqNo") or item["jobId"]),
                    title=(item.get("title") or "").strip(),
                    location=item.get("location") or "",
                    url=f"https://{slug}/job/{item.get('jobSeqNo') or item['jobId']}",
                    posted_at=posted_at,
                )
            )
        if not items or (page + 1) * PHENOM_PAGE_SIZE >= data.get("totalHits", 0) or _all_old(dates, cutoff):
            break
        time.sleep(PAGE_DELAY_SECONDS)
    return _without_duplicates(jobs)


JIBE_PAGE_SIZE = 100
JIBE_MAX_PAGES = 20


def fetch_jibe(slug, fetch_filter=None, cutoff=None):
    """slug = career site host, e.g. 'careers.amd.com'. fetch_filter = location, e.g. 'India'. Newest first."""
    jobs = []
    for page in range(1, JIBE_MAX_PAGES + 1):
        query = urlencode({"location": fetch_filter or "", "page": page, "limit": JIBE_PAGE_SIZE,
                           "sortBy": "posted_date", "descending": "true"})
        data = _get_json(f"https://{slug}/api/jobs?{query}")
        items = [item.get("data") or {} for item in data.get("jobs", [])]
        for item in items:
            jobs.append(
                Job(
                    external_id=str(item["slug"]),
                    title=item.get("title", ""),
                    location=item.get("full_location") or "",
                    url=f"https://{slug}/careers-home/jobs/{item['slug']}",
                    posted_at=item.get("posted_date"),
                )
            )
        dates = [parse_posted(item.get("posted_date")) for item in items]
        if not items or page * JIBE_PAGE_SIZE >= data.get("totalCount", 0) or _all_old(dates, cutoff):
            break
        time.sleep(PAGE_DELAY_SECONDS)
    return _without_duplicates(jobs)


class _HiddenInput(HTMLParser):
    """Finds the value of <input id="..."> on a page."""

    def __init__(self, input_id):
        super().__init__()
        self.input_id = input_id
        self.value = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "input" and attrs.get("id") == self.input_id:
            self.value = attrs.get("value")


def fetch_zoho(slug, fetch_filter=None, cutoff=None):
    """slug = Zoho Recruit host, e.g. 'skyroot.zohorecruit.in'. fetch_filter = regex on city/state/country."""
    finder = _HiddenInput("jobs")
    finder.feed(_get_text(f"https://{slug}/jobs/Careers"))
    if finder.value is None:
        raise ValueError(f"No job list found on {slug}")
    jobs = []
    for item in json.loads(finder.value or "[]"):
        location = ", ".join(item[name] for name in ("City", "State", "Country") if item.get(name))
        if item.get("Publish") is False or not _location_ok(location, fetch_filter):
            continue
        jobs.append(
            Job(
                external_id=str(item["id"]),
                title=item.get("Posting_Title") or item.get("Job_Opening_Name") or "",
                location=location,
                url=f"https://{slug}/jobs/Careers/{item['id']}",
                posted_at=item.get("Date_Opened"),
            )
        )
    return jobs


TALENTBREW_PAGE_SIZE = 100
TALENTBREW_MAX_PAGES = 15
TALENTBREW_JOB = re.compile(r'<a\b[^>]*href="(/job/([^/"]+)/[^"]*?/(\d+))"[^>]*>(.*?)(?=<a\b[^>]*href="/job/|\Z)', re.DOTALL)


def _plain(html):
    return " ".join(unescape(re.sub(r"<[^>]+>", " ", html)).split())


def fetch_talentbrew(slug, fetch_filter=None, cutoff=None):
    """slug = career site host, e.g. 'careers.arm.com'. fetch_filter = country, e.g. 'India'.

    The search also returns featured jobs in other countries, so the job's own location must match too.
    Synopsys shows the posting date; Arm does not.
    """
    found = {}
    for page in range(1, TALENTBREW_MAX_PAGES + 1):
        query = urlencode({"ActiveFacetID": 0, "CurrentPage": page, "RecordsPerPage": TALENTBREW_PAGE_SIZE,
                           "Keywords": fetch_filter or "", "SearchResultsModuleName": "Search Results",
                           "SearchType": 1, "SortCriteria": 0, "SortDirection": 0, "ResultsType": 0})
        html = _get_json(f"https://{slug}/search-jobs/results?{query}").get("results") or ""
        matches = TALENTBREW_JOB.findall(html)
        for path, city, job_id, rest in matches:
            place = re.search(r'class="[^"]*\blocation\b[^"]*"[^>]*>(.*?)</span>', rest, re.DOTALL)
            location = _plain(place.group(1)) if place else ""
            city = city.replace("-", " ").title()
            if not location or "multiple" in location.lower():
                location = city  # 'Multiple locations': the link still names the main city
            if not _place_ok(location, fetch_filter):
                continue
            heading = re.search(r"<h\d[^>]*>(.*?)</h\d>", rest, re.DOTALL)
            title = _plain(heading.group(1) if heading else rest.split("</a>")[0])
            posted = re.search(r"Posted:\s*(\d{2})/(\d{2})/(\d{4})", _plain(rest))
            posted_at = f"{posted.group(3)}-{posted.group(1)}-{posted.group(2)}" if posted else None  # month/day/year
            found.setdefault(job_id, Job(external_id=job_id, title=title, location=location,
                                         url=f"https://{slug}{path}", posted_at=posted_at))
        pages = re.search(r'data-total-pages="(\d+)"', html)
        if not matches or not pages or page >= int(pages.group(1)):
            break
        time.sleep(PAGE_DELAY_SECONDS)
    return list(found.values())


RIPPLEHIRE_PAGE_SIZE = 100
RIPPLEHIRE_MAX_PAGES = 30


def fetch_ripplehire(slug, fetch_filter=None, cutoff=None):
    """slug looks like 'ltimindtree.ripplehire.com/<token>'. The token is in the company's public careers link.

    The list has no posting dates; new jobs are spotted by comparison.
    """
    host, token = slug.split("/")
    jobs = {}
    for page in range(RIPPLEHIRE_MAX_PAGES):
        params = {"page": page, "pagesize": RIPPLEHIRE_PAGE_SIZE, "search": "*:*", "token": token, "source": "CAREERSITE"}
        form = {"careerSiteUrlParams": json.dumps(params), "lang": "en"}
        data = _request_with_retry(lambda: requests.post(
            f"https://{host}/candidate/candidatejobsearch", data=form, headers=BROWSER_HEADERS, timeout=TIMEOUT_SECONDS
        )).json()
        items = data.get("jobVoList") or []
        for item in items:
            places = [item.get("locations") or "", item.get("jobLocation") or ""]
            location = ", ".join(place for place in places if place and place != "Select Location")
            if location and not _place_ok(location, fetch_filter):
                continue
            job_id = str(item["jobSeq"])
            jobs[job_id] = Job(
                external_id=job_id,
                title=(item.get("jobTitle") or "").strip(),
                location=location,
                url=f"https://{host}/candidate/?token={token}&source=CAREERSITE#detail/job/{job_id}",
            )
        if not items or (page + 1) * RIPPLEHIRE_PAGE_SIZE >= int(data.get("totalJobCount") or 0):
            break
        time.sleep(PAGE_DELAY_SECONDS)
    return list(jobs.values())


def _join_places(places):
    """[{'city': 'Bangalore', 'state': 'KA', 'country': 'India'}, ...] -> 'Bangalore, KA, India; ...' (no repeats)."""
    texts = []
    for parts in places:
        words = []
        for part in parts:
            part = (part or "").strip()
            if part and part not in words:
                words.append(part)
        text = ", ".join(words)
        if text and text not in texts:
            texts.append(text)
    return "; ".join(texts)


def fetch_keka(slug, fetch_filter=None, cutoff=None):
    """slug = Keka host, e.g. 'satsure.keka.com' (from the company's 'Careers' link). fetch_filter = location
    ('India' also accepts Indian cities). One request returns every open job of the default career portal;
    a job without a location is kept only when there is no filter.
    """
    items = _get_json(f"https://{slug}/careers/api/jobs/default/active", headers=BROWSER_HEADERS) or []
    jobs = []
    for item in items:
        location = _join_places(
            (place.get("city") or place.get("name"), place.get("state"), place.get("countryName"))
            for place in item.get("jobLocations") or []
        )
        if fetch_filter and not _place_ok(location, fetch_filter):
            continue
        job_id = str(item["id"])
        jobs.append(Job(
            external_id=job_id,
            title=" ".join((item.get("title") or "").split()),
            location=location,
            url=f"https://{slug}/careers/jobdetails/{job_id}",
            posted_at=item.get("publishedOn"),
        ))
    return jobs


def fetch_workable(slug, fetch_filter=None, cutoff=None):
    """slug = Workable account: the name in apply.workable.com/<name>, or the number in a site's embed code
    'whr_embed(570068, ...)'. fetch_filter = location ('India' also accepts Indian cities). One request.
    """
    data = _get_json(f"https://apply.workable.com/api/v1/widget/accounts/{slug}", headers=BROWSER_HEADERS) or {}
    jobs = []
    for item in data.get("jobs") or []:
        places = item.get("locations") or [{"city": item.get("city"), "region": item.get("state"),
                                            "country": item.get("country")}]
        location = _join_places((p.get("city"), p.get("region"), p.get("country")) for p in places
                                if not p.get("hidden"))
        if item.get("telecommuting") and not location:
            location = "Remote"
        if fetch_filter and not _place_ok(location, fetch_filter):
            continue
        code = item.get("shortcode")
        if not code:
            continue
        jobs.append(Job(
            external_id=code,
            title=" ".join((item.get("title") or "").split()),
            location=location,
            url=item.get("url") or f"https://apply.workable.com/j/{code}",
            posted_at=item.get("published_on") or item.get("created_at"),
        ))
    return jobs


FETCHERS = {
    "ashby": fetch_ashby,
    "amazon": fetch_amazon,
    "google": fetch_google,
    "successfactors": fetch_successfactors,
    "greenhouse": fetch_greenhouse,
    "lever": fetch_lever,
    "workday": fetch_workday,
    "eightfold": fetch_eightfold,
    "smartrecruiters": fetch_smartrecruiters,
    "oraclecloud": fetch_oraclecloud,
    "icims": fetch_icims,
    "webpage": fetch_webpage,
    "phenom": fetch_phenom,
    "jibe": fetch_jibe,
    "zoho": fetch_zoho,
    "talentbrew": fetch_talentbrew,
    "ripplehire": fetch_ripplehire,
    "keka": fetch_keka,
    "workable": fetch_workable,
    "psu": fetch_psu,
}


def fetch_jobs(ats_type, slug, fetch_filter=None, cutoff=None, known_ids=None):
    """known_ids (ids already stored as open) is used only by Workday, to skip job pages it has read before."""
    if ats_type not in FETCHERS:
        raise ValueError(f"Unsupported ATS type: {ats_type}")
    if ats_type == "workday":
        return fetch_workday(slug, fetch_filter, cutoff, known_ids)
    return FETCHERS[ats_type](slug, fetch_filter, cutoff)

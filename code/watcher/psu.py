# Reader for government companies (PSUs): finds recruitment notices on their notice page (fetch_psu), and opens
# each NEW notice to read the last date, posts, qualification and age limit (add_details).
import json
import logging
import time
from dataclasses import replace
from datetime import datetime, timedelta, timezone

from .models import Job
from .psu_download import PSU_FOLDER, download, new_session, read_pdf, save_pdf
from .psu_lists import read_hint, read_page
from .psu_page import OPEN_DAYS_AHEAD, SESSION_LINK, find_advert_pdf, page_text
from .psu_rules import INDIA_TIME, has_passed, read_last_date, summarise, with_last_date

log = logging.getLogger("watcher")

MAX_DOCUMENTS = 10  # new notices opened per company per run
MAX_RETRIES = 3  # stored notices without details, opened per company per run
MAX_TOTAL_SECONDS = 180  # for all the notices of one company in one run
MAX_RUN_SECONDS = 300  # for all the government companies in one run; the rest wait for the next run
MAX_LETTERS = 200_000  # of a page
DELAY_SECONDS = 1.0
NEWS_DAYS = 30  # a notice the site itself dates longer ago than this is no news when we find it (_old_finds)
MANY_AT_ONCE = 3  # so many undated notices at once, where none was open before: a list that could not be read until now
SCANNED = "The notice is a scanned PDF without readable text: open it to see the details"
NOTHING_FOUND = "Open the notice to see the details"
NO_NOTICES = "no-open-notices"
TRIED_FILE = PSU_FOLDER / "last_tried.json"  # company id -> when we last tried it, also when that failed


def fetch_psu(slug, fetch_filter=None, cutoff=None):
    """slug = full URL of the notice page. fetch_filter = extra regex the title must match, or a hint (psu_lists.py)."""
    url, content = download(slug)
    notices, readable = read_page(content.decode("utf-8", "replace"), url, fetch_filter)
    if not notices and readable:
        # Never stored: only tells the checker that the empty list is real, so notices that left it can be closed.
        return [Job(external_id=NO_NOTICES, title="", location="", url=slug, unverified=True)]
    # A notice without its own link has nothing to open: only the page can be shown.
    return [Job(external_id=notice.external_id, title=notice.title, location="", url=notice.url,
                last_date=notice.last_date, details=None if notice.has_document else NOTHING_FOUND, dated=notice.dated)
            for notice in notices]


def _last_tried():
    try:
        tried = json.loads(TRIED_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):  # no file yet, or a damaged one
        return {}
    if not isinstance(tried, dict):
        return {}
    return {company_id: when for company_id, when in tried.items() if isinstance(when, str)}


def mark_tried(company):
    """Remember the attempt, so a site that always fails goes to the back of the queue like the others."""
    tried = {**_last_tried(), str(company["id"]): datetime.now(timezone.utc).isoformat()}
    try:
        TRIED_FILE.parent.mkdir(parents=True, exist_ok=True)
        TRIED_FILE.write_text(json.dumps(tried), encoding="utf-8")
    except OSError as error:
        log.warning("Could not write %s: %s", TRIED_FILE, error)


def in_turn(companies):
    """The same companies, least recently tried first."""
    tried = _last_tried()
    return sorted(companies, key=lambda c: max(c["last_checked_at"] or "", tried.get(str(c["id"]), "")))


def _is_pdf(content):
    return b"%PDF" in content[:1024]


def _read_pdf_notice(url, content):
    """Save a PDF and read it. Returns (text or None, last date or None, the PDF was scanned)."""
    text = read_pdf(save_pdf(url, content))
    return text or None, read_last_date(text or ""), text == ""


def read_notice(url, session):
    """Open one notice (a PDF, or a page). Returns (text or None, last date or None, the PDF was scanned)."""
    url, content = download(url, session)
    if _is_pdf(content):
        return _read_pdf_notice(url, content)
    html = content.decode("utf-8", "replace")
    if "<" not in html[:2000] or "\0" in html[:2000]:
        return None, None, False  # an image or a Word file
    text = page_text(html)[:MAX_LETTERS]
    last_date = read_last_date(text)
    pdf_url = find_advert_pdf(html, url)  # many sites put the advertisement one click further
    if pdf_url:
        try:
            time.sleep(DELAY_SECONDS)
            pdf_url, content = download(pdf_url, session)
            if _is_pdf(content):
                pdf_text, pdf_date, scanned = _read_pdf_notice(pdf_url, content)
                return pdf_text or text, pdf_date if last_date is None else last_date, scanned
        except Exception as error:  # the page itself was read, so keep that
            log.warning("Could not read %s: %s", pdf_url, error)
    return text, last_date, False


def add_details(jobs, page_url, now, stop_at=float("inf"), last_try=False):
    """Return the same jobs with details and last_date filled in where they could be read. Never loses a job.

    A notice that could not be opened keeps empty details, so a later run tries it again. last_try gives up after this.
    """
    session = new_session()
    opened = 0
    result = []
    for job in jobs:
        details, last_date = job.details, job.last_date
        # A notice the page itself shows as closed is not worth opening; one without a link has its details already.
        not_read = not with_last_date(details, None)
        if not_read and not has_passed(last_date, now) and opened < MAX_DOCUMENTS and time.monotonic() < stop_at:
            if opened:
                time.sleep(DELAY_SECONDS)
            opened += 1
            try:
                text, document_date, scanned = read_notice(job.url, session)
                if last_date is None:  # the page is updated when the date is extended, the PDF is not
                    last_date = document_date
                details = " | ".join(filter(None, [summarise(text or ""), SCANNED if scanned else ""])) or NOTHING_FOUND
            except Exception as error:  # one bad document must never lose the notice
                log.warning("Could not read the notice %s: %s", job.url, error)
                details = NOTHING_FOUND if last_try else details
        result.append(_ready_to_save(replace(job, details=details, last_date=last_date), page_url))
    return result


def _ready_to_save(job, page_url):
    url = job.url
    if SESSION_LINK.search(url):  # such a link stops working after a while
        url = page_url
    elif "#" in job.external_id:  # the id is 'page#title' because the site has no lasting link for this notice
        url = job.external_id.split("#")[0]
    return replace(job, url=url, details=with_last_date(job.details, job.last_date) or None, last_date=job.last_date or None)


def _look_again(fetched, stored, page_url, now, stop_at):
    """Notices we already have: take over a later last date, and open a few that have no details yet.

    Returns (notices to save, ids of notices that were closed and are open again).
    """
    changed, without_details, reopened = [], [], set()
    for job in fetched:
        row = stored.get(job.external_id)
        if not row or not row["is_open"]:
            continue
        old = row["last_date"]
        if job.last_date == "":  # the page is unclear, for example 'extended by two weeks': a date that passed is wrong now
            new = "" if has_passed(old, now) else old or ""
        else:
            new = max(filter(None, (old, job.last_date)), default=None)
        job = replace(job, details=row["details"], last_date=new)
        if has_passed(old, now) and not has_passed(new, now):
            reopened.add(job.external_id)
        never_read = not with_last_date(row["details"], None)
        if never_read and not has_passed(new, now) and len(without_details) < MAX_RETRIES:
            without_details.append(job)
        elif (new or None) != old:
            changed.append(_ready_to_save(job, page_url))
    return changed + add_details(without_details, page_url, now, stop_at, last_try=True), reopened


def _moved_up(fetched, stored):
    """Ids at the end of a list that shows only its first notices, below every one we know: old ones that moved up
    because a newer one was taken off the page. New notices are added at the top."""
    known = [i for i, job in enumerate(fetched) if stored.get(job.external_id, {}).get("is_open")]
    return {job.external_id for job in fetched[known[-1] + 1:]} if known else set()


def _old_finds(new, stored, hint, now):
    """Ids of new notices that are old news: stored, never announced.

    SSC's list came with 10 entries at the first check and with 100 the next day, so adverts of September looked new.
    * A last date that has not passed (and is not too far ahead to be true) proves that a notice is open: always news.
    * A JSON list says when each entry was published: longer ago than NEWS_DAYS is never news.
    * Any other page only when none of its notices was open until now (never one stored, or an empty list for some time):
      the newest date beside the notice counts the same way, and of undated ones MANY_AT_ONCE together are an old list
      that can be read again. One or two are news: so the first notice of a site that honestly had none is announced.
    """
    today = now.astimezone(INDIA_TIME).date()
    ahead, long_ago = (today + timedelta(days=OPEN_DAYS_AHEAD)).isoformat(), (today - timedelta(days=NEWS_DAYS)).isoformat()
    nothing_open = not any(row["is_open"] for row in stored.values())
    unsure = [job for job in new if not (job.last_date and today.isoformat() <= job.last_date <= ahead)]
    many = sum(not job.dated for job in unsure) >= MANY_AT_ONCE
    return {job.external_id for job in unsure if (
        job.dated < long_ago and (nothing_open or "json" in hint) if job.dated else nothing_open and many)}


def complete(result, fetched, stored, page_url, now, stop_at=float("inf"), fetch_filter=None):
    """Finish the result of a check: open new notices, look again at known ones, and do not alert for closed ones.

    stored = the notices in the database: external_id -> row with is_open, details and last_date.
    """
    hint = read_hint(fetch_filter)
    if "keep" in hint:  # the list shows only its newest entries: not on it does not mean closed
        result.closed_ids = {notice_id for notice_id in result.closed_ids
                             if not stored[notice_id]["last_date"] or has_passed(stored[notice_id]["last_date"], now)}
    stop_at = min(stop_at, time.monotonic() + MAX_TOTAL_SECONDS)
    alert_ids = {job.external_id for job in result.to_notify}
    if "first" in hint:
        alert_ids -= _moved_up(fetched, stored)
    new = [job for job in result.to_store if not stored.get(job.external_id, {}).get("is_open")]
    new = add_details(new, page_url, now, stop_at)
    old_finds = _old_finds(new, stored, hint, now)
    result.old_news = len([notice_id for notice_id in old_finds & alert_ids if notice_id not in stored])
    alert_ids -= old_finds
    for i, job in enumerate(new):
        row = stored.get(job.external_id)  # a notice that had left the page and is back: keep what we knew
        if row:
            old_date = None if has_passed(row["last_date"], now) else row["last_date"]
            if not (job.last_date and row["last_date"] and job.last_date > row["last_date"]):
                alert_ids.discard(job.external_id)  # it was only away for a while (a half-loaded page): open again, quietly
            job = replace(job, details=job.details or row["details"], last_date=job.last_date or old_date)
            new[i] = _ready_to_save(job, page_url)
    known, reopened = _look_again(fetched, stored, page_url, now, stop_at)
    if not result.is_baseline:
        alert_ids |= reopened
    result.to_store = new + known
    result.to_notify = [job for job in result.to_store if job.external_id in alert_ids and not has_passed(job.last_date, now)]

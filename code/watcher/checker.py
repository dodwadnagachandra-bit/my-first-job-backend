import logging
import time
from datetime import datetime, timedelta, timezone

from . import psu
from .detector import compare
from .fetchers import DEFAULT_MAX_AGE_DAYS, fetch_jobs, filter_recent, parse_posted

log = logging.getLogger("watcher")

# After an outage (a site that was down, the PC that was off) the jobs posted meanwhile are still wanted, even when
# they are older than max_age_days by now. Workday and government companies keep their own rules, which they share
# with the Supabase Edge checkers.
# Look back to this long before the last good check: a site that gives only a date in US time makes a job look up to
# about 1.4 days older than it is. Must stay below max_age_days.
CATCH_UP_MARGIN_DAYS = 1.5
CATCH_UP_MAX_DAYS = 14
NO_CATCH_UP_TYPES = ("workday", "psu")


def window_days(company, max_age_days, now):
    """How many days back a job may have been posted: max_age_days, or longer when the last good check is long ago.

    Reaching back less than max_age_days before that check is what prevents a wave of old alerts: a job closed because
    of its age was already more than max_age_days old at that check, so it is never inside the longer window."""
    last = parse_posted(company["last_checked_at"])
    if last is None or company["ats_type"] in NO_CATCH_UP_TYPES:
        return max_age_days
    missed_days = (now - last) / timedelta(days=1)
    margin = min(CATCH_UP_MARGIN_DAYS, max_age_days * 0.75)
    return max(max_age_days, min(missed_days + margin, CATCH_UP_MAX_DAYS))


def caught_up_jobs(open_jobs, max_age_days, now):
    """Open jobs that were already older than max_age_days when they were found (after an outage) and were announced
    less than max_age_days ago: external_id -> posting time. Without this the next check, a few minutes later, would
    close them because of their age, before anyone can open them in the app and before their email goes out."""
    age, kept = timedelta(days=max_age_days), {}
    for external_id, row in open_jobs.items():
        posted, queued = parse_posted(row["posted_at"]), parse_posted(row["alert_queued_at"])
        if posted and queued and posted < queued - age and queued > now - age:
            kept[external_id] = posted
    return kept


def check_company(company, repo, fetch=fetch_jobs, max_age_days=DEFAULT_MAX_AGE_DAYS, now=None, stop_at=float("inf")):
    """stop_at (time.monotonic) is when a government company must stop opening notices."""
    now = now or datetime.now(timezone.utc)
    days = window_days(company, max_age_days, now)
    cutoff = now - timedelta(days=days)
    kept = {}
    is_psu = company["ats_type"] == "psu"
    if is_psu:
        stored = repo.get_notices(company["id"])
        previous_ids = {notice_id for notice_id, row in stored.items() if row["is_open"]}
    elif company["ats_type"] in NO_CATCH_UP_TYPES:
        previous_ids = repo.get_open_job_ids(company["id"])
    else:
        open_jobs = repo.get_open_jobs(company["id"])
        previous_ids = set(open_jobs)
        kept = caught_up_jobs(open_jobs, max_age_days, now)
    if days > max_age_days:
        log.info("%s: last good check %s; looking at jobs of the last %.1f days", company["name"],
                 str(company["last_checked_at"])[:10], days)
    # Readers stop at the first page that is completely older than the cutoff, so it must reach the kept jobs too.
    args = (company["ats_type"], company["ats_slug"], company.get("fetch_filter"), min([cutoff, *kept.values()]))
    if company["ats_type"] == "workday":
        args += (previous_ids,)  # Workday skips the job pages of jobs it already stored
    raw = fetch(*args)
    fetched = filter_recent(raw, days, now)
    fetched_ids = {job.external_id for job in fetched}
    fetched += [job for job in raw if job.external_id in kept and job.external_id not in fetched_ids]
    is_first_check = company["last_checked_at"] is None

    # An empty list of RECENT jobs is normal (old jobs age out). Only a completely empty feed is suspicious.
    result = compare(previous_ids, fetched, is_first_check, allow_empty=bool(raw))

    if result.suspicious_empty:
        log.warning("%s returned no jobs but had some before; skipping", company["name"])
        return result

    if is_psu:
        psu.complete(result, fetched, stored, company["ats_slug"], now, stop_at, company.get("fetch_filter"))
        if result.old_news:
            log.info("%d notices stored quietly as old news (%s)", result.old_news, company["name"])
    # Only the jobs to announce wait in the alert queue; first-check jobs and closed notices count as announced.
    alert_ids = {job.external_id for job in result.to_notify}
    repo.save_jobs(company["id"], result.to_store, with_details=is_psu, alert_ids=alert_ids)
    repo.mark_closed(company["id"], result.closed_ids)
    repo.mark_checked(company["id"])
    return result


EDGE_CHECKED_TYPES = ("workday", "psu")  # systems that Supabase Edge checkers also check (PC = backup)
EDGE_ONLY = "edge"  # companies.psu_runner (migration step 25): a site only the Supabase checker can read (RailTel)


def checked_by_edge_recently(company, backup_minutes, now=None):
    """True for a Workday or government (PSU) company that a Supabase Edge checker fully checked within
    backup_minutes (companies.edge_checked_at; database/migration_step14_workday_edge.sql and
    migration_step17_psu_edge.sql). The PC then leaves it alone; when the Edge checker stops, edge_checked_at gets
    old and the PC takes the company over by itself. A company the Edge could not check fully (BEL, a failed site, a
    PDF too heavy for the Edge) never gets a recent edge_checked_at, so the PC keeps checking it."""
    if not backup_minutes or company.get("ats_type") not in EDGE_CHECKED_TYPES:
        return False
    checked = parse_posted(company.get("edge_checked_at"))
    now = now or datetime.now(timezone.utc)
    return checked is not None and checked > now - timedelta(minutes=backup_minutes)


def _by_name(companies, names, setting):
    """The ids of the companies with one of these names (any case). A name that fits none gets one log line."""
    found = {}
    for company in companies:
        found.setdefault(company["name"].strip().lower(), []).append(company["id"])
    for name in names or ():
        if name.strip().lower() not in found:
            log.warning("%s: no active company is called %r; check the spelling", setting, name)
    return {company_id for name in names or () for company_id in found.get(name.strip().lower(), ())}


def run_all(repo, fetch=fetch_jobs, max_age_days=DEFAULT_MAX_AGE_DAYS, now=None, only_ats=None, skip_ats=None,
            backup_minutes=0, also_companies=None, skip_companies=None, psu_backup_minutes=0):
    """Check every active company. only_ats / skip_ats are sets of ats_type names that narrow the list.
    also_companies: names checked whatever only_ats and skip_ats say; they come first, so a slow Workday or
    government part never holds them up. skip_companies: names left out in any case.
    backup_minutes / psu_backup_minutes: skip Workday / government companies a Supabase Edge checker checked that
    recently (0 = check all). summary["skipped_recent"] counts the Workday ones, summary["skipped_recent_psu"] the
    others. Government companies only Supabase can read are always left out: summary["edge_only"].

    Government companies come last and share one time budget, so they never delay the others. The ones that do not fit
    keep their old last_checked_at and are first in the next run.
    """
    # new_job_company_ids[i] is the company id of new_jobs[i] (push alerts need the id, the email only the name).
    summary = {"checked": 0, "failed": 0, "new_jobs": [], "new_job_company_ids": [], "skipped_recent": 0,
               "skipped_recent_psu": 0, "edge_only": 0}
    active = repo.get_active_companies()
    also_ids = _by_name(active, also_companies, "ALSO_COMPANIES")
    skip_ids = _by_name(active, skip_companies, "SKIP_COMPANIES")
    companies = [company for company in active if company["id"] not in skip_ids and (
        company["id"] in also_ids
        or ((not only_ats or company["ats_type"] in only_ats) and company["ats_type"] not in (skip_ats or ())))]
    edge_only = [company for company in companies
                 if company["ats_type"] == "psu" and company.get("psu_runner") == EDGE_ONLY]
    summary["edge_only"] = len(edge_only)
    companies = [company for company in companies if company not in edge_only]
    companies.sort(key=lambda company: company["id"] not in also_ids)  # stable: the others keep their order
    # Decided once per company (with one "now"), so the count and the list always agree.
    now_for_skip = now or datetime.now(timezone.utc)
    skipped = [company for company in companies if checked_by_edge_recently(
        company, psu_backup_minutes if company["ats_type"] == "psu" else backup_minutes, now_for_skip)]
    skipped_ids = {id(company) for company in skipped}
    summary["skipped_recent"] = sum(company["ats_type"] == "workday" for company in skipped)
    summary["skipped_recent_psu"] = sum(company["ats_type"] == "psu" for company in skipped)
    if skipped:
        log.info("Skipping %d Workday and %d government companies the Supabase checkers checked in the last %d / %d min",
                 summary["skipped_recent"], summary["skipped_recent_psu"], backup_minutes, psu_backup_minutes)
    companies = [company for company in companies if id(company) not in skipped_ids]
    government = psu.in_turn([company for company in companies if company["ats_type"] == "psu"])
    stop_at = float("inf")
    for company in [company for company in companies if company["ats_type"] != "psu"] + government:
        if company["ats_type"] == "psu":
            if company is government[0]:
                stop_at = time.monotonic() + psu.MAX_RUN_SECONDS
            if time.monotonic() >= stop_at:
                log.info("No time left for %s; it is checked in a later run", company["name"])
                continue
            psu.mark_tried(company)
        try:
            result = check_company(company, repo, fetch, max_age_days, now, stop_at)
        except Exception:
            log.exception("Failed to check %s", company["name"])
            summary["failed"] += 1
            continue
        summary["checked"] += 1
        for job in result.to_notify:
            summary["new_jobs"].append((company["name"], job))
            summary["new_job_company_ids"].append(company["id"])
    return summary

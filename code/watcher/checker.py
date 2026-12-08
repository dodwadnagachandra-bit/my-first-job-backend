import logging
import time
from datetime import datetime, timedelta, timezone

from . import psu
from .detector import compare
from .fetchers import DEFAULT_MAX_AGE_DAYS, fetch_jobs, filter_recent, parse_posted

log = logging.getLogger("watcher")


def check_company(company, repo, fetch=fetch_jobs, max_age_days=DEFAULT_MAX_AGE_DAYS, now=None, stop_at=float("inf")):
    """stop_at (time.monotonic) is when a government company must stop opening notices."""
    now = now or datetime.now(timezone.utc)
    cutoff = now - timedelta(days=max_age_days)
    is_psu = company["ats_type"] == "psu"
    if is_psu:
        stored = repo.get_notices(company["id"])
        previous_ids = {notice_id for notice_id, row in stored.items() if row["is_open"]}
    else:
        previous_ids = repo.get_open_job_ids(company["id"])
    args = (company["ats_type"], company["ats_slug"], company.get("fetch_filter"), cutoff)
    if company["ats_type"] == "workday":
        args += (previous_ids,)  # Workday skips the job pages of jobs it already stored
    raw = fetch(*args)
    fetched = filter_recent(raw, max_age_days, now)
    is_first_check = company["last_checked_at"] is None

    # An empty list of RECENT jobs is normal (old jobs age out). Only a completely empty feed is suspicious.
    result = compare(previous_ids, fetched, is_first_check, allow_empty=bool(raw))

    if result.suspicious_empty:
        log.warning("%s returned no jobs but had some before; skipping", company["name"])
        return result

    if is_psu:
        psu.complete(result, fetched, stored, company["ats_slug"], now, stop_at)
    # Only the jobs to announce wait in the alert queue; first-check jobs and closed notices count as announced.
    alert_ids = {job.external_id for job in result.to_notify}
    repo.save_jobs(company["id"], result.to_store, with_details=is_psu, alert_ids=alert_ids)
    repo.mark_closed(company["id"], result.closed_ids)
    repo.mark_checked(company["id"])
    return result


EDGE_CHECKED_TYPES = ("workday", "psu")  # systems that Supabase Edge checkers also check (PC = backup)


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


def run_all(repo, fetch=fetch_jobs, max_age_days=DEFAULT_MAX_AGE_DAYS, now=None, only_ats=None, skip_ats=None,
            backup_minutes=0):
    """Check every active company. only_ats / skip_ats are sets of ats_type names that narrow the list.
    backup_minutes: skip Workday and government companies a Supabase Edge checker checked that recently
    (0 = check all). summary["skipped_recent"] counts the Workday ones, summary["skipped_recent_psu"] the others.

    Government companies come last and share one time budget, so they never delay the others. The ones that do not fit
    keep their old last_checked_at and are first in the next run.
    """
    # new_job_company_ids[i] is the company id of new_jobs[i] (push alerts need the id, the email only the name).
    summary = {"checked": 0, "failed": 0, "new_jobs": [], "new_job_company_ids": [], "skipped_recent": 0,
               "skipped_recent_psu": 0}
    companies = [company for company in repo.get_active_companies()
                 if (not only_ats or company["ats_type"] in only_ats) and company["ats_type"] not in (skip_ats or ())]
    # Decided once per company (with one "now"), so the count and the list always agree.
    now_for_skip = now or datetime.now(timezone.utc)
    skipped = [company for company in companies if checked_by_edge_recently(company, backup_minutes, now_for_skip)]
    skipped_ids = {id(company) for company in skipped}
    summary["skipped_recent"] = sum(company["ats_type"] == "workday" for company in skipped)
    summary["skipped_recent_psu"] = sum(company["ats_type"] == "psu" for company in skipped)
    if skipped:
        log.info("Skipping %d Workday and %d government companies the Supabase checkers checked in the last %d min",
                 summary["skipped_recent"], summary["skipped_recent_psu"], backup_minutes)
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

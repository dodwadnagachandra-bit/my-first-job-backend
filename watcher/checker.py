import logging
from datetime import datetime, timedelta, timezone

from .detector import compare
from .fetchers import DEFAULT_MAX_AGE_DAYS, fetch_jobs, filter_recent

log = logging.getLogger("watcher")


def check_company(company, repo, fetch=fetch_jobs, max_age_days=DEFAULT_MAX_AGE_DAYS, now=None):
    now = now or datetime.now(timezone.utc)
    cutoff = now - timedelta(days=max_age_days)
    raw = fetch(company["ats_type"], company["ats_slug"], company.get("fetch_filter"), cutoff)
    fetched = filter_recent(raw, max_age_days, now)
    previous_ids = repo.get_open_job_ids(company["id"])
    is_first_check = company["last_checked_at"] is None

    # An empty list of RECENT jobs is normal (old jobs age out). Only a completely empty feed is suspicious.
    result = compare(previous_ids, fetched, is_first_check, allow_empty=bool(raw))

    if result.suspicious_empty:
        log.warning("%s returned no jobs but had some before; skipping", company["name"])
        return result

    repo.save_jobs(company["id"], result.to_store)
    repo.mark_closed(company["id"], result.closed_ids)
    repo.mark_checked(company["id"])
    return result


def run_all(repo, fetch=fetch_jobs, max_age_days=DEFAULT_MAX_AGE_DAYS, now=None, only_ats=None, skip_ats=None):
    """Check every active company. only_ats / skip_ats are sets of ats_type names that narrow the list."""
    summary = {"checked": 0, "failed": 0, "new_jobs": []}
    for company in repo.get_active_companies():
        if only_ats and company["ats_type"] not in only_ats:
            continue
        if skip_ats and company["ats_type"] in skip_ats:
            continue
        try:
            result = check_company(company, repo, fetch, max_age_days, now)
        except Exception:
            log.exception("Failed to check %s", company["name"])
            summary["failed"] += 1
            continue
        summary["checked"] += 1
        for job in result.to_notify:
            summary["new_jobs"].append((company["name"], job))
    return summary

import logging
import sys

from watcher.checker import run_all
from watcher.config import (load_ats_filters, load_email_settings, load_push_settings, load_settings,
                            load_workday_backup_minutes)
from watcher.notifier import send_digest
from watcher.push import send_push
from watcher.repository import create_repository

log = logging.getLogger("watcher")


def main():
    # Redirected to a file, Windows Python writes cp1252 and crashes on letters like "ā".
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    url, key, max_age_days = load_settings()
    repo = create_repository(url, key)
    # The alert queue (migration step 14) lets this run also alert jobs the Supabase Edge checker found.
    claims = repo.check_alert_claims()
    only_ats, skip_ats = load_ats_filters()
    backup_minutes = load_workday_backup_minutes()
    summary = run_all(repo, max_age_days=max_age_days, only_ats=only_ats, skip_ats=skip_ats,
                      backup_minutes=backup_minutes)
    print(f"Looking at jobs posted in the last {max_age_days} days")
    if only_ats:
        print(f"Only these systems: {', '.join(sorted(only_ats))}")
    if skip_ats:
        print(f"Skipping these systems: {', '.join(sorted(skip_ats))}")
    if summary.get("skipped_recent"):
        print(f"Left out {summary['skipped_recent']} Workday companies the Supabase checker checked "
              f"in the last {backup_minutes} min")
    if summary.get("skipped_recent_psu"):
        print(f"Left out {summary['skipped_recent_psu']} government (PSU) companies the Supabase checker checked "
              f"in the last {backup_minutes} min")
    print(
        f"Checked {summary['checked']} companies, "
        f"{summary['failed']} failed, {len(summary['new_jobs'])} new jobs"
    )
    for company_name, job in summary["new_jobs"]:
        print(f"  NEW: {company_name} - {job.title} ({job.location}) {job.url}")
        if job.details:
            print(f"       {job.details}")
    alerts = collect_alerts(summary, repo, claims)
    if alerts is None:
        print("Alerts NOT sent: the waiting alerts could not be read (see the error above); the next run tries again")
        return
    if not alerts:
        return
    sent = send_digest([(name, job) for _, name, job in alerts], load_email_settings())
    if sent is True:
        print("Alert email sent")
    elif sent is False:
        print("Alert email NOT sent (see the error above)")
    else:
        print("Alert email skipped: email alerts are off")
    report_push(alerts, repo)


def collect_alerts(summary, repo, claims):
    """The jobs to announce now: [(company_id, company_name, job)], or None when the queue could not be read.

    With the alert queue (claims=True): every waiting job, whoever found it (this run, another run, or the Supabase
    Edge checker), taken in one database step so GitHub and the PC never send the same job. Jobs found by someone
    else are printed here. Without it (migration step 14 not applied): only the jobs this run found, as before.
    """
    if not claims:
        ids = summary.get("new_job_company_ids") or []
        if len(ids) != len(summary["new_jobs"]):
            ids = [None] * len(summary["new_jobs"])  # report_push says so; the email still goes
        return [(company_id, name, job) for company_id, (name, job) in zip(ids, summary["new_jobs"])]
    try:
        alerts = repo.claim_job_alerts()
    except Exception as error:
        log.error("Could not take the waiting alerts (%s: %s)", type(error).__name__, error)
        return None
    found_here = {(company_id, job.external_id) for company_id, (_, job) in
                  zip(summary.get("new_job_company_ids") or [], summary["new_jobs"])}
    others = [(name, job) for company_id, name, job in alerts if (company_id, job.external_id) not in found_here]
    if alerts:
        print(f"Alerts to send: {len(alerts)} new job(s), {len(others)} of them found by the Supabase checker "
              f"or another run")
    for name, job in others:
        print(f"  ALSO NEW: {name} - {job.title} ({job.location}) {job.url}")
    return alerts


def report_push(alerts, repo):
    """Phone alerts for the users who ticked the companies with new jobs (after the email; never stops the run)."""
    if any(company_id is None for company_id, _, _ in alerts):
        print("Push alerts NOT sent: company ids missing for the new jobs")
        return
    pushed = send_push(alerts, repo, load_push_settings())
    if pushed is None:
        print("Push alerts skipped: push alerts are off")
    elif pushed is False:
        print("Push alerts NOT sent (see the error above)")
    elif pushed["phones"] == 0:
        print("Push alerts: no phone watches these companies")
    else:
        line = f"Push alerts sent to {pushed['sent']} of {pushed['phones']} phone(s)"
        if pushed["removed"]:
            line += f", {pushed['removed']} old phone(s) removed"
        print(line)


if __name__ == "__main__":
    main()

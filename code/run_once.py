import logging
import sys

from watcher.checker import run_all
from watcher.config import (load_ats_filters, load_company_filters, load_email_settings, load_push_settings,
                            load_psu_backup_minutes, load_settings, load_workday_backup_minutes)
from watcher.email_alerts import queue_emails, send_due_emails
from watcher.log_privacy import setup_logging
from watcher.push import send_push
from watcher.repository import create_repository

log = logging.getLogger("watcher")


def main():
    # Redirected to a file, Windows Python writes cp1252 and crashes on letters like "ā".
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    setup_logging()  # no user ids, phone tokens or addresses in the logs (public on GitHub)
    try:
        run()
    except Exception:
        # Python itself would print the error uncleaned; the log hides user data in it. Exit code 1 as before.
        log.exception("The run stopped because of an error")
        sys.exit(1)


def run():
    """One full check: all companies, then the alerts."""
    url, key, max_age_days = load_settings()
    repo = create_repository(url, key)
    # The alert queue (migration step 14) lets this run also alert jobs the Supabase Edge checker found.
    claims = repo.check_alert_claims()
    only_ats, skip_ats = load_ats_filters()
    also_companies, skip_companies = load_company_filters()
    backup_minutes = load_workday_backup_minutes()
    psu_backup_minutes = load_psu_backup_minutes()
    summary = run_all(repo, max_age_days=max_age_days, only_ats=only_ats, skip_ats=skip_ats,
                      backup_minutes=backup_minutes, also_companies=also_companies, skip_companies=skip_companies,
                      psu_backup_minutes=psu_backup_minutes)
    print(f"Looking at jobs posted in the last {max_age_days} days")
    if only_ats:
        print(f"Only these systems: {', '.join(sorted(only_ats))}")
    if also_companies:
        print(f"And also these companies: {', '.join(also_companies)}")
    if skip_ats:
        print(f"Skipping these systems: {', '.join(sorted(skip_ats))}")
    if skip_companies:
        print(f"Skipping these companies: {', '.join(skip_companies)}")
    if summary.get("skipped_recent"):
        print(f"Left out {summary['skipped_recent']} Workday companies the Supabase checker checked "
              f"in the last {backup_minutes} min")
    if summary.get("skipped_recent_psu"):
        print(f"Left out {summary['skipped_recent_psu']} government (PSU) companies the Supabase checker checked "
              f"in the last {psu_backup_minutes} min")
    if summary.get("edge_only"):
        print(f"Left out {summary['edge_only']} government (PSU) companies only Supabase can read")
    print(
        f"Checked {summary['checked']} companies, "
        f"{summary['failed']} failed, {len(summary['new_jobs'])} new jobs"
    )
    for company_name, job in summary["new_jobs"]:
        print(f"  NEW: {company_name} - {job.title} ({job.location}) {job.url}")
        if job.details:
            print(f"       {job.details}")
    alerts = collect_alerts(summary, repo, claims)
    email_settings = load_email_settings()
    if alerts is None:
        print("Alerts NOT sent: the waiting alerts could not be read (see the error above); the next run tries again")
    elif alerts:
        report_email_queue(alerts, repo, email_settings)
        report_push(alerts, repo)
    # Every run, also without new jobs: emails held back by a user's one-hour wait go out once it is over.
    report_emails(repo, email_settings)


def report_email_queue(alerts, repo, settings):
    """Puts the new jobs in the email queue of each user who wants them (sent by report_emails)."""
    if any(company_id is None for company_id, _, _ in alerts):
        print("Alert emails NOT queued: company ids missing for the new jobs")
        return
    queued = queue_emails(alerts, repo, settings)
    if queued is False:
        print("Alert emails NOT queued (see the error above)")
    elif queued is not None:
        print(f"Alert emails: {queued} job alert(s) queued for app users")  # one per (user, job)


def report_emails(repo, settings):
    """Sends the alert emails that are due (each user at most once per EMAIL_ALERT_MINUTES)."""
    result = send_due_emails(repo, settings)
    if result is None:
        print("Alert emails skipped: email alerts are off (neither SMTP nor RESEND_API_KEY is set)")
    elif result is False:
        print("Alert emails NOT sent (see the error above)")
    elif result["emails"]:
        line = f"Alert emails: {result['sent']} of {result['emails']} sent"
        if result["failed"]:
            line += f", {result['failed']} failed (tried again after the user's wait)"
        if result["skipped"]:
            line += f", {result['skipped']} left for the next run"
        print(line)


def collect_alerts(summary, repo, claims):
    """The jobs to announce now: [(company_id, company_name, job)], or None when the queue could not be read.

    With the alert queue (claims=True): every waiting job, whoever found it (this run, another run, or the Supabase
    Edge checker), taken in one database step so GitHub and the PC never send the same job. Jobs found by someone
    else are printed here. Without it (migration step 14 not applied): only the jobs this run found, as before.
    """
    if not claims:
        ids = summary.get("new_job_company_ids") or []
        if len(ids) != len(summary["new_jobs"]):
            ids = [None] * len(summary["new_jobs"])  # report_push and report_email_queue say so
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
    """Phone alerts for the users who ticked the companies with new jobs or follow matching roles (never stops
    the run)."""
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

import logging
import sys

from watcher.checker import run_all
from watcher.config import load_ats_filters, load_email_settings, load_push_settings, load_settings
from watcher.notifier import send_digest
from watcher.push import send_push
from watcher.repository import create_repository


def main():
    # Redirected to a file, Windows Python writes cp1252 and crashes on letters like "ā".
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    url, key, max_age_days = load_settings()
    repo = create_repository(url, key)
    only_ats, skip_ats = load_ats_filters()
    summary = run_all(repo, max_age_days=max_age_days, only_ats=only_ats, skip_ats=skip_ats)
    print(f"Looking at jobs posted in the last {max_age_days} days")
    if only_ats:
        print(f"Only these systems: {', '.join(sorted(only_ats))}")
    if skip_ats:
        print(f"Skipping these systems: {', '.join(sorted(skip_ats))}")
    print(
        f"Checked {summary['checked']} companies, "
        f"{summary['failed']} failed, {len(summary['new_jobs'])} new jobs"
    )
    for company_name, job in summary["new_jobs"]:
        print(f"  NEW: {company_name} - {job.title} ({job.location}) {job.url}")
        if job.details:
            print(f"       {job.details}")
    if summary["new_jobs"]:
        sent = send_digest(summary["new_jobs"], load_email_settings())
        if sent is True:
            print("Alert email sent")
        elif sent is False:
            print("Alert email NOT sent (see the error above)")
        else:
            print("Alert email skipped: email alerts are off")
        report_push(summary, repo)


def report_push(summary, repo):
    """Phone alerts for the users who ticked the companies with new jobs (after the email; never stops the run)."""
    company_ids = summary.get("new_job_company_ids") or []
    if len(company_ids) != len(summary["new_jobs"]):
        print("Push alerts NOT sent: company ids missing for the new jobs")
        return
    alerts = [(company_id, name, job) for company_id, (name, job) in zip(company_ids, summary["new_jobs"])]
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

# Per-user alert emails. Every run (GitHub and the PC):
# 1. queue_emails: for the run's alerts (claim_job_alerts), finds the app users who want each job with the SAME rule
#    as the phone push (push.users_for_job: a ticked company in user_companies OR a title matching one of their
#    user_keywords, rule in keywords.py) and puts those (user, job) pairs in the database queue. The database keeps
#    only users with email alerts on (Profile > Email alerts in the app).
# 2. send_due_emails: takes the emails due now in ONE database step shared by both machines (one email per user per
#    EMAIL_ALERT_MINUTES, at most EMAIL_DAILY_LIMIT in 24 hours, at most 100 jobs per email: the rest wait for the
#    user's next email), sends each through Resend or SMTP/Gmail (notifier.py) and
#    reports back: sent (jobs leave the queue), failed (they wait for the user's next turn, so a refused address is
#    not retried every run) or skipped (out of time: they go back at once).
# Queue, cooldown and cap live in the database: database/migration_step18_user_emails.sql.
# Never raises into the run. Email addresses are never logged (GitHub logs are public): users are named by the
# first 8 characters of their id.
import logging
import time

import requests

from . import notifier
from .push import users_for_job

log = logging.getLogger("watcher")

MAX_EMAILS_PER_RUN = 30  # emails one run takes at most (the rest wait for the next run)
SEND_GAP_SECONDS = 0.6  # Resend's default limit is 2 requests per second
SEND_TIME_BUDGET_SECONDS = 180  # no new email after this; the rest go back to the queue (a run must end)
MIGRATION_HINT = "Is database/migration_step18_user_emails.sql applied?"


def user_label(user_id):
    """How the logs name a user: never the address, only the start of the id."""
    return f"user {str(user_id or '?')[:8]}"


def queue_items(alerts, watchers, keywords_by_user):
    """(user, job) pairs to queue: [{user_id, company_id, external_id}] in the alerts' order, each pair once.
    alerts: [(company_id, company_name, job)]; watchers: company_id -> user_ids; keywords_by_user: user_id -> words."""
    items, seen = [], set()
    for company_id, _, job in alerts:
        for user_id in sorted(users_for_job(company_id, job, watchers, keywords_by_user)):
            key = (str(user_id), str(company_id), job.external_id)
            if key not in seen:
                seen.add(key)
                items.append({"user_id": key[0], "company_id": key[1], "external_id": key[2]})
    return items


def queue_emails(alerts, repo, settings):
    """Queues the run's alerts for the users who want them. Returns how many (user, job) pairs were added,
    None when email alerts are off or there is nothing to queue, False on an error. Never raises."""
    if not alerts or not settings:
        return None
    try:
        return _queue(alerts, repo)
    except Exception as error:  # last safety net: the run must go on
        log.error("Alert emails NOT queued (%s: %s). %s", type(error).__name__, error, MIGRATION_HINT)
        return False


def _queue(alerts, repo):
    try:
        keywords_by_user = repo.get_keyword_watchers()
    except Exception as error:
        # Same as push: without role keywords (migration step 12) the company watchers still get their emails.
        log.warning("Alert emails: role keywords not read (%s: %s); queuing for company watchers only.",
                    type(error).__name__, error)
        keywords_by_user = {}
    watchers = repo.get_company_watchers({company_id for company_id, _, _ in alerts})
    items = queue_items(alerts, watchers, keywords_by_user)
    if not items:
        return 0
    return repo.queue_email_alerts(items)


def send_due_emails(repo, settings, post=requests.post, sleep=time.sleep, clock=time.monotonic, smtp_session=None):
    """Sends the alert emails that are due now. Returns None when email alerts are off, False when the due emails
    could not be taken from the database, else {emails, sent, failed, skipped}. Never raises.
    With SMTP (settings["method"] == "smtp") all emails of the run share one connection (smtp_session; default a
    new notifier.SmtpSession, closed at the end). When that session stops (login refused, server unreachable), the
    remaining emails are 'skipped' (back in the queue at once), not 'failed'."""
    if not settings:
        return None
    try:
        batches = repo.claim_email_batches(settings["cooldown_minutes"], settings["daily_limit"], MAX_EMAILS_PER_RUN)
    except Exception as error:
        log.error("Alert emails NOT sent: the due emails could not be taken (%s: %s). %s",
                  type(error).__name__, error, MIGRATION_HINT)
        return False
    if batches:
        log.info("Alert emails: %d due, sending through %s", len(batches),
                 "SMTP" if settings.get("method") == "smtp" else "Resend")
    own_session = None
    if settings.get("method") == "smtp" and smtp_session is None and batches:
        smtp_session = own_session = notifier.SmtpSession(settings)
    try:
        return _send_batches(batches, repo, settings, post, sleep, clock, smtp_session)
    finally:
        if own_session is not None:
            own_session.close()


def _send_batches(batches, repo, settings, post, sleep, clock, smtp_session):
    result = {"emails": len(batches), "sent": 0, "failed": 0, "skipped": 0}
    start = clock()
    for index, batch in enumerate(batches):
        label = user_label(batch.get("user_id"))
        try:
            outcome = _send_one(batch, settings, post, sleep, clock, start, index, label, smtp_session)
        except Exception as error:  # last safety net: the other users still get theirs
            log.error("Alert email for %s NOT sent (%s)", label, type(error).__name__)
            outcome = "failed"
        result[outcome] += 1
        if batch.get("jobs_left"):
            log.info("Alert email for %s: %d more job(s) wait for the next email (this one had %d)", label,
                     batch["jobs_left"], len(batch["jobs"]))
        try:
            repo.finish_email_batch(batch["batch_id"], outcome)
        except Exception as error:
            # The database counts this email as sent after one hour (never twice); if it failed, its jobs are lost.
            log.error("Could not record the alert email for %s as %s (%s: %s)", label, outcome,
                      type(error).__name__, error)
    if result["skipped"]:
        if smtp_session is not None and smtp_session.stopped:
            reason = f"sending stopped: {smtp_session.stop_reason}"
        else:
            reason = "no time left in this one"
        log.warning("Alert emails: %d left for the next run (%s)", result["skipped"], reason)
    return result


def _send_one(batch, settings, post, sleep, clock, start, index, label, smtp_session=None):
    """'sent', 'failed' or 'skipped' for one email."""
    if smtp_session is not None and smtp_session.stopped:
        return "skipped"  # e.g. the login was refused: every email would fail the same way
    if index:
        if clock() - start > SEND_TIME_BUDGET_SECONDS:
            return "skipped"
        sleep(SEND_GAP_SECONDS)
    sent = notifier.send_email(batch.get("email"), batch["jobs"], settings, post=post, sleep=sleep,
                               idempotency_key=f"alert-email-{batch['batch_id']}", label=label,
                               smtp_session=smtp_session)
    return "sent" if sent is True else "failed"

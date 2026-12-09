# Email alerts: builds ONE alert email (a user's new jobs, grouped by company) and sends it to one address through
# the Resend HTTP API. Who gets which jobs, and when, is decided in watcher/email_alerts.py.
# Never raises into the run: a failed send is logged and reported as False (the jobs are already stored).
# Email addresses are never logged (the GitHub run logs are public); also not inside Resend's error texts.
import html
import logging
import math
import re
import time
import uuid
from collections import OrderedDict

import requests

log = logging.getLogger("watcher")

RESEND_URL = "https://api.resend.com/emails"
TIMEOUT_SECONDS = 20
MAX_TRIES = 3
RETRY_WAITS = (2, 5)  # seconds to wait before the 2nd and 3rd try
MAX_RETRY_AFTER = 30  # never wait longer than this, whatever Retry-After says
MAX_JOBS = 100  # jobs listed in one email; the rest become "and N more"
MAX_SUBJECT = 120
LAST_DATE_PREFIX = "Last date to apply"
FOOTER = ("Sent by My First Job because email alerts are on in the app. "
          "To stop them: open the app, Profile, Email alerts.")
EMAIL_PATTERN = re.compile(r"[^\s@()<>\"',;:]+@[^\s@()<>\"',;:]+")


def build_subject(new_jobs):
    """'3 new jobs for you: Salesforce, Accenture +1' (the +N counts the other companies)."""
    companies = list(OrderedDict.fromkeys(name for name, _ in new_jobs))
    count = len(new_jobs)
    subject = f"{count} new job{'s' if count != 1 else ''} for you: {', '.join(companies[:2])}"
    if len(companies) > 2:
        subject += f" +{len(companies) - 2}"
    if len(subject) > MAX_SUBJECT:
        subject = subject[: MAX_SUBJECT - 3].rstrip() + "..."
    return subject


def _facts(job):
    """Lines shown under a job: posted date, last date (psu) and the notice facts (psu)."""
    facts = []
    if job.posted_at:
        facts.append(f"Posted: {str(job.posted_at)[:10]}")
    details = [fact.strip() for fact in (job.details or "").split(" | ") if fact.strip()]
    # details usually starts with the friendly 'Last date to apply: 20 Dec 2026'; add the raw date only if it does not
    if job.last_date and not any(fact.startswith(LAST_DATE_PREFIX) for fact in details):
        facts.append(f"{LAST_DATE_PREFIX}: {job.last_date}")
    return facts + details


def _group(new_jobs):
    """Keep the first MAX_JOBS jobs, grouped by company in the order they were found."""
    groups = OrderedDict()
    for name, job in new_jobs[:MAX_JOBS]:
        groups.setdefault(name, []).append(job)
    return groups, max(0, len(new_jobs) - MAX_JOBS)


def _safe_link(url):
    """Only http(s) links become clickable, so a strange 'javascript:' value from a feed cannot."""
    url = (url or "").strip()
    return url if url.lower().startswith(("http://", "https://")) else ""


def build_text(new_jobs):
    groups, more = _group(new_jobs)
    lines = []
    for name, jobs in groups.items():
        lines.append(f"{name} ({len(jobs)})")
        for job in jobs:
            lines.append(f"- {job.title}" + (f" ({job.location})" if job.location else ""))
            lines.extend(f"    {fact}" for fact in _facts(job))
            if job.url:
                lines.append(f"    {job.url}")
        lines.append("")
    if more:
        lines.append(f"...and {more} more new jobs.")
    lines.append(FOOTER)
    return "\n".join(lines)


def build_html(new_jobs):
    esc = html.escape  # every piece of job text goes through this
    groups, more = _group(new_jobs)
    parts = ['<div style="font-family:Arial,sans-serif;font-size:14px">']
    for name, jobs in groups.items():
        parts.append(f"<h3>{esc(name)} ({len(jobs)})</h3><ul>")
        for job in jobs:
            link = _safe_link(job.url)
            title = esc(job.title or "(no title)")
            title = f'<a href="{esc(link, quote=True)}">{title}</a>' if link else title
            item = f"<li><b>{title}</b>"
            if job.location:
                item += f" ({esc(job.location)})"
            for fact in _facts(job):
                item += f"<br><small>{esc(fact)}</small>"
            if job.url and not link:
                item += f"<br><small>{esc(job.url)}</small>"
            parts.append(item + "</li>")
        parts.append("</ul>")
    if more:
        parts.append(f"<p>...and {more} more new jobs.</p>")
    parts.append(f'<p style="color:#888">{esc(FOOTER)}</p></div>')
    return "".join(parts)


def _retry_wait(response, attempt):
    """Seconds to wait before the next try: Retry-After when given (capped), else the fixed list."""
    default = RETRY_WAITS[min(attempt, len(RETRY_WAITS) - 1)]
    if response is None:
        return default
    try:
        value = float(response.headers.get("Retry-After", default))
    except (TypeError, ValueError):
        return default
    if not math.isfinite(value):  # "nan" or "inf" would break sleep()
        return default
    return min(max(value, 0), MAX_RETRY_AFTER)


def _mask(text, secret):
    """Hide the API key and every email address in text that is about to be logged (safety net). Resend's
    refusal for the test sender, for example, names the account owner's address."""
    text = text.replace(secret, "***") if secret else text
    return EMAIL_PATTERN.sub("***@***", text)


def send_email(to, new_jobs, settings, post=requests.post, sleep=time.sleep, idempotency_key=None, label="user"):
    """Send one alert email with new_jobs ([(company_name, job)]) to the address `to`.
    idempotency_key: the same key for the same email (Resend then never sends it twice); default a new one.
    label: how the logs name the receiver (never the address). Returns True when sent (or Resend is still
    processing an earlier try), False when sending failed, None when alerts are off or there is nothing to send.
    Never raises."""
    if not new_jobs:
        return None
    if not settings:
        log.info("Email alerts are off (RESEND_API_KEY not set)")
        return None
    if not isinstance(to, str) or not to.strip():
        log.error("Alert email for %s NOT sent: no email address", label)
        return False
    try:
        return _send(to.strip(), new_jobs, settings, post, sleep, idempotency_key or str(uuid.uuid4()), label)
    except Exception as error:  # last safety net: the run must go on
        problem = _mask(f"{type(error).__name__}: {error}", settings.get("api_key"))
        log.error("Alert email for %s NOT sent (%s)", label, problem)
        return False


def _send(to, new_jobs, settings, post, sleep, idempotency_key, label):
    api_key = settings["api_key"]
    try:
        payload = {
            "from": settings["from"],
            "to": [to],
            "subject": build_subject(new_jobs),
            "html": build_html(new_jobs),
            "text": build_text(new_jobs),
        }
    except Exception as error:  # a strange job value must not stop the run
        log.error("Could not build the alert email for %s: %s", label, _mask(str(error), api_key))
        return False
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        # Same key on every try: if a try timed out but was delivered, Resend does not send it twice.
        "Idempotency-Key": idempotency_key,
    }
    status = None
    for attempt in range(MAX_TRIES):
        response, problem, status = None, "", None
        try:
            response = post(RESEND_URL, json=payload, headers=headers, timeout=TIMEOUT_SECONDS)
            status = response.status_code
            if 200 <= status < 300:
                log.info("Alert email sent to %s (%d job(s))", label, len(new_jobs))
                return True
            problem = f"HTTP {status}: {(response.text or '')[:200]}"
            # 409: Resend is still processing an earlier try with the same Idempotency-Key; wait and ask again.
            if status not in (409, 429) and status < 500:
                break  # a wrong key, sender or address will not fix itself; do not retry
        except Exception as error:
            # Usually the URL and reason only; a bad header value can echo the key, so it is masked.
            problem = f"{type(error).__name__}: {error}"
        problem = _mask(problem, api_key)
        if attempt < MAX_TRIES - 1:
            wait = _retry_wait(response, attempt)
            log.warning("Alert email try %d for %s failed (%s); trying again in %.0f s", attempt + 1, label,
                        problem, wait)
            sleep(wait)
    if status == 409:
        log.warning("Alert email for %s probably sent (Resend still processing the first try)", label)
        return True
    log.error("Alert email for %s NOT sent (%s)", label, _mask(problem, api_key))  # also after the break above
    return False

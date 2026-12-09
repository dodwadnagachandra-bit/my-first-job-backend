# Email alerts: builds ONE alert email (a user's new jobs, grouped by company) and sends it to one address through
# the Resend HTTP API, or through SMTP (e.g. a Gmail account with an App Password) when SMTP is configured
# (config.load_email_settings picks the method). Who gets which jobs, and when, is decided in
# watcher/email_alerts.py. Never raises into the run: a failed send is logged and reported as False (the jobs are
# already stored). Email addresses and secrets are never logged (the GitHub run logs are public); also not inside
# Resend's or smtplib's error texts.
import html
import logging
import math
import re
import smtplib
import ssl
import time
import uuid
from collections import OrderedDict
from email.message import EmailMessage
from email.utils import formatdate, parseaddr

import requests

log = logging.getLogger("watcher")

RESEND_URL = "https://api.resend.com/emails"
SMTP_SSL_PORT = 465  # SSL from the start; every other port uses STARTTLS
LOGIN_REFUSED_HINT = "Gmail refused the login: check SMTP_USER and the App Password"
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


def _mask(text, *secrets):
    """Hide the secrets (API key, SMTP password and user) and every email address in text that is about to be
    logged (safety net). Resend's refusal for the test sender, for example, names the account owner's address, and
    smtplib's errors name the refused recipient."""
    for secret in secrets:
        if secret:
            text = text.replace(secret, "***")
    return EMAIL_PATTERN.sub("***@***", text)


def _secrets(settings):
    return settings.get("api_key"), settings.get("smtp_password"), settings.get("smtp_user")


def send_email(to, new_jobs, settings, post=requests.post, sleep=time.sleep, idempotency_key=None, label="user",
               smtp_session=None):
    """Send one alert email with new_jobs ([(company_name, job)]) to the address `to`, through SMTP when
    settings["method"] is "smtp", else through Resend.
    idempotency_key: the same key for the same email (Resend then never sends it twice; with SMTP it becomes the
    Message-ID); default a new one. label: how the logs name the receiver (never the address).
    smtp_session: an SmtpSession shared by all emails of a run (one login); default a new one for this email.
    Returns True when sent (or Resend is still processing an earlier try), False when sending failed, None when
    alerts are off or there is nothing to send. Never raises."""
    if not new_jobs:
        return None
    if not settings:
        log.info("Email alerts are off (neither SMTP nor RESEND_API_KEY is set)")
        return None
    if not isinstance(to, str) or not to.strip():
        log.error("Alert email for %s NOT sent: no email address", label)
        return False
    key = idempotency_key or str(uuid.uuid4())
    try:
        if settings.get("method") == "smtp":
            if smtp_session is not None:
                return _send_smtp(to.strip(), new_jobs, settings, smtp_session, sleep, key, label)
            session = SmtpSession(settings)
            try:
                return _send_smtp(to.strip(), new_jobs, settings, session, sleep, key, label)
            finally:
                session.close()
        return _send(to.strip(), new_jobs, settings, post, sleep, key, label)
    except Exception as error:  # last safety net: the run must go on
        problem = _mask(f"{type(error).__name__}: {error}", *_secrets(settings))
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


# ---- SMTP (e.g. a Gmail account with an App Password; a stopgap until a domain is verified in Resend) ----

def build_message(to, new_jobs, sender, message_key):
    """The alert email as a MIME message: the same subject, text and HTML as the Resend email
    (multipart/alternative). The Message-ID comes from message_key (the batch id), so every try of the same email
    carries the same id."""
    message = EmailMessage()
    # A line break in a company name must not reach a header (header injection; the library would refuse it).
    message["Subject"] = " ".join(build_subject(new_jobs).split())
    message["From"] = sender
    message["To"] = to
    message["Date"] = formatdate(usegmt=True)
    address = parseaddr(sender)[1]
    domain = address.rpartition("@")[2] if "@" in address else "my-first-job.local"
    local_part = re.sub(r"[^A-Za-z0-9._-]", "", message_key or "")[:200] or uuid.uuid4().hex
    message["Message-ID"] = f"<{local_part}@{domain}>"
    message.set_content(build_text(new_jobs))
    message.add_alternative(build_html(new_jobs), subtype="html")
    return message


class SmtpSession:
    """One SMTP connection (one login) shared by all alert emails of a run. Port 465 = SSL from the start,
    any other port (587) = STARTTLS. After an error the connection is dropped and the next try connects again.
    `stopped` becomes True when sending cannot work for the rest of the run (the login was refused, or the server
    could not be reached at all); email_alerts.py then leaves the other emails for the next run."""

    def __init__(self, settings, smtp_ssl=smtplib.SMTP_SSL, smtp_plain=smtplib.SMTP):
        self.settings = settings
        self._smtp_ssl, self._smtp_plain = smtp_ssl, smtp_plain
        self._connection = None
        self.stopped = False
        self.stop_reason = ""
        self.failed_while_connecting = False  # where the last error happened (connect/login or sending)

    def _connect(self):
        host, port = self.settings["smtp_host"], self.settings["smtp_port"]
        context = ssl.create_default_context()  # checks the server's certificate and name
        if port == SMTP_SSL_PORT:
            connection = self._smtp_ssl(host, port, timeout=TIMEOUT_SECONDS, context=context)
        else:
            connection = self._smtp_plain(host, port, timeout=TIMEOUT_SECONDS)
        try:
            if port != SMTP_SSL_PORT:
                connection.starttls(context=context)  # never log in over an unencrypted connection
            connection.login(self.settings["smtp_user"], self.settings["smtp_password"])
        except BaseException:
            _close_quietly(connection)
            raise
        return connection

    def send(self, message, to):
        """Send one message to `to`; raises the smtplib/socket error when it fails."""
        self.failed_while_connecting = False
        if self._connection is None:
            self.failed_while_connecting = True
            self._connection = self._connect()
            self.failed_while_connecting = False
        try:
            # Envelope sender = the account itself (Gmail refuses others); the From header is settings["from"].
            self._connection.send_message(message, from_addr=self.settings["smtp_user"], to_addrs=[to])
        except smtplib.SMTPRecipientsRefused:
            raise  # smtplib already reset the transaction; the connection stays usable for the next email
        except BaseException:
            self.reset()
            raise

    def stop(self, reason):
        self.stopped, self.stop_reason = True, reason
        self.reset()

    def reset(self):
        if self._connection is not None:
            _close_quietly(self._connection)
            self._connection = None

    def close(self):
        self.reset()


def _close_quietly(connection):
    try:
        connection.quit()
    except Exception:
        try:
            connection.close()
        except Exception:
            pass


def _smtp_code(error):
    """The SMTP reply code inside an smtplib error, or None."""
    if isinstance(error, smtplib.SMTPRecipientsRefused):
        codes = [answer[0] for answer in (error.recipients or {}).values()
                 if isinstance(answer, tuple) and answer and isinstance(answer[0], int)]
        return max(codes) if codes else None
    code = getattr(error, "smtp_code", None)
    return code if isinstance(code, int) else None


def _smtp_problem_kind(error):
    """'login' (the server refused the login for good: stop the run), 'temporary' (try again) or 'permanent'."""
    code = _smtp_code(error)
    if code is not None and 400 <= code < 500:
        return "temporary"  # 421 busy, 450/451 try later, 454 temporary login problem
    if code is not None and code >= 500:
        return "login" if isinstance(error, smtplib.SMTPAuthenticationError) else "permanent"
    if isinstance(error, (smtplib.SMTPServerDisconnected, smtplib.SMTPConnectError)):
        return "temporary"
    if isinstance(error, smtplib.SMTPException):
        return "permanent"  # e.g. STARTTLS or login not offered by the server: will not fix itself
    if isinstance(error, OSError):
        return "temporary"  # timeout, connection refused or reset, DNS, TLS handshake
    return "permanent"


def _send_smtp(to, new_jobs, settings, session, sleep, message_key, label):
    secrets = _secrets(settings)
    if session.stopped:
        log.error("Alert email for %s NOT sent: email sending stopped earlier in this run", label)
        return False
    try:
        message = build_message(to, new_jobs, settings["from"], message_key)
    except Exception as error:  # a strange job value or address must not stop the run
        log.error("Could not build the alert email for %s: %s", label, _mask(f"{type(error).__name__}: {error}",
                                                                              *secrets))
        return False
    problem = ""
    for attempt in range(MAX_TRIES):
        try:
            session.send(message, to)
            log.info("Alert email sent to %s (%d job(s))", label, len(new_jobs))
            return True
        except Exception as error:
            kind = _smtp_problem_kind(error)
            problem = _mask(f"{type(error).__name__}: {error}", *secrets)
        if kind == "login":
            # Every other email would fail the same way, and repeated wrong logins can get the account locked.
            log.error(LOGIN_REFUSED_HINT)
            log.error("Alert email for %s NOT sent (%s); no more alert emails in this run", label, problem)
            session.stop("the email login was refused")
            return False
        if kind != "temporary":
            break  # a refused address or sender will not fix itself; do not retry
        if attempt < MAX_TRIES - 1:
            wait = RETRY_WAITS[min(attempt, len(RETRY_WAITS) - 1)]
            log.warning("Alert email try %d for %s failed (%s); trying again in %.0f s", attempt + 1, label,
                        problem, wait)
            sleep(wait)
    log.error("Alert email for %s NOT sent (%s)", label, problem)
    if session.failed_while_connecting:
        # The server could not be reached, or refused the connection or encryption: every other email would fail
        # (and wait) the same way, so they are left for the next run.
        session.stop("the email server could not be reached or refused the connection")
    return False

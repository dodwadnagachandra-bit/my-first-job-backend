# Phone push alerts: after a run, every app user who ticked a company with new jobs, or follows a role keyword that
# matches a new job's title (watcher/keywords.py), gets ONE notification per phone listing those jobs once each,
# sent through the Expo push service (https://docs.expo.dev/push-notifications/sending-notifications/).
# Who watches what: tables user_companies and user_keywords; phones: table push_tokens
# (database/migration_step11_push_tokens.sql, migration_step12_user_keywords.sql).
# Never raises into the run: problems are logged and counted (the jobs are already stored, the email already went).
# Expo first answers with "tickets" (accepted or not). Delivery "receipts" are not polled yet, so a phone that
# became invalid only after Expo accepted the message is noticed on a later run (DeviceNotRegistered ticket).
import logging
import math
import time
from collections import OrderedDict

import requests

from .keywords import title_matches_any

log = logging.getLogger("watcher")

EXPO_PUSH_URL = "https://exp.host/--/api/v2/push/send"
BATCH_SIZE = 100  # Expo accepts at most 100 messages per request
TIMEOUT_SECONDS = 20
MAX_TRIES = 3
RETRY_WAITS = (2, 5)  # seconds to wait before the 2nd and 3rd try
MAX_RETRY_AFTER = 30  # never wait longer than this, whatever Retry-After says
CHANNEL_ID = "job-alerts"  # Android notification channel; the app creates it (App/src/lib/push.ts)
MAX_LINES = 3  # job lines in the body of a notification with several jobs
MAX_TITLE = 80
MAX_BODY = 240


def _shorten(text, limit):
    text = " ".join(str(text or "").split())  # one line, no doubled spaces
    return text if len(text) <= limit else text[: limit - 3].rstrip() + "..."


def _safe_link(url):
    """Only http(s) links go to the phone; the app opens them in the browser."""
    url = (url or "").strip()
    return url if url.lower().startswith(("http://", "https://")) and " " not in url else ""


def build_message(jobs):
    """Title, body and data of the one notification for a user. jobs: [(company_name, job)], at least one."""
    companies = list(OrderedDict.fromkeys(name for name, _ in jobs))
    count = len(jobs)
    if count == 1:
        name, job = jobs[0]
        title = f"New job at {name}"
        line = job.title or "(no title)"
        if job.location:
            line += f" ({job.location})"
        body = _shorten(line, MAX_BODY)
        link = _safe_link(job.url)
        data = {"url": link} if link else {}  # tapping opens the job page
    else:
        one_company = len(companies) == 1
        title = f"{count} new jobs at {companies[0]}" if one_company else f"{count} new jobs"
        lines = []
        for name, job in jobs[:MAX_LINES]:
            line = job.title or "(no title)"
            lines.append(line if one_company else f"{line} - {name}")
        if count > MAX_LINES:
            lines.append(f"+{count - MAX_LINES} more")
        body = "\n".join(_shorten(line, MAX_BODY // MAX_LINES) for line in lines)
        if len(body) > MAX_BODY:
            body = body[: MAX_BODY - 3].rstrip() + "..."
        data = {}  # no single link: tapping opens the Jobs tab
    return {"title": _shorten(title, MAX_TITLE), "body": body, "data": data}


def users_for_job(company_id, job, watchers, keywords_by_user):
    """Users to alert about one job: they ticked its company OR its title matches one of their role keywords."""
    users = set(watchers.get(company_id, ()))
    for user_id, keywords in keywords_by_user.items():
        if user_id not in users and title_matches_any(job.title, keywords):
            users.add(user_id)
    return users


def jobs_for_users(alerts, watchers, keywords_by_user=None):
    """user_id -> [(company_name, job)] for every user to alert, each job once per user, in the run's order.
    alerts: [(company_id, company_name, job)]; watchers: company_id -> set of user_ids;
    keywords_by_user: user_id -> [role keywords]."""
    jobs_by_user = {}
    for company_id, name, job in alerts:
        for user_id in sorted(users_for_job(company_id, job, watchers, keywords_by_user or {})):
            jobs_by_user.setdefault(user_id, []).append((name, job))
    return jobs_by_user


def build_messages(jobs_by_user, tokens):
    """One Expo message per phone. jobs_by_user: from jobs_for_users; tokens: [{token, user_id}]."""
    messages = []
    seen = set()
    for row in tokens:
        token, user_id = row.get("token"), row.get("user_id")
        if not token or token in seen or user_id not in jobs_by_user:
            continue
        seen.add(token)
        content = build_message(jobs_by_user[user_id])
        messages.append({
            "to": token,
            "title": content["title"],
            "body": content["body"],
            "data": content["data"],
            "sound": "default",
            "priority": "high",
            "channelId": CHANNEL_ID,
        })
    return messages


def _retry_wait(response, attempt):
    """Seconds to wait before the next try: Retry-After when given (capped), else the fixed list."""
    default = RETRY_WAITS[min(attempt, len(RETRY_WAITS) - 1)]
    if response is None:
        return default
    try:
        value = float(response.headers.get("Retry-After", default))
    except (TypeError, ValueError):
        return default
    if not math.isfinite(value):
        return default
    return min(max(value, 0), MAX_RETRY_AFTER)


def _mask(text, secret):
    return text.replace(secret, "***") if secret else text


def _post_batch(batch, headers, secret, post, sleep):
    """Sends one batch. Returns the list of tickets (same order as batch), or None when it failed."""
    problem = ""
    for attempt in range(MAX_TRIES):
        response, retry = None, False
        try:
            response = post(EXPO_PUSH_URL, json=batch, headers=headers, timeout=TIMEOUT_SECONDS)
            status = response.status_code
            if 200 <= status < 300:
                tickets = (response.json() or {}).get("data")
                if isinstance(tickets, list):
                    return tickets
                problem = f"HTTP {status} without tickets: {(response.text or '')[:200]}"
            else:
                problem = f"HTTP {status}: {(response.text or '')[:200]}"
                retry = status == 429 or status >= 500  # a wrong token or message will not fix itself
        except requests.exceptions.ConnectionError as error:
            # Usually the request did not get through (no network, DNS, refused), so trying again is safe.
            # A read timeout is NOT retried: Expo may already have sent the batch.
            problem, retry = f"{type(error).__name__}: {error}", True
        except Exception as error:
            problem = f"{type(error).__name__}: {error}"
        problem = _mask(problem, secret)
        if not retry or attempt == MAX_TRIES - 1:
            break
        wait = _retry_wait(response, attempt)
        log.warning("Push alert try %d failed (%s); trying again in %.0f s", attempt + 1, problem, wait)
        sleep(wait)
    log.error("Push alerts NOT sent to %d phone(s) (%s)", len(batch), problem)
    return None


def send_push(alerts, repo, settings, post=requests.post, sleep=time.sleep):
    """Send the run's push alerts. alerts: [(company_id, company_name, job)].
    Returns None when push is off or there is nothing to send, False when the phones could not be read,
    else a dict {phones, sent, failed, removed}. Never raises."""
    if not alerts:
        return None
    if not settings:
        log.info("Push alerts are off (PUSH_ALERTS=off)")
        return None
    try:
        return _send(alerts, repo, settings, post, sleep)
    except Exception as error:  # last safety net: the run must go on
        problem = _mask(f"{type(error).__name__}: {error}", settings.get("access_token"))
        log.error("Push alerts NOT sent (%s). The new jobs are stored but these alerts are lost.", problem)
        return False


def _send(alerts, repo, settings, post, sleep):
    try:
        keywords_by_user = repo.get_keyword_watchers()
    except Exception as error:
        # Role keywords are an extra; without them (migration step 12 not applied yet) company alerts still go.
        log.warning("Push alerts: role keywords not read (%s: %s); is database/migration_step12_user_keywords.sql "
                    "applied? Alerting company watchers only.", type(error).__name__, error)
        keywords_by_user = {}
    result = {"phones": 0, "sent": 0, "failed": 0, "removed": 0}
    try:
        watchers = repo.get_company_watchers({company_id for company_id, _, _ in alerts})
    except Exception as error:
        log.error("Push alerts NOT sent: could not read who chose which company (%s: %s).",
                  type(error).__name__, error)
        return False
    try:
        jobs_by_user = jobs_for_users(alerts, watchers, keywords_by_user)
    except Exception as error:  # a strange job value must not stop the run
        log.error("Could not work out who to alert: %s", error)
        return False
    try:
        tokens = repo.get_push_tokens(jobs_by_user.keys()) if jobs_by_user else []
    except Exception as error:
        # Most likely database/migration_step11_push_tokens.sql is not applied yet.
        log.error("Push alerts NOT sent: could not read the phones (%s: %s). "
                  "Is database/migration_step11_push_tokens.sql applied?", type(error).__name__, error)
        return False
    try:
        messages = build_messages(jobs_by_user, tokens)
    except Exception as error:  # a strange job value must not stop the run
        log.error("Could not build the push alerts: %s", error)
        return False
    result["phones"] = len(messages)
    if not messages:
        log.info("Push alerts: no phone watches the companies with new jobs")
        return result

    secret = settings.get("access_token")
    headers = {"Accept": "application/json", "Content-Type": "application/json"}
    if secret:
        headers["Authorization"] = f"Bearer {secret}"
    gone = []
    errors = {}
    for start in range(0, len(messages), BATCH_SIZE):
        batch = messages[start : start + BATCH_SIZE]
        tickets = _post_batch(batch, headers, secret, post, sleep)
        if tickets is None:
            result["failed"] += len(batch)
            continue
        if len(tickets) != len(batch):
            log.warning("Expo answered %d tickets for %d push messages", len(tickets), len(batch))
        for index, message in enumerate(batch):
            ticket = tickets[index] if index < len(tickets) and isinstance(tickets[index], dict) else {}
            if ticket.get("status") == "ok":
                result["sent"] += 1
                continue
            result["failed"] += 1
            details = ticket.get("details") if isinstance(ticket.get("details"), dict) else {}
            kind = details.get("error") or ticket.get("message") or "no ticket"
            errors[kind] = errors.get(kind, 0) + 1
            if details.get("error") == "DeviceNotRegistered":
                gone.append(message["to"])  # the app was uninstalled or its token is no longer valid
    for kind, count in errors.items():
        log.warning("Push alert not accepted for %d phone(s): %s", count, _mask(str(kind)[:200], secret))
    if gone:
        try:
            repo.delete_push_tokens(gone)
            result["removed"] = len(set(gone))
        except Exception as error:
            log.error("Could not remove %d old phone(s) from push_tokens: %s", len(set(gone)), error)
    log.info("Push alerts: %d of %d phone(s) accepted by Expo", result["sent"], result["phones"])
    return result

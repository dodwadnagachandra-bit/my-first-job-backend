import logging
import os

from dotenv import load_dotenv


def load_settings():
    load_dotenv()
    url = os.environ.get("SUPABASE_URL")
    key = os.environ.get("SUPABASE_SECRET_KEY")
    if not url or not key:
        raise RuntimeError(
            "Missing SUPABASE_URL or SUPABASE_SECRET_KEY. "
            "Copy .env.example to .env and fill in both values."
        )
    max_age_days = int(os.environ.get("MAX_AGE_DAYS", "2"))
    return url, key, max_age_days


def _names(variable):
    """Turn 'workday, lever' from an environment variable into {'workday', 'lever'}."""
    return {name.strip().lower() for name in os.environ.get(variable, "").split(",") if name.strip()}


DEFAULT_ALERT_FROM = "My First Job <onboarding@resend.dev>"
DEFAULT_EMAIL_ALERT_MINUTES = 60  # at most one alert email per user per this many minutes
DEFAULT_EMAIL_DAILY_LIMIT = 90  # emails in 24 hours, all users and machines together (Resend free tier: 100)


def _whole_number(variable, default, minimum):
    """An environment variable as a whole number >= minimum; empty or wrong gives the default (with a warning)."""
    text = os.environ.get(variable, "").strip()
    if not text:
        return default
    try:
        return max(int(text), minimum)
    except ValueError:
        logging.getLogger("watcher").warning("%s=%r is not a whole number; using %d", variable, text, default)
        return default


def load_email_settings():
    """Settings for the per-user alert emails (watcher/email_alerts.py), or None (email alerts off) when
    RESEND_API_KEY is empty. Each app user gets their own matching jobs at their sign-in address, at most one email
    per EMAIL_ALERT_MINUTES (default 60, at least 1), and all runs together stop at EMAIL_DAILY_LIMIT emails in
    24 hours (default 90; 0 = send none). ALERT_EMAIL_TO is no longer used."""
    load_dotenv()
    log = logging.getLogger("watcher")
    if os.environ.get("ALERT_EMAIL_TO", "").strip():
        log.info("ALERT_EMAIL_TO is no longer used: every app user now gets their own alert emails")
    api_key = os.environ.get("RESEND_API_KEY", "").strip()
    if not api_key:
        return None
    # A key with spaces or hidden characters inside (bad paste) would make requests fail with an error that
    # repeats the whole key. Turn alerts off instead; never log the key itself.
    if any(char.isspace() or not char.isprintable() for char in api_key):
        log.error("Email alerts are off: RESEND_API_KEY contains spaces or hidden characters. Paste it again.")
        return None
    sender = os.environ.get("ALERT_EMAIL_FROM", "").strip() or DEFAULT_ALERT_FROM
    return {
        "api_key": api_key,
        "from": sender,
        "cooldown_minutes": _whole_number("EMAIL_ALERT_MINUTES", DEFAULT_EMAIL_ALERT_MINUTES, 1),
        "daily_limit": _whole_number("EMAIL_DAILY_LIMIT", DEFAULT_EMAIL_DAILY_LIMIT, 0),
    }


PUSH_OFF_WORDS = {"off", "0", "false", "no"}


def load_push_settings():
    """Settings for phone push alerts (Expo push service), or None when PUSH_ALERTS=off.
    On by default: Supabase is always configured for a run, and with no app users nothing is sent.
    EXPO_ACCESS_TOKEN is optional; it is only needed when "enhanced push security" is on in the Expo project."""
    load_dotenv()
    if os.environ.get("PUSH_ALERTS", "").strip().lower() in PUSH_OFF_WORDS:
        return None
    token = os.environ.get("EXPO_ACCESS_TOKEN", "").strip()
    if token and any(char.isspace() or not char.isprintable() for char in token):
        logging.getLogger("watcher").error(
            "Push alerts are off: EXPO_ACCESS_TOKEN contains spaces or hidden characters. Paste it again."
        )
        return None
    return {"access_token": token or None}


def load_ats_filters():
    """ONLY_ATS limits a run to those systems; SKIP_ATS leaves those systems out."""
    return _names("ONLY_ATS"), _names("SKIP_ATS")


DEFAULT_WORKDAY_BACKUP_MINUTES = 45


def load_workday_backup_minutes():
    """WORKDAY_BACKUP_MINUTES: a run skips a Workday or government (PSU) company that a Supabase Edge checker
    (workday-checker, psu-checker) fully checked within this many minutes (the PC is then only the backup).
    0 = never skip. Default 45; a wrong value gives the default. (The name is older than the PSU checker.)"""
    load_dotenv()
    text = os.environ.get("WORKDAY_BACKUP_MINUTES", "").strip()
    if not text:
        return DEFAULT_WORKDAY_BACKUP_MINUTES
    try:
        return max(int(text), 0)
    except ValueError:
        logging.getLogger("watcher").warning(
            "WORKDAY_BACKUP_MINUTES=%r is not a whole number; using %d", text, DEFAULT_WORKDAY_BACKUP_MINUTES)
        return DEFAULT_WORKDAY_BACKUP_MINUTES

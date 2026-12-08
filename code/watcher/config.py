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


def load_email_settings():
    """Settings for the alert email, or None (alerts off) when RESEND_API_KEY or ALERT_EMAIL_TO is empty.
    ALERT_EMAIL_TO may hold several addresses separated by commas."""
    load_dotenv()
    api_key = os.environ.get("RESEND_API_KEY", "").strip()
    to = [address.strip() for address in os.environ.get("ALERT_EMAIL_TO", "").split(",") if address.strip()]
    if not api_key or not to:
        return None
    # A key with spaces or hidden characters inside (bad paste) would make requests fail with an error that
    # repeats the whole key. Turn alerts off instead; never log the key itself.
    if any(char.isspace() or not char.isprintable() for char in api_key):
        logging.getLogger("watcher").error(
            "Email alerts are off: RESEND_API_KEY contains spaces or hidden characters. Paste it again."
        )
        return None
    sender = os.environ.get("ALERT_EMAIL_FROM", "").strip() or DEFAULT_ALERT_FROM
    return {"api_key": api_key, "to": to, "from": sender}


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

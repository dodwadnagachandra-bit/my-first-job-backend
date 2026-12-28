import logging
import os
from email.utils import parseaddr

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


DEFAULT_ALERT_FROM = "My First Job <onboarding@resend.dev>"  # Resend's test sender
DEFAULT_SENDER_NAME = "My First Job"  # with SMTP the default From is "My First Job <SMTP_USER>"
DEFAULT_SMTP_PORT = 465  # SSL from the start (Gmail); 587 = STARTTLS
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


def _has_bad_characters(text):
    return any(char.isspace() or not char.isprintable() for char in text)


def _smtp_port(log):
    """SMTP_PORT as a port number; empty gives 465 (SSL, Gmail), a wrong value gives 465 with a warning."""
    text = os.environ.get("SMTP_PORT", "").strip()
    if not text:
        return DEFAULT_SMTP_PORT
    try:
        port = int(text)
    except ValueError:
        port = 0
    if not 1 <= port <= 65535:
        log.warning("SMTP_PORT=%r is not a port number; using %d", text, DEFAULT_SMTP_PORT)
        return DEFAULT_SMTP_PORT
    return port


def _smtp_settings(log):
    """The SMTP part of the email settings, or None when SMTP is not (fully or correctly) configured.
    Never logs the password, the user or any address."""
    host = os.environ.get("SMTP_HOST", "").strip()
    user = os.environ.get("SMTP_USER", "").strip()
    # Google shows App Passwords in groups of four ("abcd efgh ijkl mnop") and they are often pasted that way.
    password = "".join(os.environ.get("SMTP_PASSWORD", "").split())
    if not (host and user and password):
        if host or user or password:  # some set, some empty: probably a forgotten secret
            log.warning("SMTP email is not used: SMTP_HOST, SMTP_USER and SMTP_PASSWORD must all be set")
        return None
    if _has_bad_characters(host) or _has_bad_characters(user) or not password.isprintable():
        log.error("SMTP email is not used: SMTP_HOST, SMTP_USER or SMTP_PASSWORD contains spaces or hidden "
                  "characters. Paste them again.")
        return None
    sender = os.environ.get("ALERT_EMAIL_FROM", "").strip()
    if not sender:
        sender = f"{DEFAULT_SENDER_NAME} <{user}>"
    elif parseaddr(sender)[1].strip().lower() != user.lower():
        # Gmail replaces a From address that is not the signed-in account (or one of its verified aliases).
        log.warning("ALERT_EMAIL_FROM is not the SMTP_USER account: Gmail will probably show the SMTP_USER address "
                    "as the sender instead")
    return {"method": "smtp", "smtp_host": host, "smtp_port": _smtp_port(log), "smtp_user": user,
            "smtp_password": password, "from": sender}


def load_email_settings():
    """Settings for the per-user alert emails (watcher/email_alerts.py), or None (email alerts off).
    Sending method: "smtp" when SMTP_HOST, SMTP_USER and SMTP_PASSWORD are all set (e.g. a Gmail account with an
    App Password; wins over Resend), else "resend" when RESEND_API_KEY is set, else email alerts are off.
    Each app user gets their own matching jobs at their sign-in address, at most one email per EMAIL_ALERT_MINUTES
    (default 60, at least 1), and all runs together stop at EMAIL_DAILY_LIMIT emails in 24 hours (default 90;
    0 = send none). ALERT_EMAIL_TO is no longer used."""
    load_dotenv()
    log = logging.getLogger("watcher")
    if os.environ.get("ALERT_EMAIL_TO", "").strip():
        log.info("ALERT_EMAIL_TO is no longer used: every app user now gets their own alert emails")
    settings = _smtp_settings(log)
    if settings is None:
        api_key = os.environ.get("RESEND_API_KEY", "").strip()
        if not api_key:
            return None
        # A key with spaces or hidden characters inside (bad paste) would make requests fail with an error that
        # repeats the whole key. Turn alerts off instead; never log the key itself.
        if _has_bad_characters(api_key):
            log.error("Email alerts are off: RESEND_API_KEY contains spaces or hidden characters. Paste it again.")
            return None
        sender = os.environ.get("ALERT_EMAIL_FROM", "").strip() or DEFAULT_ALERT_FROM
        settings = {"method": "resend", "api_key": api_key, "from": sender}
    settings["cooldown_minutes"] = _whole_number("EMAIL_ALERT_MINUTES", DEFAULT_EMAIL_ALERT_MINUTES, 1)
    settings["daily_limit"] = _whole_number("EMAIL_DAILY_LIMIT", DEFAULT_EMAIL_DAILY_LIMIT, 0)
    return settings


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


def load_company_filters():
    """ALSO_COMPANIES: companies checked in addition to the systems in ONLY_ATS (for sites that refuse GitHub's
    servers but not the PC). SKIP_COMPANIES: companies this run leaves out. Both: the exact names from the companies
    table, any case, separated by commas; empty = no change. Returns two lists of names as written."""
    def names(variable):
        return list(dict.fromkeys(name.strip() for name in os.environ.get(variable, "").split(",") if name.strip()))
    return names("ALSO_COMPANIES"), names("SKIP_COMPANIES")


DEFAULT_WORKDAY_BACKUP_MINUTES = 45


def load_workday_backup_minutes():
    """WORKDAY_BACKUP_MINUTES: a run skips a Workday company that the Supabase Edge checker (workday-checker) fully
    checked within this many minutes (the PC is then only the backup). 0 = never skip. Default 45; a wrong value gives
    the default."""
    load_dotenv()
    return _whole_number("WORKDAY_BACKUP_MINUTES", DEFAULT_WORKDAY_BACKUP_MINUTES, 0)


DEFAULT_PSU_BACKUP_MINUTES = 120


def load_psu_backup_minutes():
    """PSU_BACKUP_MINUTES: the same for government (PSU) companies and psu-checker, which checks each about once an
    hour (Workday companies: every half hour). 0 = never skip. Default 120, so one missed turn is no reason yet."""
    load_dotenv()
    return _whole_number("PSU_BACKUP_MINUTES", DEFAULT_PSU_BACKUP_MINUTES, 0)

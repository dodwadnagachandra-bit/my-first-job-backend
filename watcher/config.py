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


def load_ats_filters():
    """ONLY_ATS limits a run to those systems; SKIP_ATS leaves those systems out."""
    return _names("ONLY_ATS"), _names("SKIP_ATS")

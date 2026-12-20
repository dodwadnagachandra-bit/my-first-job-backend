# Keeps personal data out of the run logs (the GitHub run logs are public). Used by run_once.py.
# 1. The HTTP library under supabase-py logs every database address at INFO, and some addresses contain whole user
#    ids or phone tokens (e.g. push_tokens?user_id=in.(...)): those lines are switched off.
# 2. Safety net: every log line, also error texts and tracebacks, is cleaned of ids (UUIDs), Expo push tokens and
#    email addresses before it is written.
import logging
import re

LOG_FORMAT = "%(asctime)s %(levelname)s %(message)s"
NOISY_LOGGERS = ("httpx", "httpcore")

# In web addresses [ ] and @ are written as %5B %5D and %40.
# The email parts have a longest length (64 and 255, as in the email standard): without it one very long unbroken
# text takes minutes to check. The part after the @ also allows no %, so a long row of %40 stays quick too.
_PATTERNS = (
    (re.compile(r"(?:Exponent|Expo)PushToken(?:\[|%5B).*?(?:\]|%5D|(?=\s)|$)", re.IGNORECASE), "<phone>"),
    (re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.IGNORECASE), "<id>"),
    (re.compile(r"[^\s@()<>\"',;:=&?/]{1,64}(?:@|%40)[\w.-]{1,255}\.[a-z]{2,}", re.IGNORECASE), "<email>"),
)


def redact(text):
    """text without ids, phone tokens and email addresses."""
    for pattern, replacement in _PATTERNS:
        text = pattern.sub(replacement, text)
    return text


class PrivateFormatter(logging.Formatter):
    """The normal log format, cleaned by redact() (the traceback is part of the formatted text)."""

    def format(self, record):
        return redact(super().format(record))


def setup_logging(level=logging.INFO):
    logging.basicConfig(level=level, format=LOG_FORMAT)
    for handler in logging.getLogger().handlers:
        handler.setFormatter(PrivateFormatter(LOG_FORMAT))
    for name in NOISY_LOGGERS:
        logging.getLogger(name).setLevel(logging.WARNING)

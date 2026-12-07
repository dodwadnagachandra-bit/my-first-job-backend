# "My roles" matching for push alerts: does a job title match a keyword a user follows (table user_keywords)?
# THE SAME RULE as App/src/lib/keywords.ts and the database filter built there (keep all in step):
# * A keyword is 2-40 characters: letters A-Z, digits, spaces and + # . / & - (nothing else).
# * Every word of the keyword (split at spaces) must appear in the title as a WHOLE word, ignoring case, in any
#   order. Word boundaries: start/end of the title or any character that is not a letter, digit or underscore.
# * A keyword word ending in a letter may carry the ending "s", "es" or "ship" (plurals, "Internship");
#   a word ending in another character ("C++") must match exactly.
#   "Intern" matches "Interns", "Internship", "Summer Intern-2026", not "International"; "SDE" matches "SDE-1",
#   "SDEs-lead", not "SDET"; "HR" matches "HR Executive", not "Chrome"; "RTL design" matches "Design Engineer RTL".
import re

MIN_LENGTH = 2
MAX_LENGTH = 40
ALLOWED = re.compile(r"^[A-Za-z0-9 +#./&-]+$")
SUFFIX = r"(?:s|es|ship)?"


def normalize_keyword(value):
    """Trimmed keyword with single spaces, or None when it is not a valid keyword."""
    if not isinstance(value, str):
        return None
    clean = " ".join(value.split())
    if not MIN_LENGTH <= len(clean) <= MAX_LENGTH or not ALLOWED.match(clean):
        return None
    return clean


def _word_pattern(word):
    # (?:^|\W) ... (?=$|\W): whole word; \W is any character that is not a letter, digit or underscore.
    suffix = SUFFIX if re.search(r"[A-Za-z]$", word) else ""
    return re.compile(r"(?:^|\W)" + re.escape(word) + suffix + r"(?=$|\W)", re.IGNORECASE)


_cache = {}


def title_matches(title, keyword):
    clean = normalize_keyword(keyword)
    if not isinstance(title, str) or clean is None:
        return False
    patterns = _cache.get(clean.lower())
    if patterns is None:
        patterns = _cache[clean.lower()] = [_word_pattern(word) for word in clean.split(" ")]
    return all(pattern.search(title) for pattern in patterns)


def title_matches_any(title, keywords):
    return any(title_matches(title, keyword) for keyword in keywords)

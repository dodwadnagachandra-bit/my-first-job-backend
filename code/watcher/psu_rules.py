# Simple rules that pick facts out of a recruitment notice: last date, number of posts, qualification, age limit.
# No guessing: when a fact is not clearly written, the function returns None (or an empty list).
import re
from datetime import date, timedelta, timezone

INDIA_TIME = timezone(timedelta(hours=5, minutes=30))

MONTHS = {name: number for number, name in enumerate(
    ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), start=1)}
MONTH = (r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sept?(?:ember)?|"
         r"oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)")
YEAR = r"(?:20\d\d|(?:2[4-9]|3\d)(?!\s?:))(?!\d)"  # 2026 or 26, but not the hour in '10 Dec, 24:00'
DATE = (
    r"(?:(?<!\d)\d{4}-\d{1,2}-\d{1,2}(?!\d)"  # 2026-12-10
    rf"|(?<!\d)\d{{1,2}}\s?[./-]\s?\d{{1,2}}\s?[./-]\s?{YEAR}"  # 10.12.2026
    rf"|(?<!\d)\d{{1,2}}\s?(?:st|nd|rd|th)?[\s.,/-]{{0,3}}(?:of\s+)?{MONTH}[\s.,/'-]{{0,3}}{YEAR}"  # 10th Dec, 2026
    rf"|\b{MONTH}\.?\s+\d{{1,2}}(?:st|nd|rd|th)?,?\s+20\d\d(?!\d))"  # December 10, 2026
)
# Up to 140 characters may stand between the words 'last date' and the date itself. They may not reach into the next
# table cell or sentence, or hold a word that shows the date is about something else.
GAP = (r"(?:(?!\||[.;]\s+[a-z]|\b(?:start|opening|begin|commenc|interview|exam|test|birth|age\b|crucial|publi|post(?:ed|ing)\b|"
       r"validity|valid\s+(?:up\s*to|till|until)\b|upload|update|dated?\b|adv(?:ertise|t)|issue|notif|days\b|degree|complet|earlier|previous|original|old\b|"
       + MONTH + r"\b)|" + DATE + r").){0,140}?")
LAST_DATE_WORDS = (
    r"(?:last\s+date(?!\W+(?:and\s+time\W+)?(?:(?:of|for|to)\W+)?(?:\w+\W+){0,2}?(?:payment|pay|fees?|remit\w*|hard|print\w*)\b)|"
    r"closing\s+of\s+(?:on-?line|submission|application|registration)|closing\s+date|due\s+date|"
    r"end\s+(?:date|dt)|date\s+of\s+clos(?:ing|ure)|"
    r"(?:appl(?:y|ications?|ied)|submit(?:ted)?|submission|reach|received)\b"
    r"(?:(?!issued|certificat|born|acqui|pass|qualif|have\b|degree|complet|obtain|possess|result|experience|years|\bage\b)"
    r"[^.;|]){0,120}?(?:on\s+or\s+before|latest\s+by|not\s+later\s+than))"
)
LAST_DATE = re.compile(LAST_DATE_WORDS + GAP + f"({DATE})", re.IGNORECASE | re.DOTALL)
# 'Applications will be accepted online only from 06 OCT (1100 HRS) to 21 OCT 26'
ACCEPTED = re.compile(r"\bapplications?\b[^.;|]{0,40}?\baccepted\b[^.;|]{0,30}?\bfrom\b(?:" + DATE + r"|[^.;|]){0,60}?\bto\s+"
                      + f"({DATE})", re.IGNORECASE | re.DOTALL)
SECOND_DATE = re.compile(r"[^\w|]*(?:(?:now|new|to|till|until|up|upto|and|or|is)\W+){0,3}" + DATE, re.IGNORECASE)
CUT_OFF = re.compile(r"cut[\s-]*off|eligibility", re.IGNORECASE)  # 'Cut off date for age will be the last date i.e. ...'
ON_OR_BEFORE = re.compile(r"on\s+or\s+before|latest\s+by|not\s+later\s+than", re.IGNORECASE)
# 'Application fee must be submitted on or before ...', but 'application and fee' is about the application too
OTHER_DEADLINE = re.compile(r"\bmarks\b|declar|(?<!\band\s)(?<!\bwith\s)\bfees?\b", re.IGNORECASE)
GATE_EXAM = re.compile(r"GOAPS|late\s+fee", re.IGNORECASE)  # the last date to register for the GATE exam itself

# A last date that was moved: 'extended to 15.12.2026', 'extended from 01.12.2026 to 15.12.2026', 'Date Extended: ...'
MOVED = re.compile(r"\b(?:extended|extension(?!\W+(?:etc|period|on|may|should|of\W+contract)\b)|"
                   r"revised(?=\W+(?:to|till|until|up|upto|from|by|last|closing|due|date|\d))|"
                   r"changed|postponed|shifted)\b", re.IGNORECASE)
NEW_DATE = re.compile(
    r"\W+(?:(?:further|up|upto|to|till|until|by|now|is|of|for|the|last|closing|due|date|submission|receipt|online|"
    rf"applications?|registration|apply)\W+){{0,9}}(from\W+)?({DATE})(?:\W+(?:up\s*)?(?:to|till|until)\W+({DATE}))?",
    re.IGNORECASE)
APPLYING = re.compile(r"last\s+date|clos(?:ing|ure)|due\s+date|end\s+(?:date|dt)|\bapplications?\b|submission|registration",
                      re.IGNORECASE)
MOVED_DATE = re.compile(r"\W+(?:(?:of|the|in)\W+)*(?:last|closing|due)?\W*date\b", re.IGNORECASE)  # 'Extended last date'
NOT_APPLYING = re.compile(r"\bfees?\b|remit|contract|tenure|training|engagement|appointment|period|term\b|validity|service|relax|facilit",
                          re.IGNORECASE)

TOTAL_POSTS = re.compile(
    r"total\s+(?:(?:number|no\.?|nos\.?)\s*of\s+)?(?:posts?|vacanc(?:y|ies)|seats?)\s*[:=–-]?\s*(\d{1,5})(?!\d|[./-]\d)"
    r"|total\s*[:=–-]?\s*(\d{1,5})\s+(?:posts|vacancies|seats)\b"
    r"|(?:number|no\.?|nos\.?)\s*of\s+(?:posts?|vacanc(?:y|ies))\s*[:=–-]\s*(\d{1,5})(?!\d|[./-]\d)", re.IGNORECASE)
HEAD_LETTERS = 3000  # further down, '2 posts' may be only a part of the total
PLAIN_POSTS = re.compile(
    r"(?<![\d./-])(\d{1,5})\s*(?:\([a-z\s-]{2,30}\)\s*)?(?:posts|vacancies)\b"
    r"(?!\s+(?:is|are|reserved|for\s+(?:sc|st|obc|pw)))",
    re.IGNORECASE)

# Names that contain 'Electronics' but say nothing about the qualification.
COMPANY_NAMES = re.compile(
    r"bharat\s+electronics|electronics\s+corp\w*\.?\s+of|(?:ministry|department|dept\.?)\s+of\s+electronics|"
    r"electronics?\s+(?:city|niketan|complex|factory)|electronics\s+(?:and|&)\s+radar|"
    r"(?:professional|strategic|industrial|consumer|power|defence|opto)[\s-]*electronics|electronics?\s+mechanic", re.IGNORECASE)
QUALIFICATIONS = (
    ("B.E/B.Tech", re.compile(
        r"\bB\.\s?E\b|\bB\.?\s?Tech|\bBE\s*/|bachelor\S*\s+(?:degree\s+)?(?:of|in)\s+(?:engineering|technology)|"
        r"engineering\s+graduate|degree\s+in\s+engineering", re.IGNORECASE)),
    ("Electronics/ECE", re.compile(r"electronics|\bECE\b|\bE\s?&\s?C\b", re.IGNORECASE)),
    ("GATE score", re.compile(
        r"\bGATE\b[\s–-]*(?:20\d\d|scores?|exam)|(?:through|valid|thru)\s+GATE\b|Graduate\s+Aptitude\s+Test\s+in\s+Engineering")),
    ("Diploma", re.compile(r"\bdiploma\b", re.IGNORECASE)),
)

AGE = re.compile(
    r"(?:(?:upper|maximum)\s+age(?:\s+limit)?|age\s+limit)"
    r"(?:(?!relax|experience|service|widow|minimum|disab|\bSC\b|\bST\b|\bOBC|PwB?D|\d\d\s*(?:years|yrs)).){0,110}?"
    r"(?<!\d)(\d\d)\s*(?:years|yrs)", re.IGNORECASE | re.DOTALL)


def parse_date(text):
    """Turn '10.12.2026', '10.12.26', '10th December, 2026', 'Dec 10, 2026' or '2026-12-10' into a date, or None."""
    numbers = [int(number) for number in re.findall(r"\d+", text)]
    month = re.search(MONTH, text, re.IGNORECASE)
    if month:
        numbers.insert(1, MONTHS[month.group()[:3].lower()])
    if len(numbers) != 3:
        return None
    year, middle, day = numbers if numbers[0] > 31 else reversed(numbers)  # Indian notices write day.month.year
    try:
        return date(year if year > 99 else 2000 + year, middle, day)
    except ValueError:  # for example 31.02.2026
        return None


def _moved_dates(text):
    """(the new last dates after an extension, True when an extension is mentioned without a clear new date)"""
    dates, unclear = set(), False
    for word in MOVED.finditer(text):
        before = text[max(0, word.start() - 120):word.start()]
        sentence = re.split(r"[.;|]\s", before)[-1]
        if not MOVED_DATE.match(text, word.end()) and not APPLYING.search(sentence):
            if NOT_APPLYING.search(sentence) or not APPLYING.search(before):
                continue  # 'the training may be extended'
        new = NEW_DATE.match(text, word.end())
        day = parse_date(new.group(3) or new.group(2)) if new else None
        if day and (new.group(3) or not new.group(1)):
            dates.add(day)
        else:
            unclear = True  # 'extended by two weeks'
    return dates, unclear


def read_last_date(text):
    """The last date to apply as 'YYYY-MM-DD', '' when one is mentioned but unclear, or None when there is none.

    A wrong date in the past would hide a live opening, so every doubt gives ''.
    """
    moved, unclear = _moved_dates(text)
    dates, doubtful = set(), set()
    for match in LAST_DATE.finditer(text):
        day = parse_date(match.group(1))
        if not day or GATE_EXAM.search(text[max(0, match.start() - 80):match.end()]):
            continue
        sentence = re.split(r"[.;|]\s", text[max(0, match.start() - 80):match.start()])[-1] + match.group()
        if CUT_OFF.search(sentence) or (ON_OR_BEFORE.search(match.group()) and OTHER_DEADLINE.search(sentence)):
            doubtful.add(day)
            continue
        dates.add(day)
        if not moved and SECOND_DATE.match(text, match.end()):
            unclear = True  # 'Last date 01.12.2026 / 15.12.2026'
    dates.update(day for day in (parse_date(match.group(1)) for match in ACCEPTED.finditer(text)) if day)
    if unclear or (moved and max(dates | moved) not in moved) or (not moved and len(dates) > 1):
        return ""
    found = moved or dates
    if found and doubtful and max(doubtful) > max(found):
        return ""  # the later date may be the real one
    return max(found).isoformat() if found else None


def find_last_date(text):
    """The last date to apply as 'YYYY-MM-DD', or None when it is missing or unclear."""
    return read_last_date(text) or None


def has_passed(last_date, now):
    """True when the last date ('YYYY-MM-DD' or None) is before today in India."""
    return bool(last_date) and last_date < now.astimezone(INDIA_TIME).date().isoformat()


def find_posts(text):
    """Total number of posts, only when the notice gives exactly one number."""
    for pattern, part in ((TOTAL_POSTS, text), (PLAIN_POSTS, text[:HEAD_LETTERS])):
        numbers = {int(next(filter(None, match.groups()))) for match in pattern.finditer(part)}
        numbers = {number for number in numbers if number and not 1950 <= number <= 2050}  # 'Act 2016 posts'
        if numbers:
            return numbers.pop() if len(numbers) == 1 else None
    return None


def find_qualifications(text):
    """Which qualifications (the ones that matter to an engineering graduate) the notice mentions."""
    text = COMPANY_NAMES.sub(" ", text)
    return [name for name, pattern in QUALIFICATIONS if pattern.search(text)]


def find_age_limits(text):
    """Upper age limits in years, for example [28] or [32, 40, 45] when it depends on the post."""
    ages = set()
    for match in AGE.finditer(text):
        before = text[max(0, match.start() - 18):match.start()].lower()
        if "relax" not in before and 18 <= int(match.group(1)) <= 70:
            ages.add(int(match.group(1)))
    return sorted(ages)


def with_last_date(details, last_date):
    """Put the last date in front of the other facts, replacing an older one."""
    facts = [fact for fact in (details or "").split(" | ") if fact and not fact.startswith("Last date to apply")]
    if last_date:
        facts.insert(0, f"Last date to apply: {date.fromisoformat(last_date):%d %b %Y}")
    return " | ".join(facts)


def summarise(text, last_date=None):
    """One line with the facts that were clearly found, or '' when there are none."""
    facts = []
    posts = find_posts(text)
    if posts:
        facts.append(f"Posts: {posts}")
    qualifications = find_qualifications(text)
    if qualifications:
        facts.append(f"Qualification mentioned: {', '.join(qualifications)}")
    ages = find_age_limits(text)
    if len(ages) == 1:
        facts.append(f"Age limit: {ages[0]} years")
    elif 1 < len(ages) <= 4:
        facts.append(f"Age limit: {', '.join(map(str, ages))} years (depends on the post)")
    return with_last_date(" | ".join(facts), last_date)

# Finds recruitment notices on a government company (PSU) notice page.
# Input: the page's HTML. Output: a list of Notice objects (title, link, last date if the page shows one).
import re
from dataclasses import dataclass, replace
from datetime import datetime
from functools import lru_cache
from html.parser import HTMLParser
from typing import Optional
from urllib.parse import unquote, urljoin, urlsplit

from .psu_rules import INDIA_TIME, read_last_date

# Words that make a link or its heading a recruitment notice (the last line is the same words in Hindi).
NOTICE_WORDS = re.compile(
    r"recruit|\badv[te]|advertisement|vacanc|engag(?:ement|e\b)|apprentic|trainee|walk[-\s]*in|notification|"
    r"\bposts?\b|application.{0,40}\binvit|invit.{0,40}\bapplication|apply for|fellowship|\bJRF\b|\bintern(?:ship)?s?\b|"
    r"भर्ती|विज्ञापन|प्रशिक्षु|नियुक्ति",
    re.IGNORECASE,
)
# Notices that are about something other than a new opening.
NOT_AN_OPENING = re.compile(
    r"\bresults?\b(?![\s-]*oriented)|admit\s*cards?|hall\s*ticket|call\s*letter|answer\s*keys?|response\s*sheet|"
    r"objection|score\s*card|short\s*-?\s*list|selection\s*(?:panel|list)|select(?:ed)?[-\s]*list|selected\s*candidate|"
    r"list\s+of\s+(?:\w+\s+){0,4}candidates|"
    r"candidates?\s+(?:\w+\s+)?(?:selected|recommended)|waiting\s*list|wait\s*-?list|merit\s*list|recommendations?\s+for|"
    r"cut[-\s]*off|\bmarks\b|corrigend|corringend|addend|postpone|cancel|withdrawn|"
    r"(?:interview|test|exam\w*|cbt|tentative|verification)[s)]?\s+(?:revised\s+)?schedule|"
    r"schedules?\s+(?:of|for)\b|will\s+be\s+conducted|"
    r"(?:is|are|been)\s+scheduled|\bschedules?\s*$|"
    r"date\s+of\s+conduct|successfully\s+conducted|document\s+verification|information\s+handout|exam\s+date|"
    r"\btenders?\b|\bRFP\b|\bbids?\b|quotation|expression\s+of\s+interest|empanel|\bretired\b|superannuated|"
    r"recruitment\s+rules|selection\s+methodology|exam(?:ination)?\s+pattern|syllabus|counselling|allocation\s+of|"
    r"unscrupulous|fraud|fake|caution|\bRTI\b|conduct\s+of|notice\s+regarding|\bsearch\s+committee|"
    # 'Engagement of Advisor' is for retired officers, unless the same notice also wants other people
    r"engag\w*\s+(?:of\s+)?(?:[\w().-]+\s+){0,7}?advis[eo]rs?\b(?!.*(?:young\s+prof|engineer|trainee|associate))|"
    r"-\s*interview\s+(?:\([^)]*\)\s*)?for\s+selection|^interview\s+for|interview\s+list|written\s+test\s+(?:for|against)|"
    r"re-?\s*schedul|\blink\s+for|about\s*recruit|archiv|closure|\bstatus\b|^\W*notice[-_\s]*(?:no\W*)?\d|\">|"
    r"noti\w+\s+regarding\s+(?:adv|assess|exam|unfilled)|^online\s+interviews?\s+for|skip\s+to|career\s+service|"
    r"portal\s+unavailable|pertaining\s+to|jurisdiction|"
    r"नकली|अधिक\s+देखें|"
    r"कट\s*ऑफ|साक्षात्कार|परिणाम|प्रवेश\s*पत्र|शुद्धिपत्र",
    re.IGNORECASE,
)
UPDATE = re.compile(r"exten(?:sion|ded)|revised", re.IGNORECASE)
# Documents that sit beside a notice but are not the notice itself.
EXTRA_DOCUMENT = re.compile(
    r"annex|certificate|format(?!ion)|(?<![a-z])forms?(?![a-z])|vacancyform|proforma|\bfaqs?\b|frequently\s+asked|instruction|"
    r"user\s*manual|how\s+to\s+apply|challan|list\s+of\s+documents|break[-\s]*up|equivalence|press[-\s]*note|"
    r"compassionate|pre-?\s*registration|pay\s*scale|questionnaire|undertaking|check\s*list",
    re.IGNORECASE,
)
APPLY_LINK = re.compile(r"apply|log\s*in|register|registration", re.IGNORECASE)
ADVERT_LINK = re.compile(r"adv[te]|advertisement|notification|notice|detail", re.IGNORECASE)
SHORT_ADVERT = re.compile(r"short|brief|employment\s*news|newspaper", re.IGNORECASE)
HINDI = re.compile(r"hindi|हिंदी|हिन्दी|[-_]hin?(?=[-_.\d]|$)", re.IGNORECASE)
DEVANAGARI = re.compile(r"[\u0900-\u097f]")
INVISIBLE = re.compile(r"[\0\u200b\u2060\ufeff]")

# Text that says nothing about the job: file sizes, reference numbers, 'click here', 'English', dates, ...
FILE_NOTE = re.compile(
    r"[\[(][^\[\]()]*\b(?:[kmg]i?b|pdf|docx?|bytes|content is in hindi|content in hindi)\b[^\[\]()]*[\])]"
    r"|\bpdf\s*-\s*[\d.]+\s*[km]b", re.IGNORECASE
)
EMPTY_WORDS = re.compile(
    r"\S*[/:]\S*\d\S*|\b(?:click|here|to|the|for|of|and|in|on|a|view|read|more|download|opens?|new|window|tab|link|"
    r"pdf|docx?|file|"
    r"see|this|please|detailed?|details|full|complete|brief|short|web|newspaper|employment|news|english|hindi|bilingual|"
    r"advertisements?|adver|advt|adv|notifications?|notices?|no|number|dated?|dt|reg|recruitments?|vacanc(?:y|ies)|"
    r"careers?|jobs?|current|openings?|apply|applications?|registration|now|online|last|latest|check|closing|closed?|start|end|"
    r"posting|posted|published|updated?|updates|size|language|extended|until|till|hrs|reference|"
    r"january|february|march|april|may|june|july|august|september|october|november|december|"
    r"jan|feb|mar|apr|jun|jul|aug|sept?|oct|nov|dec)\b|[\d\W_]+",
    re.IGNORECASE,
)
TITLE_END = re.compile(
    r"\s*(?:Read More|View More|:?\s*Click here(?: to (?:view|download|apply))?|to download form)[\s.]*$", re.IGNORECASE
)
YEAR = re.compile(r"(?:(?<!\d)|(?<!\d)\d\d|(?<!\d)\d{4})(20[0-4]\d)(?!\d)")
SHORT_YEAR = re.compile(r"(?<![\d.])\d{1,2}[./-]\d{1,2}[./-](\d\d)(?!\d)")  # 25.2.22
# A link to a part of the site ('Central Recruitment', 'About Recruitment'), not to one notice.
SECTION_NAME = re.compile(
    r"^(?:(?!\b(?:of|for)\b)\D)*\b(?:recruitments?|vacanc(?:y|ies)|opportunities|training)$", re.IGNORECASE
)
PAGE_BUTTON = re.compile(r"(?:^|&)(?:page|order|sort|lang)=", re.IGNORECASE)
WHOLE_CARD = re.compile(r"closing date|last updated", re.IGNORECASE)  # text of a complete notice, not a title
OLD_FOLDER = re.compile(r"/[^/]*(?:archive|-old)[^/]*/", re.IGNORECASE)
SESSION_LINK = re.compile(r"[?&;](?:token|sid|jsessionid|session\w*)=", re.IGNORECASE)
ADVT_NUMBER = re.compile(r"\badv(?:ertisemen)?t[.\s]*(?:no[-.:\s]*)?([a-z0-9][\w./()-]*\d)", re.IGNORECASE)

MAX_PAGE_LETTERS = 3_000_000
MAX_LINKS = 3000
MAX_TITLE = 250
MAX_SIBLINGS = 30  # how many pieces before a link are searched for its title
MAX_CLIMB = 9
MAX_TEXT_AROUND = 500  # longer text is a whole section of the page, not a title
VOID_TAGS = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}
HEADINGS = {"h1", "h2", "h3", "h4", "h5", "h6"}
MENU_NAME = re.compile(
    r"(?:^|[\s_-])(?:nav|navbar|navigation|menu|submenu|footer|breadcrumbs?|modal)(?:$|[\s_-])", re.IGNORECASE
)


@dataclass(frozen=True)
class Notice:
    external_id: str
    title: str
    url: str
    last_date: Optional[str] = None  # 'YYYY-MM-DD' when the page shows it, '' when the page is unclear about it


class _Node:
    def __init__(self, tag, attrs, parent):
        self.tag, self.attrs, self.parent = tag, attrs, parent
        self.children = []  # text pieces (str) and _Node objects, in page order
        self.texts = {}  # answers of _text(), which is asked about the same node many times


class _TreeBuilder(HTMLParser):
    """Turns HTML into a simple tree, so we can look at the text AROUND a link."""

    # A new <li> ends the previous <li> when the page forgot to, and so on: tag -> (tags it ends, where to stop looking)
    ENDS = {
        "li": ({"li"}, {"ul", "ol"}),
        "tr": ({"tr"}, {"table"}),
        "td": ({"td", "th"}, {"tr", "table"}),
        "th": ({"td", "th"}, {"tr", "table"}),
        "a": ({"a"}, {"td", "li", "div"}),
    }

    def __init__(self):
        super().__init__()
        self.root = self.here = _Node("root", {}, None)
        self.links = []
        self._hidden = 0  # inside <script> or <style>

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self._hidden += 1
            return
        ends, stop = self.ENDS.get(tag, (set(), set()))
        node = self.here
        while ends and node is not self.root and node.tag not in stop:
            if node.tag in ends:
                self.here = node.parent
                break
            node = node.parent
        node = _Node(tag, {name: value or "" for name, value in attrs}, self.here)
        self.here.children.append(node)
        if tag == "a":
            self.links.append(node)
        if tag not in VOID_TAGS:
            self.here = node

    def handle_startendtag(self, tag, attrs):
        if tag not in ("script", "style"):  # <script/> has no end tag, so it must not hide the rest of the page
            self.handle_starttag(tag, attrs)

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self._hidden = max(0, self._hidden - 1)
            return
        node = self.here
        while node is not self.root and node.tag != tag:
            node = node.parent
        if node is not self.root:
            self.here = node.parent

    def handle_data(self, data):
        if not self._hidden:
            self.here.children.append(data)


def _read(html):
    builder = _TreeBuilder()
    builder.feed(html[:MAX_PAGE_LETTERS])
    return builder


def _is_document_link(node):
    href = node.attrs.get("href", "").strip().lower()
    return node.tag == "a" and bool(href) and not href.startswith(("#", "javascript:"))


def _text(node, skip_links=False):
    """All the text inside a node. skip_links leaves out the text of links that lead somewhere."""
    if skip_links in node.texts:
        return node.texts[skip_links]
    pieces, todo = [], [node]
    while todo:  # a loop, not recursion: some pages are nested thousands of levels deep
        item = todo.pop()
        if isinstance(item, str):
            pieces.append(item)
        elif not (skip_links and _is_document_link(item)):
            todo.extend(reversed(item.children))
            if item.tag not in ("span", "b", "strong", "i", "em", "sup", "font", "u"):
                pieces.append(" ")
    node.texts[skip_links] = _squeeze("".join(pieces))
    return node.texts[skip_links]


def _squeeze(text):
    return " ".join(INVISIBLE.sub("", text).split())


def _clean_title(text):
    text = _squeeze(FILE_NOTE.sub(" ", text))
    text = TITLE_END.sub("", text)
    text = re.sub(r"[\s(/-]*\b(?:English|Hindi)\b[\s)]*$", "", text, flags=re.IGNORECASE)  # 'ITI Fitter-English'
    text = text.strip(" -–|:*•/,")
    return text if len(text) <= MAX_TITLE else text[: MAX_TITLE - 3].rstrip() + "..."


@lru_cache(maxsize=10_000)
def _is_descriptive(text):
    """False for text like 'Click here', 'Advertisement (2 MB)' or '12/2026' that does not name the job."""
    if len(text) > MAX_TEXT_AROUND * 3 or text.endswith(("\u2026", "...")):  # a whole section, or a title cut short
        return False
    return len(EMPTY_WORDS.sub("", FILE_NOTE.sub(" ", text))) >= 5


def _in_menu(node):
    while node is not None:
        if node.tag in ("nav", "footer"):
            return True
        if node.tag in ("ul", "li", "div"):
            if MENU_NAME.search(node.attrs.get("class", "")) or MENU_NAME.search(node.attrs.get("id", "")):
                return True
        node = node.parent
    return False


def _cells(row):
    return [child for child in row.children if isinstance(child, _Node) and child.tag in ("td", "th")]


def _row_text(row):
    """A table row as 'Column name: value' text, so 'Last Date' in the table's first row explains the date below it."""
    table = row.parent
    while table is not None and table.tag != "table":
        table = table.parent
    names = []
    if table is not None:
        todo = [table]
        while todo:
            node = todo.pop(0)
            if node.tag == "tr":
                names = [_text(cell) for cell in _cells(node)]
                break
            todo.extend(child for child in node.children if isinstance(child, _Node))
    cells = _cells(row)
    if len(names) != len(cells) or not names or max(map(len, names)) > 60:
        names = [""] * len(cells)
    return " | ".join(f"{name}: {_text(cell)}" if name else _text(cell) for name, cell in zip(names, cells))


def _title_around(link):
    """Find the title of a link that only says 'Advertisement': from its table row, or the nearest text above it.
    Returns (title, the table row or None)."""
    node = link
    for _ in range(MAX_CLIMB):
        parent = node.parent
        if parent is None or parent.tag in ("root", "html", "body"):
            return "", None
        if parent.tag == "tr":
            cells = [_text(cell, skip_links=True) for cell in _cells(parent)]
            cells = [text for text in cells if _is_descriptive(text)]
            if cells:
                return cells[0], parent
        else:
            position = next(i for i, child in enumerate(parent.children) if child is node)
            for before in reversed(parent.children[max(0, position - MAX_SIBLINGS):position]):
                heading = isinstance(before, _Node) and before.tag in HEADINGS
                text = _squeeze(before) if isinstance(before, str) else _text(before, skip_links=not heading)
                if not heading and WHOLE_CARD.search(text):
                    continue
                if len(text) <= MAX_TEXT_AROUND and _is_descriptive(text):
                    return text, None
        node = parent
    return "", None


def _holds_other_notices(box, link_text):
    """True when a box has two headings of the same size, or two links with the same text ('View More')."""
    seen, todo = set(), [box]
    while todo:
        node = todo.pop()
        if isinstance(node, str):
            continue
        if node.tag in HEADINGS or (_is_document_link(node) and _text(node) == link_text):
            mark = node.tag
            if mark in seen:
                return True
            seen.add(mark)
        todo.extend(node.children)
    return False


def _surroundings(link):
    """The text of the biggest box (table row, list item, card) around the link that is about this notice only."""
    link_text = _text(link)
    node, best = link, link_text
    for _ in range(MAX_CLIMB):
        node = node.parent
        if node is None or node.tag in ("root", "html", "body", "table", "tbody"):
            break
        if node.tag == "tr":
            return _row_text(node)
        text = _text(node)
        if len(text) > 1500 or _holds_other_notices(node, link_text):
            break
        best = text
    return best


def _document_score(own_text, about_link, is_pdf):
    """Higher = more likely the full notice in English. Used when one opening has several documents."""
    score = 0
    if HINDI.search(about_link) or DEVANAGARI.search(own_text):
        score -= 4
    if APPLY_LINK.search(own_text):
        score -= 2
    if ADVERT_LINK.search(about_link):
        score += 2
    if SHORT_ADVERT.search(about_link):
        score -= 1
    return score + is_pdf


def _link_parts(link, page_url):
    """(full address, its parts, text of the link + file name) or None when it is not a normal web link."""
    try:
        url = urljoin(page_url, link.attrs["href"].strip()).split("#")[0]
        url = url.replace(" ", "%20")  # BHEL file names contain spaces
        parts, page = urlsplit(url), urlsplit(page_url)
        if parts.scheme == "http" and page.scheme == "https" and parts.netloc == page.netloc:
            url = "https" + url[4:]  # DRDO writes http links that no longer open
            parts = urlsplit(url)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            return None
    except ValueError:  # a broken address such as 'http://[abc'
        return None
    file_name = unquote(f"{parts.path.rsplit('/', 1)[-1]} {parts.query}").replace("_", " ")
    return url, parts, f"{_text(link) or _squeeze(link.attrs.get('title', ''))} {file_name}"


def page_text(html):
    """The readable text of a page."""
    return _text(_read(html).root)


def find_advert_pdf(html, page_url):
    """On the page of ONE notice, return the link of its advertisement PDF, or None."""
    best = None
    for link in _read(html).links[:MAX_LINKS]:
        found = _link_parts(link, page_url) if _is_document_link(link) else None
        if not found:
            continue
        url, parts, about_link = found
        if not parts.path.lower().endswith(".pdf"):
            continue
        if NOT_AN_OPENING.search(about_link) or EXTRA_DOCUMENT.search(about_link):
            continue
        if not (ADVERT_LINK.search(about_link) or NOTICE_WORDS.search(about_link)):
            continue
        score = _document_score(_text(link), about_link, True)
        if best is None or score > best[0]:
            best = (score, url)
    return best[1] if best else None


def _years(text):
    return [int(year) for year in YEAR.findall(text)] + [2000 + int(year) for year in SHORT_YEAR.findall(text)]


def _notice_id(url, title, page_url):
    """The link is the id, except when the site makes a new link on every visit (NTPC): then use the advert number."""
    if not SESSION_LINK.search(url):
        return url
    number = ADVT_NUMBER.search(title)
    name = number.group(1) if number else title
    return f"{page_url}#{re.sub(r'[^a-z0-9]+', '-', name.lower()).strip('-')[:150]}"


def find_notices(html, page_url, fetch_filter=None, now=None):
    """Return the recruitment notices on a page, one per opening, in page order. now is only set by the tests."""
    this_year = (now or datetime.now(INDIA_TIME)).year
    wanted = re.compile(fetch_filter, re.IGNORECASE) if fetch_filter else None
    page_key = page_url.split("#")[0].rstrip("/")
    best = {}  # (title, table row) -> (score, Notice); several documents can belong to one opening

    for link in _read(html).links[:MAX_LINKS]:
        if not _is_document_link(link):
            continue
        found = _link_parts(link, page_url)
        if not found:
            continue
        url, parts, about_link = found
        if url.rstrip("/") == page_key:
            continue
        if PAGE_BUTTON.search(parts.query) and parts.path == urlsplit(page_url).path:
            continue  # 'next page' and 'sort by' buttons
        if "destination=" in parts.query or parts.path.startswith("/hi/"):
            continue  # colour buttons and the Hindi copy of the site

        own_text = _text(link) or _squeeze(link.attrs.get("title", ""))
        is_pdf = parts.path.lower().endswith(".pdf")
        descriptive = _is_descriptive(own_text)
        if NOT_AN_OPENING.search(about_link) or EXTRA_DOCUMENT.search(about_link) or OLD_FOLDER.search(parts.path):
            continue
        if _in_menu(link) and not (descriptive and YEAR.search(own_text)):
            continue  # menus hold mostly site links; a notice there names its year
        around, row = ("", None) if descriptive else _title_around(link)
        title = _clean_title(own_text if descriptive else around)
        if not title or NOT_AN_OPENING.search(title) or SECTION_NAME.search(title):
            continue
        if not NOTICE_WORDS.search(f"{title} {about_link if descriptive or is_pdf else own_text}"):
            continue
        if wanted and not wanted.search(title):
            continue
        nearby = _surroundings(link)
        years = _years(title) or _years(f"{about_link} {nearby}")
        if years and max(years) < this_year - 1:
            continue

        score = _document_score(own_text, about_link, is_pdf)
        notice = Notice(_notice_id(url, title, page_url), title, url, read_last_date(nearby))
        # Two table rows with the same words are two notices (BARC); elsewhere the same title is the same notice.
        key = (re.sub(r"\W+", "", title.lower()), id(row) if row is not None else None)
        if key not in best or score > best[key][0]:
            best[key] = (score, notice)

    notices = {}
    for _score, notice in best.values():
        # ISRO lists one notice several times ('Inviting applications...', 'Extension of time...'):
        # keep one, with the latest date.
        same = notices.get(notice.external_id)
        if same:
            days = [day for day in (same.last_date, notice.last_date) if day is not None]
            keep = notice if UPDATE.search(same.title) and not UPDATE.search(notice.title) else same
            notice = replace(keep, last_date="" if "" in days else max(days, default=None))
        notices[notice.external_id] = notice
    found = list(notices.values())
    english = [notice for notice in found if not DEVANAGARI.search(notice.title)]
    return english or found  # Hindi titles only when the page has no English ones

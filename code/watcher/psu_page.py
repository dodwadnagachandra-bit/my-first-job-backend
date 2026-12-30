# Finds recruitment notices on a government company (PSU) notice page.
# Input: the page's HTML. Output: a list of Notice objects (title, link, last date if the page shows one).
import re
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from functools import lru_cache
from html.parser import HTMLParser
from typing import Optional
from urllib.parse import unquote, urljoin, urlsplit

from .psu_rules import DATE, INDIA_TIME, parse_date, read_last_date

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
    r"\btenders?\b|\bRFP\b|\bbids?\b|quotation|expression\s+of\s+interest|empanel|\bretired\b(?!\W+(?:\w+\W+){0,4}?also\b)|superannuated|"
    r"recruitment\s+rules|selection\s+methodology|exam(?:ination)?\s+pattern|syllabus|counselling|allocation\s+of|"
    r"unscrupulous|fraud|fake|caution|\bRTI\b|conduct\s+of|notice\s+regarding(?!\s+(?:the\s+)?(?:(?:recruitment|engagement)\s+of|filling|walk)\b)|\bsearch\s+committee|"
    # 'Engagement of Advisor' is for retired officers, unless the same notice also wants other people
    r"engag\w*\s+(?:of\s+)?(?:[\w().-]+\s+){0,7}?advis[eo]rs?\b(?!.*(?:young\s+prof|engineer|trainee|associate))|"
    r"-\s*interview\s+(?:\([^)]*\)\s*)?for\s+selection|^interview\s+for|interview\s+list|written\s+test\s+(?:for|against)|"
    r"re-?\s*schedul|\blink\s+for(?!\s+(?:\w+\s+){0,2}appl\w+\b.*\b(?:recruitment|engagement)\s+of\b)|about\s*recruit|archiv|closure(?!\s+date)|"
    r"\bstatus\b(?!\W{1,3}open\b)|^\W*notice[-_\s]*(?:no\W*)?\d(?!.*\b(?:recruitment|engagement|filling\s+up)\b)|\">|"
    r"noti\w+\s+regarding\s+(?:adv|assess|exam|unfilled)|^online\s+interviews?\s+for|skip\s+to|career\s+service|"
    r"portal\s+unavailable|pertaining\s+to(?!\s+(?:the\s+)?(?:(?:recruitment|engagement)\s+of|filling)\b)|jurisdiction|"
    # exams only for people who already work there, lists of names, exam dates, rules, and other things beside a notice
    r"\b[LG]DCE\b|limited\s+department|departmental\s+exam|final\s+scores?|rank\s*list|provisional\s+(?:\w+\s+)?(?:panel|list)|provisionally|"
    r"\bamendments?\b|exam\w*\s+date|dates?\s+(?:of|for)\s+(?:\w+\s+){0,4}(?:exam\w*|test|interview)\b|recruitment\s+(?:regulations?|polic)|"
    r"joining\s+(?:formalit|schedule)|pre-?\s*exam\w*\s+training|roll\s+n(?:o|umber)s?\b|\brefund|reject(?:ed|ion)|"
    r"sample\s+question|mock\s+test|city\s+intimation|scrib(?:e|al)\b|instagram|shared\s+post|qualified\s+candidate|"
    r"ineligible|candidates\s+(?:found\s+)?eligible|interview\s+venue|recruitment\s+(?:statistics|calendar)|"
    r"withdrawal\s+of|withheld|count\s+of\s+applic|reservation\s+register|provisional\s+selection|pre-?\s*recruitment\s+train|"
    r"online\s+exam\w*\s+notification|agreement\s+for|public\s+comments|^extension\s+letter|selection\s+process\s+scheduled|"
    r"change\s+(?:of|in)\s+(?:\S+\s+){0,3}cent(?:er|re)|recruitment\s+schemes?$|"
    r"applications?\b.{0,80}\bare\s+closed|n(?:umber|os?\.?)\s+of\s+applications|details\s+of\s+(?:online\s+)?applications|lapse\s+of|"
    r"on\s+hold|(?:correction|modification)\s+window|steps\s+to\s+apply|\bbrochure\b(?!.*\b(?:recruitment|engagement)\s+of\b)|admission\s+notif|summer\s+school|"
    r"\bph\.?\s?d\.?\s+(?:program|admission)|print\s+application|general\s+conditions|eligibility\s+criteria|"
    r"notice\s+for\s+(?:cbt|written|interview)|social\s+media|interview\s+circular|skill\s+test\s+for\s+the\s+post|"
    r"सूची|अनंतिम|रद्द|"
    r"नकली|अधिक\s+देखें|"
    r"कट\s*ऑफ|साक्षात्कार|परिणाम|प्रवेश\s*पत्र|शुद्धिपत्र",
    re.IGNORECASE,
)
# Openings only for people who already serve the government (deputation, absorption) ...
SERVING_ONLY = re.compile(
    r"\bdeputation|\bforeign\s+service|composite\s+metho|\b(?:by|on|through|immediate)\s+(?:immediate\s+)?absorption|"
    r"absorption\s+(?:basis|method)|absorption\s*/|/\s*absorption|प्रतिनियुक्ति", re.IGNORECASE)
# ... unless the same notice also takes others ('Regular, Contractual & on Deputation')
ALSO_OPEN = re.compile(
    r"direct\s+recruit|(?<!short[\s-]term[\s-])contract|\bregular\b(?!\s+(?:employee|officer|basis\s+from))", re.IGNORECASE)
# The board of a company: chosen by the government (PESB), after decades of work.
BOARD_POST = re.compile(
    r"\bPESB\b|\bschedule\w*\W{0,4}[A-D]\W{0,3}\s*CPSE|"
    r"\b(?:posts?\s+(?:of|for)|selection\s+(?:of|for|to)|recruitment\s+of|appointment\s+of|advertis\w*\s+for)\s+(?:the\s+)?"
    r"(?:post\s+of\s+)?(?:chair(?:man|person)|managing\s+director|CMD\b|MD\s*[,&])|"
    r"(?:^|[-–:|]|\b(?:of|for))\s*(?:the\s+)?director\s*\((?:[^)]*\W)?(?:financ|human|HR\b|personnel|technical|operation|project|"
    r"market|commercial|production|infrastructure|maintenance|mining|planning|business|corporate|power|technology|engineering|"
    r"refiner|exploration|onshore|offshore|field|distribution|rolling|systems)", re.IGNORECASE)
# 'Director (Finance), Manager (HR) and Assistant Officers' has something for others too
BOARD_AND_MORE = re.compile(
    r"(?:,|/|&|\band\b)\s*(?:\w+\s+){0,3}(?:managers?|officers?|trainees?|assistants?|apprentices?|executives?|"
    r"engineers?(?!\s*(?:limited|ltd|\(?india)))\b", re.IGNORECASE)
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
HINDI_HALF = re.compile(r"^.*[\u0900-\u097f][^A-Za-z\u0900-\u097f]*(?=[A-Za-z][^\u0900-\u097f]{19,}$)")
DEVANAGARI = re.compile(r"[\u0900-\u097f]")
INVISIBLE = re.compile(r"[\0\u200b\u2060\ufeff]")

# Text that says nothing about the job: file sizes, reference numbers, 'click here', 'English', dates, ...
FILE_NOTE = re.compile(
    r"[\[(][^\[\]()]*\b(?:[kmg]i?b|pdf|docx?|bytes|content is in hindi|content in hindi)\b[^\[\]()]*[\])]"
    r"|\bpdf\s*-\s*[\d.]+\s*[km]b", re.IGNORECASE
)
# What pages say about the link itself: '(opens in a new tab)', names of icons.
PAGE_NOTE = re.compile(
    r"\(?\b(?:(?:pdf\s+)?file\s+that\s+)?opens?\s+in\s+(?:a\s+)?new\s+(?:tab|window)\)?|\bopen_in_new\b|\bvisibility\s+view\s*:?|-?\s*\bpdf\s+size\W*$",
    re.IGNORECASE,
)
LEADING_MARK = re.compile(  # '=> ', arrows, pictures, a label or the first line of a table of dates
    r"^(?:(?:[=>\s]|[\u2190-\u2bff]|[\U0001f000-\U0001faff])+|recruitment\s+of\s*:\s*|"
    r"commencement\s+of\s+on-?line\s+registration\s+(?:of\s+applications?\s+)?(?:by\s+candidates\s+)?for\s+(?:the\s+post\s+of\s+)?|"
    r"notification\s+pdf\s+for\s+)+|\s*(?:\.pdf|(?<!\d)[\d.]+\s?[km]b)$", re.IGNORECASE)
FILE_NAME = re.compile(r"\S+\.(?:pdf|docx?)", re.IGNORECASE)
TABLE_HEAD = re.compile(r"^(?:s(?:r|l|erial)?\W*no|notice\s+no)\b(?=.*\b(?:date|name|download|post|title)\b)", re.IGNORECASE)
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
    r"^(?:internships?|recruitment\s+details?|documents?|advertisements?\W+circulars?|short\s+description|sub\s+title|alerts?)$|"
    r"^(?:(?!\b(?:of|for)\b)\D)*\b(?:recruitments?|vacanc(?:y|ies)|opportunities|training)$", re.IGNORECASE
)
FINANCIAL_YEAR = re.compile(r"(?<!\d)(20[0-4]\d)\s?[-–/]\s?(?:20)?(\d\d)(?!\d)")  # 2026-27
OPEN_DAYS_AHEAD = 120  # a last date further ahead is probably read wrongly, so it does not prove that a notice is open
FULL_DATE = re.compile(DATE, re.IGNORECASE)
UPLOAD_FOLDER = re.compile(r"/20[0-4]\d[-/](?:0?[1-9]|1[0-2])/")  # /2025-11/ or /2025/11/: when the file was put there
OLD_AFTER_DAYS = 240
PAGE_BUTTON = re.compile(r"(?:^|&)(?:page|order|sort|lang)=", re.IGNORECASE)
WHOLE_CARD = re.compile(r"closing date|last updated", re.IGNORECASE)  # text of a complete notice, not a title
OLD_FOLDER = re.compile(r"/[^/]*(?:archive|-old)[^/]*/", re.IGNORECASE)
VERSION_PART = re.compile(r"(?<=\.pdf)\?v=[\d.]+$|[?&]t=\d{12,14}(?=&|$)", re.IGNORECASE)  # changes, the document does not
SESSION_LINK = re.compile(r"[?&;](?:token|sid|jsessionid|session\w*)=", re.IGNORECASE)
ADVT_NUMBER = re.compile(r"\badv(?:ertisemen)?t[.\s]*(?:no[-.:\s]*)?([a-z0-9][\w./()-]*\d)", re.IGNORECASE)

# NTPC's second list of the same adverts: 'Advt No. 20/26 - Open ... Advertisement text: Assistant Officer'
PANEL_LABEL = re.compile(r"^.*?\badvertisement\s+text\s*:\s*(?=\S)", re.IGNORECASE)
REAL_ENDINGS = ("pdf", "PDF", "docx", "doc")  # what a link that stops at the dot ('Advt 02.') may have lost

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
    has_document: bool = True  # False: the page has no link for this notice, so there is nothing to open
    dated: Optional[str] = None  # the newest date (not in the future) the list shows for it, 'YYYY-MM-DD'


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
    _repair_links(builder.links)
    return builder


def _repair_links(links):
    """POWERGRID links each file twice, first as 'Advt 02.' (opens nothing), then as 'Advt 02.pdf': use the real one."""
    known = {link.attrs.get("href", "").strip() for link in links}
    for link in links:
        href = link.attrs.get("href", "").strip()
        if href.endswith("."):
            link.attrs["href"] = next((href + end for end in REAL_ENDINGS if href + end in known), href)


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
    text = _squeeze(PAGE_NOTE.sub(" ", FILE_NOTE.sub(" ", text)))
    text = TITLE_END.sub("", text)
    text = re.sub(r"[\s(/-]*\b(?:English|Hindi)\b[\s)]*$", "", text, flags=re.IGNORECASE)  # 'ITI Fitter-English'
    if DEVANAGARI.search(text):  # 'रिक्ति ... / Vacancy for the post of ...': the English half is enough
        text = HINDI_HALF.sub("", text)
    text = LEADING_MARK.sub("", text.strip(" -–—|:*•/,")).strip(" -–—|:*•/,")
    return text if len(text) <= MAX_TITLE else text[: MAX_TITLE - 3].rstrip() + "..."


@lru_cache(maxsize=10_000)
def _is_descriptive(text):
    """False for text like 'Click here', 'Advertisement (2 MB)' or '12/2026' that does not name the job."""
    if len(text) > MAX_TEXT_AROUND * 3 or text.endswith(("\u2026", "...")) or FILE_NAME.fullmatch(text):
        return False  # a whole section, a title cut short, or only a file name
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


def not_for_us(title):
    """True for a notice only for serving government staff, or for a seat on a company's board."""
    return bool(SERVING_ONLY.search(title) and not ALSO_OPEN.search(title)
                or BOARD_POST.search(title) and not BOARD_AND_MORE.search(title))


def _years(text):
    return [int(year) for year in YEAR.findall(text)] + [2000 + int(year) for year in SHORT_YEAR.findall(text)]


def _financial_years(text):
    """(the second years of '2026-27', '2026-2027', ..., the text without them)"""
    ends = []

    def take(match):
        end = int(match.group(1)) + 1
        if end % 100 != int(match.group(2)):
            return match.group()  # '2025-11' is a month
        ends.append(end)
        return " "
    return ends, FINANCIAL_YEAR.sub(take, text)


def _names_a_year(text):
    ends, rest = _financial_years(text)
    return bool(ends or _years(rest))


def is_old(title, around, now, last_date=None, days=OLD_AFTER_DAYS):
    """True when a notice clearly shows an old year or date and nothing newer. around = the text and address near it.

    A last date that has not passed (and is not more than 120 days ahead) wins: such a notice is never old. Else:
    * its newest year is the one before last or older (the title decides when it names a year);
    A notice with a last date is not judged further: that date already says whether it is closed. Else:
    * its newest year is last year, and this year is 3 months old (a notice of December may still be open in January);
    * it names only a financial year, which ended more than 6 months ago;
    * its newest full date is more than `days` days ago and no later year is mentioned.
    A financial year '2026-27' counts as 2027. Without any year or date a notice is never old.
    """
    today = now.astimezone(INDIA_TIME).date()
    if last_date and today.isoformat() <= last_date <= (today + timedelta(days=OPEN_DAYS_AHEAD)).isoformat():
        return False
    text = f"{title} {around}"
    ends, rest = _financial_years(text)
    years = _years(rest)
    title_ends, title_rest = _financial_years(title)
    named = title_ends + _years(title_rest) or ends + years
    if named and max(named) < today.year - 1:
        return True
    if last_date or not named:
        return False
    newest = max(ends + years)
    if newest < today.year and today.month > 3:
        return True
    if ends and max(ends) == newest and max(years, default=0) < newest and today > date(newest, 9, 30):
        return True
    dates = [day for day in map(parse_date, FULL_DATE.findall(text)) if day]
    return bool(dates) and newest <= max(dates).year and max(dates) < today - timedelta(days=days)


def newest_date(text, now):
    """The newest full date (or month of an upload folder, as its 28th) in a text that is not in the future, or None."""
    days = [day for day in map(parse_date, FULL_DATE.findall(text)) if day]
    days += [parse_date(f"{folder.group()[1:-1].replace('/', '-')}-28") for folder in UPLOAD_FOLDER.finditer(text)]
    today = now.astimezone(INDIA_TIME).date()
    past = [min(day, today) if day.day == 28 and (day.year, day.month) == (today.year, today.month) else day for day in days]
    return max((day.isoformat() for day in past if day <= today), default=None)


def document_id(url):
    """The address without the part that only says when the file was put there ('?t=1797933817281', 'x.pdf?v=1.4')."""
    short = VERSION_PART.sub("", url)
    return short if "?" in short else short.replace("&", "?", 1) if short != url else url


def _notice_id(url, title, page_url):
    """The link is the id, except when the site makes a new link on every visit (NTPC): then use the advert number."""
    return _title_id(title, page_url) if SESSION_LINK.search(url) else document_id(url)


def _title_id(title, page_url):
    number = ADVT_NUMBER.search(title)
    name = number.group(1) if number else title
    return f"{page_url}#{re.sub(r'[^a-z0-9]+', '-', name.lower()).strip('-')[:150]}"


def _panel_card(link):
    """The biggest box around a link of a second list that is about one advert only."""
    node = best = link
    for _ in range(MAX_CLIMB):
        node = node.parent
        if node is None or _text(node).lower().count("advertisement text") > 1:
            break
        best = node
    return best


def _panel_id(nearby, notice, others, page_url):
    """The id of a notice of a second list: of the notice of the first list with its advert number or that it names in
    full, else its advert number."""
    number = _title_id(nearby, page_url) if ADVT_NUMBER.search(nearby) else ""
    for other in others:
        if number and ADVT_NUMBER.search(other.title) and _title_id(other.title, page_url) == number:
            return other.external_id
    for other in others:
        if len(other.title) > 20 and other.title[:100] in nearby:
            return other.external_id
    return number or notice.external_id


def keep_one_language(notices):
    """Hindi titles only when the page has no English ones."""
    found = list(notices)
    english = [notice for notice in found if not DEVANAGARI.search(notice.title)]
    return english or found


def find_notices(html, page_url, fetch_filter=None, now=None, title_ids=False, left_out=None):
    """Return the recruitment notices on a page, one per opening, in page order. now is only set by the tests.

    title_ids: the site makes new links at every visit, so the title is the id (option id:title in psu_lists.py).
    left_out: a list that gets the titles of old notices, results and other things that are not openings."""
    now = now or datetime.now(INDIA_TIME)
    wanted = re.compile(fetch_filter, re.IGNORECASE) if fetch_filter else None
    page_key = page_url.split("#")[0].rstrip("/")
    copies = {}  # (title, table row) -> [(score, alone, Notice)]; several documents can belong to one opening
    panel = {}  # the same key -> text around a notice of a second list (PANEL_LABEL)
    old = {}  # (title, table row) -> best score of its documents that are old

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
        if not title or SECTION_NAME.search(title) or TABLE_HEAD.search(title):
            continue
        if NOT_AN_OPENING.search(title) or not_for_us(title):
            if left_out is not None:
                left_out.append(title)
            continue
        if not NOTICE_WORDS.search(f"{title} {about_link if descriptive or is_pdf else own_text}"):
            continue
        if wanted and not wanted.search(title):
            if left_out is not None:
                left_out.append(title)
            continue
        nearby = _surroundings(link)
        last_date = read_last_date(nearby)
        folder = UPLOAD_FOLDER.search(parts.path)
        around = f"{about_link} {nearby} {folder.group() if folder else ''}"
        broken = parts.path.endswith(".")  # no real copy on the page: any other document is better
        score = _document_score(own_text, about_link, is_pdf) - 9 * broken
        # Two table rows with the same words are two notices (BARC); elsewhere the same title is the same notice.
        # NTPC: every card of its second list is one advert (panel), also when an older one had the same title.
        label = PANEL_LABEL.match(title)
        row = _panel_card(link) if label else row
        key = (re.sub(r"\W+", "", title.lower()), id(row) if row is not None else None)
        if is_old(title, around, now, last_date):
            old[key] = max(score, old.get(key, score))
            if left_out is not None:
                left_out.append(title)
            continue

        notice_id = _title_id(title, page_url) if title_ids else _notice_id(url, title, page_url)
        if label:
            if APPLY_LINK.search(own_text) and not SESSION_LINK.search(url):
                continue  # the log-in page, the same for every advert
            panel[key] = _text(row)
        notice = Notice(notice_id, title[label.end():] if label else title, url, last_date, dated=newest_date(f"{title} {around}", now))
        # On its own: it names the notice itself (NFC uses one title every year) or has a date.
        alone = not broken and (descriptive or bool(last_date) or _names_a_year(around.replace(title, " ")))
        copies.setdefault(key, []).append((score, alone, notice))

    notices = {}
    first_list = []
    for key, found in sorted(copies.items(), key=lambda item: item[0] in panel):  # the second list last
        # The advertisement is old: its Hindi copy or 'Apply online' link without any date is not a new notice.
        found = [copy for copy in found if copy[1] or key not in old or copy[0] > old[key]]
        if not found:
            continue
        notice = max(found, key=lambda copy: copy[0])[2]  # the first one with the highest score
        if key in panel:
            notice = replace(notice, external_id=_panel_id(panel[key], notice, first_list, page_url))
        else:
            first_list.append(notice)
        # ISRO lists one notice several times ('Inviting applications...', 'Extension of time...'):
        # keep one, with the latest date.
        same = notices.get(notice.external_id)
        if same:
            days = [day for day in (same.last_date, notice.last_date) if day is not None]
            keep = notice if key not in panel and UPDATE.search(same.title) and not UPDATE.search(notice.title) else same
            notice = replace(keep, last_date="" if "" in days else max(days, default=None))
        notices[notice.external_id] = notice
    return keep_one_language(notices.values())

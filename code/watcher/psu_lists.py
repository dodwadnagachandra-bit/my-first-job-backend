# Notice lists that need a hint (companies.fetch_filter of a government company) and public JSON lists.
# Input: the text of a notice page + the hint. Output: Notice objects, like psu_page.find_notices.
#
# The hint is made of parts, separated by ' ;; '. A part without one of these names is a pattern the title must match:
#   not:<regex>     leave out titles that match
#   box:<selector>  one notice per element, for example box:tr, box:.vacancy-card, box:div.card (several: 'tr, .x')
#   title:<where>   inside the box: a column number of the table row (1 = first) or a selector; '2+3' joins two
#   take:<regex>    the title is what the first group finds in the text of the box; say:<text with {}> puts it in a sentence
#   last:<where>    where the last date stands (like title), when no words around it say so; of several dates the latest
#   first:<number>  only so many notices from the top, for pages with the newest first and years of old ones below;
#                   an old one that moves up when a newer one is taken off is not announced (psu.complete)
#   days:<number>   an undated notice whose newest date is longer ago than this counts as closed (default 240)
#   keep:yes        a long list that shows only its newest entries (SSC): a notice that left it stays open until its
#                   last date (psu.complete)
#   link:no         the links of the boxes are not for us (RRB refuses scripts there): show the notice page instead
#   id:title        the links change at every visit (CISF): the title (its advert number) is the id
#   json:<key=value, ...>  a public JSON list. title and one or more of: last (last date), date (published), file (the
#                   document, added to base), page (address to open when there is no file), only (field:value)
# In a box list the site itself says which part is a notice, so no 'recruitment' word is needed; results, admit cards,
# tenders and old notices are left out as everywhere.
import json
import re
from datetime import datetime
from html import unescape
from urllib.parse import quote, urljoin

from .psu_page import (DEVANAGARI, EXTRA_DOCUMENT, FULL_DATE, NOTICE_WORDS, NOT_AN_OPENING, OLD_AFTER_DAYS, Notice,
                       _Node, _cells, _clean_title, _document_score, _is_document_link, _link_parts, _read,
                       _row_text, _squeeze, _text, _title_id, document_id, find_notices, is_old, keep_one_language, newest_date,
                       not_for_us, page_text)
from .psu_rules import INDIA_TIME, parse_date, read_last_date

OPTION = re.compile(r"(not|box|title|take|say|last|first|days|id|link|json|keep):\s*(.*)", re.DOTALL)
NO_OPENINGS = re.compile(
    r"\bno\s+(?:(?:active|current|new|open|live)\s+)*(?:vacanc|(?:job\s+|recruitment\s+)?openings?\b|jobs?\s+(?:is\s+|are\s+)?(?:available|found|opening))",
    re.IGNORECASE)
COLUMN_NAME = re.compile(
    r"\W*(?:s(?:r|l|erial)?\W*no|(?:last|closing|opening|start|end|publish\w*|posted)\s*(?:on|date))\W*", re.IGNORECASE)
MAX_BOXES = 3000
MAX_JSON_DEPTH = 8
MAX_NEARBY = 3000


def read_hint(fetch_filter):
    """'box:tr ;; title:2 ;; engineer' -> {'box': 'tr', 'title': '2', 'wanted': 'engineer'}"""
    hint = {}
    for part in (fetch_filter or "").split(" ;; "):
        part = part.strip()
        option = OPTION.fullmatch(part)
        if option:
            hint[option.group(1)] = option.group(2).strip()
        elif part:
            hint["wanted"] = part
    return hint


def read_notices(text, page_url, fetch_filter=None, now=None):
    """The notices of a page (HTML, or a JSON list with a json: hint)."""
    return read_page(text, page_url, fetch_filter, now)[0]


def read_page(text, page_url, fetch_filter=None, now=None):
    """(notices, True when the page could be read although it has none now: it says so, or the list named by the hint is
    there with only results, old notices and so on). Any other empty page gives False, so its stored notices are not
    closed: it may be half loaded, and a link beside the list ('Exam results') proves nothing about the list."""
    now = now or datetime.now(INDIA_TIME)
    left_out = []
    hint = read_hint(fetch_filter)
    if "json" in hint:
        found = _json_notices(text, page_url, hint, now, left_out)
    elif "box" in hint:
        found = _box_notices(text, page_url, hint, now, left_out)
    else:
        found = find_notices(text, page_url, hint.get("wanted"), now, hint.get("id") == "title", left_out)
    if "not" in hint:
        unwanted = re.compile(hint["not"], re.IGNORECASE)
        left_out += [notice.title for notice in found if unwanted.search(notice.title)]
        found = [notice for notice in found if not unwanted.search(notice.title)]
    if "first" in hint:
        found = found[:int(hint["first"])]
    if found or (left_out and ("json" in hint or "box" in hint)):
        return found, True
    return found, "json" not in hint and bool(NO_OPENINGS.search(page_text(text)))


def _selector(text):
    """'div.card, tr' -> a function that tells whether a node matches. '#x' = the id starts with x."""
    choices = []
    for one in text.split(","):
        tag, kind, name = re.fullmatch(r"\s*([a-z0-9]*)(?:([.#])([\w-]+))?\s*", one).groups()
        choices.append((tag, kind, name))

    def matches(node):
        for tag, kind, name in choices:
            if tag and node.tag != tag:
                continue
            if kind == "." and name not in node.attrs.get("class", "").split():
                continue
            if kind == "#" and not node.attrs.get("id", "").startswith(name):
                continue
            return True
        return False
    return matches


def _inside(box, wanted):
    """Every node inside a box (not the box itself) that matches, in page order."""
    found, todo = [], list(reversed(box.children))
    while todo:
        node = todo.pop()
        if isinstance(node, str):
            continue
        if wanted(node):
            found.append(node)
        todo.extend(reversed(node.children))
    return found


def _box_text(box, where):
    """The text of the column numbers or selectors in where ('2', '.name', '2+3'); '' when one is missing."""
    texts = []
    for one in where.split("+"):
        if one.strip().isdigit():
            cells, number = _cells(box), int(one)
            texts.append(_text(cells[number - 1]) if 0 < number <= len(cells) else "")
        else:
            found = _inside(box, _selector(one))
            texts.append(_text(found[0]) if found else "")
    return " - ".join(texts) if all(texts) else ""


def _outer_link(box):
    """The link around a box (a card that is one big link), or None."""
    node = box
    while node is not None:
        if _is_document_link(node):
            return node
        node = node.parent
    return None


def _box_document(box, page_url):
    """(address, file name text) of the best document or page of a box, or None: the notice in English first."""
    best = None
    outer = _outer_link(box)
    for link in ([outer] if outer else []) + _inside(box, _is_document_link):
        found = _link_parts(link, page_url)
        if not found:
            continue
        url, parts, about_link = found
        if link is outer:  # its text is the whole card
            about_link = about_link[len(_text(link)):]
        if url.rstrip("/") == page_url.split("#")[0].rstrip("/"):
            continue
        if NOT_AN_OPENING.search(about_link) or EXTRA_DOCUMENT.search(about_link):
            continue
        score = _document_score(_text(link), about_link, parts.path.lower().endswith(".pdf"))
        if best is None or score > best[0]:
            best = (score, url, f"{about_link} {parts.path}")
    return best and best[1:]


def _box_notices(html, page_url, hint, now, left_out):
    wanted = re.compile(hint["wanted"], re.IGNORECASE) if "wanted" in hint else None
    take = re.compile(hint["take"], re.IGNORECASE) if "take" in hint else None
    days = int(hint.get("days", OLD_AFTER_DAYS))
    tree = _read(html)
    notices = {}
    for box in _inside(tree.root, _selector(hint["box"]))[:MAX_BOXES]:
        if take:
            found = take.search(_text(box))
            title = _clean_title(hint.get("say", "{}").replace("{}", found.group(1))) if found else ""
        else:
            title = _clean_title(_box_text(box, hint["title"]) if "title" in hint else _text(box))
            title = re.sub(r"^\d{1,2}\. (?=\D)", "", title)  # '3. Recruitment of Officers'
        if len(re.sub(r"[\W\d_]", "", title)) < 3 or _is_table_head(box):
            continue
        if (NOT_AN_OPENING.search(title) or not_for_us(title) or EXTRA_DOCUMENT.search(title)
                or (wanted and not wanted.search(title))):
            left_out.append(title)
            continue
        nearby = _row_text(box) if box.tag == "tr" else _text(box)
        nearby = nearby[:MAX_NEARBY]
        document = _box_document(box, page_url) if hint.get("link") != "no" else None
        last = _box_text(box, hint["last"]) if "last" in hint else ""
        last_date = _last_of(last) if last else read_last_date(nearby)
        if is_old(title, f"{document[1] if document else ''} {nearby}", now, last_date, days):
            left_out.append(title)
            continue
        by_title = not document or hint.get("id") == "title"
        dated = newest_date(f"{title} {document[1] if document else ''} {nearby}", now)
        notice = Notice(_title_id(title, page_url) if by_title else document_id(document[0]), title,
                        document[0] if document else page_url, last_date, bool(document), dated)
        notices.setdefault(notice.external_id, notice)
    return keep_one_language(notices.values())


def _last_of(text):
    """The last date in a place that holds only that date, or the opening and the closing date (IBPS)."""
    dates = [day for day in map(parse_date, FULL_DATE.findall(text)) if day]
    return max(dates).isoformat() if dates else read_last_date(f"Last date: {text}")


def _is_table_head(box):
    """True for a table row with only column names."""
    cells = _cells(box) if box.tag == "tr" else []
    return bool(cells) and (all(cell.tag == "th" for cell in cells) or any(
        COLUMN_NAME.fullmatch(_text(cell)) for cell in cells))


# --- public JSON lists -------------------------------------------------------------------------------------------
def _field(item, path):
    """item['a']['b'] for 'a.b'; the first entry of a list. '' when it is missing."""
    for name in path.split("."):
        if isinstance(item, list):
            item = item[0] if item else None
        item = item.get(name) if isinstance(item, dict) else None
    if isinstance(item, bool):
        return "true" if item else "false"
    return _squeeze(unescape(item)) if isinstance(item, str) else str(item) if isinstance(item, int) else ""


def _items(value, title, depth=0):
    """Every object in the JSON that has the title field, in order."""
    if depth > MAX_JSON_DEPTH:
        return
    if isinstance(value, dict):
        if isinstance(value.get(title), str):
            yield value
            return
        value = list(value.values())
    if isinstance(value, list):
        for one in value:
            yield from _items(one, title, depth + 1)


def _json_notices(text, page_url, hint, now, left_out):
    try:
        data = json.loads(text)
    except ValueError:
        raise ValueError("the notice list is not JSON") from None
    fields = dict(part.strip().split("=", 1) for part in hint["json"].split(", "))
    wanted = re.compile(hint["wanted"], re.IGNORECASE) if "wanted" in hint else None
    only_field, _, only_value = fields.get("only", "").partition(":")
    page = fields.get("page", page_url)
    notices = {}
    for item in _items(data, fields["title"]):
        title = _clean_title(_field(item, fields["title"]))
        left_out.append(title)  # the list can be read, also when nothing in it is an opening
        if only_field and _field(item, only_field).lower() != only_value.lower():
            continue
        file_name = _field(item, fields["file"]).replace("\\", "/") if "file" in fields else ""
        about = f"{title} {file_name.rsplit('/', 1)[-1].replace('_', ' ')}"
        if not title or NOT_AN_OPENING.search(about) or not_for_us(title):
            continue
        if not (wanted or NOTICE_WORDS).search(title):
            continue
        last = _field(item, fields["last"])[:10] if "last" in fields else ""
        published = _field(item, fields["date"])[:10] if "date" in fields else ""
        last_date = _last_of(last) if last else None
        if is_old(title, f"{file_name} {last} {published}", now, last_date, int(hint.get("days", OLD_AFTER_DAYS))):
            continue
        url = urljoin(fields.get("base", page_url), quote(file_name, safe="/%:?=&()+,;@~!*'")) if file_name else page
        notice = Notice(document_id(url) if file_name else _title_id(title, page), title, url,
                        last_date, bool(file_name), newest_date(published, now))
        same = notices.get(title.lower())  # one opening often has several documents: the first, or the first with a date
        if same is None or (notice.last_date and not same.last_date):
            notices[title.lower()] = notice
    return keep_one_language(notices.values())

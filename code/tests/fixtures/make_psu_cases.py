# Makes tests/fixtures/psu_cases.json: what the Python PSU reader (watcher/psu*.py, pdf_text.py, html.parser,
# urllib.parse) gives on many inputs. The Edge Function port (supabase/functions/psu-checker) must give exactly the
# same: supabase/functions/tests/psu_checker_test.ts reads this file; tests/test_psu_port.py checks that Python still
# agrees with it. Run again (from the code folder) after changing a PSU rule, then port the change to TypeScript:
#   python tests/fixtures/make_psu_cases.py
# It also uses the saved pages and PDFs in downloads/psu_fixtures and downloads/psu (King's PC only; nothing is
# downloaded). Reading the ~95 PDFs with pypdf takes about a minute the first time (kept in pypdf_texts.json).
import hashlib
import json
import random
import shutil
import sys
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from unittest.mock import patch
from urllib.parse import unquote, urljoin, urlsplit

CODE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(CODE))
from watcher import psu, psu_download, psu_rules  # noqa: E402
from watcher.checker import check_company  # noqa: E402
from watcher.models import Job  # noqa: E402
from watcher.psu_page import find_advert_pdf, find_notices, page_text  # noqa: E402

OUT = Path(__file__).with_name("psu_cases.json")
DOWNLOADS = CODE.parent / "downloads"
FIXTURES = DOWNLOADS / "psu_fixtures"
PAGE = "https://psu.test/careers/"
NOW = datetime(2026, 12, 4, 6, 0, tzinfo=timezone.utc)

# pdf.js (TypeScript) reads these PDFs differently from pypdf, so the rules find other facts. Value = what pdf.js
# gives (the TypeScript test checks it, so a library update that changes it is noticed) and why.
PDFJS_DIFFERENCES = {
    "www.isro.gov.in/Advertisement_NESAC_30092026-6ab8d7b5.pdf": {
        "last_date": "2026-10-31", "details": "Age limit: 56 years",
        "why": "pypdf misses the sentence 'The last date for receipt of application is 31.10.2026'; pdf.js reads it",
    },
    "www.scl.gov.in/Adv_DG_11072026E-7c912631.pdf": {
        "last_date": None,
        "details": "Qualification mentioned: B.E/B.Tech, Electronics/ECE, Diploma | Age limit: 50, 58 years (depends on the post)",
        "why": "pypdf keeps ~40 spaces of a table gap, pdf.js one, so '50 years' is near enough to 'Age Limit' only in pdf.js",
    },
}


class Recorder(HTMLParser):
    def __init__(self):
        super().__init__()
        self.events = []

    def handle_starttag(self, tag, attrs):
        self.events.append(["S", tag, [list(a) for a in attrs]])

    def handle_startendtag(self, tag, attrs):
        self.events.append(["SE", tag, [list(a) for a in attrs]])

    def handle_endtag(self, tag):
        self.events.append(["E", tag])

    def handle_data(self, data):
        self.events.append(["D", data])


PARSER_INPUTS = [
    "<script/>a</script>b", "<script>x<y</scriptx>z</script >w", "<title>a<b>c</title>d", "<textarea>a<b>&amp;</textarea>",
    "<p>a &amp b &copy; &notit; &#x41;&#65 &#0; &#128; &#xD800; &#1114112;", "<!-->x<!--->y<!-- a --!>z<!-- b",
    "<![CDATA[x>y]]>z", "<![CDATA[x]] >y", "<![if !IE]>a<![endif]>b", "</ x>a</>b</3>c",
    "<a href=x'y class = \"q\" disabled/>t", "<div a=1 b='2' c=\"3\" d></div x y>", "a < b <3 <", "text & more",
    "end &amp", "<a\nhref=1\n>", "<a href=\"1\"", "<?php x ?>y", "<!DOCTYPE html>z", "<!x>y", "<a  b/c=d>",
    "<a b=\"&lt;&#97;\">", "<style>p{}</style><b>", "<SCRIPT>a</Script>b", "&#x110000;&#xFFFF;&#9;&#13;",
    "<![CDATA[a", "<!doctype", "</a b='>'>c", "<a b='x>c", "<p>&#38;amp;</p>", "<br/>x<br />y<img src=1/>",
    "<a href=1>&nbsp;&nbsp;x&lt", "x&ampy z", "&#x;&#;&#a;", "<a title='a&quot;b'>", "<A HREF=1>", "<scrİpt>a",
    "<td>R&amp;D</td><td>&rsquo;&hellip;&#8211;</td>", "<a href='a.pdf?x=1&amp;y=2&copy=3'>x</a>",
    "﻿<p>​hi there⁠</p>", "<li>a<li>b</ul>", "<tr><td>1<td>2<tr><td>3</table>",
]
TOKENS = ["<", ">", "/", "a", "p", "div", "td", "tr", "li", "script", "style", "title", " ", "\n", "=", "'", '"', "&",
          "amp;", "#38;", "#x26", "lt", "!--", "--", "!", "?", "x", "y", "href", "<a href=", "</a>", "<![CDATA[", "]]>",
          "</", "é", "&nbsp;", "क", "1", ";", "-", "<!doctype", "</script>", "<script>", "\t"]


def parser_cases():
    rng = random.Random(20261208)
    inputs = list(PARSER_INPUTS)
    for _ in range(400):
        inputs.append("".join(rng.choice(TOKENS) for _ in range(rng.randint(1, 25))))
    cases = []
    for html in inputs:
        recorder = Recorder()
        recorder.feed(html)
        cases.append({"html": html, "events": recorder.events, "rest": recorder.rawdata})
    return cases


URL_BASES = ["https://psu.test/careers/", "https://psu.test/careers/index.jsp?x=1#top", "https://psu.test",
             "http://psu.test/a/b/c.html", "https://Psu.Test:8443/a/", "https://psu.test/a/b/"]
URL_HREFS = [
    "", "x.pdf", "./x.pdf", "../x.pdf", "../../../../x.pdf", "/x.pdf", "//other.test/x", "https://other.test", "?page=2",
    "#frag", "x.pdf#p=2", "a b.pdf", "javascript:void(0)", "mailto:a@b.test", "http://psu.test/x.pdf", "http://[bad",
    "http://[::1]/x", "https://[v1.x]/", "https://a.test:99999/x", "HTTPS://A.TEST/X", " \t https://a.test/x\n.pdf",
    "x/../y/./z", "x/..", ".", "..", "//", "///x", "https:x", "http:x", "ftp://a/b", "x?y#z", "%E0%A4%AD.pdf",
    "Adv%20No%2002_2026.pdf", "view.php?token=abc==&id=1", "\\x\\y.pdf", "https://user:pw@a.test/x",
    "https://a.test/क.pdf", "https://℀.test/", "data:text/plain,x", "./", "a//b//c", "?", "#",
]
UNQUOTE = ["%E0%A4%AD", "%E0%A4", "a%20b", "%zz", "%", "100%", "%C3%A9té", "x_y%2Fz", "%e2%82", "%F0%9F%98%80"]


def url_cases():
    cases = []
    for base in URL_BASES:
        for href in URL_HREFS:
            case = {"base": base, "href": href}
            try:
                joined = urljoin(base, href)
                case["join"] = joined
                parts = urlsplit(joined)
                case["split"] = list(parts)
                case["hostname"] = parts.hostname
                try:
                    case["port"] = parts.port
                except ValueError:
                    case["port"] = "error"
            except ValueError:
                case["join"] = "error"
            cases.append(case)
    return cases, [[text, unquote(text)] for text in UNQUOTE]


RULE_TEXTS = [
    "Last date to apply: 10.12.2026", "Closing Date 10/12/2026 (till 6 PM)", "Last Date for online application December 10, 2026",
    "End dt: 2026-12-10", "Applications should reach us on or before 10th December, 2026",
    "Start date 01-12-2026. Last date of receipt of online application and payment of fee 10-12-2026",
    "Last date 01.12.2026. Last date is extended till 15.12.2026", "", "Last date: to be announced",
    "Last date for payment of fee: 10.12.2026", "Last date 31.02.2026", "Certificate issued on or before 10.12.2026",
    "Candidates born on or before 10.12.2000", "Last date 10.12.2026 for post A. Last date 12.12.2026 for post B",
    "Closing date of registration in GOAPS (without late fee) 27th September 2026",
    "Last date to apply has been extended from 01.12.2026 to 15.12.2026", "Last date (earlier 01.12.2026) now 15.12.2026",
    "Last Date : 25-Nov-2026 Date Extended : 15-Dec-2026", "Last date 25.11.2026 extended by two weeks",
    "Last date 25.11.2026. Extended by two weeks",
    "Last date to apply is 21 days from the date of publication in Employment News dated 01.11.2026",
    "Last Date:  | Published on: 01.11.2026", "Last date: 10.12.26 | Date of upload: 01.11.2026",
    "Apprenticeship training may be extended up to 31.03.2026. Last date to apply 20.12.2026",
    "Candidates who apply must have completed the degree on or before 31.07.2026",
    "Opening Date Closing Date 01.12.2026 15.12.2026", "final marks are declared on or before 30.06.2026",
    "Candidates may apply if their final marks are declared on or before 30.06.2026",
    "Cut off date for age/qualification will be last date i.e. 01.11.2026",
    "Application fee must be submitted on or before 25.11.2026",
    "Candidates fulfilling the eligibility criteria may apply on or before 20.12.2026. "
    "Hard copies submitted by post must be received on or before 25.11.2026.",
    "Last date for submission of application and fee: 15.12.2026", "Application fee: Rs 500. Last date to apply: 15.12.2026",
    "Applications along with fee must reach on or before 15.12.2026",
    "Last date extended to 01.12.2026, further extended by a week", "Last date: 10 Dec, 24:00 hrs",
    "Last date 08.12.2026. Any corrigendum, time extension etc. will be on our site", "Last date: 10-Dec-26",
    "Total No. of Posts: 45", "Medical Officer - 02 Posts on fixed term", "5 posts in Pune and 7 posts in Delhi",
    "RPwD Act 2016 posts", "Bharat Electronics Limited needs doctors. Main gate, TO BE filled",
    "B.E/B.Tech in Electronics & Communication with valid GATE score, or Diploma",
    "Upper age limit: 28 years as on 01.11.2026. Upper age limit is relaxable by 10 years for PwBD",
    "Last date to apply: 10.12.2026. Total posts: 45. B.E/B.Tech in ECE. Upper age limit 28 years",
    "अंतिम तिथि १५.१२.२०२६ Last date १५.१२.२०२६", "Total posts: ४५", "Upper age limit: ३० years",
    "Maximum age 32 years for post A, 40 years for B. Age limit 45 years for C.", "gate pass 2026; GATE 2026 score",
    "Last date\r\nfor receipt\r\nof application 12.12.2026\r\n", "Last date 10.12.2026 / 15.12.2026",
    "Last date 2026-12-10 revised to 2026-12-20", "date of closing: 5th of January 2027",
]


def rule_cases():
    return [{"text": text, "last_date": psu_rules.read_last_date(text), "summary": psu_rules.summarise(text),
             "summary_with_date": psu_rules.summarise(text, "2026-12-10")} for text in RULE_TEXTS]


SNIPPETS = [
    ("""<table><tr><th>No</th><th>Post</th><th>Last Date</th><th>Details</th></tr>
        <tr><td>12/2026</td><td>Graduate Engineer Apprentices (ECE)</td><td>13-Dec-2026</td>
        <td><ul><li><a href="Advt_12.pdf">Advertisement</a> (pdf / 586 KiB)<li><a href="Advt_12_Hindi.pdf">Hindi</a>
        <li><a href="annexure.pdf">Annexure</a><li><a href="corr.pdf">Corrigendum</a></ul></td></tr></table>""", None),
    ("""<div><h2>Selection of Trainee Engineers for Panchkula Unit</h2><div><h3>Advertisements</h3>
        <div><a href="te.pdf">Detailed Advertisement - Click Here - [pdf, 1.53 MB]</a></div>
        <div><a href="https://apply.test/te">Click here to Apply</a></div></div><p>Last Date to Apply: 10-12-2026</p></div>
        <div><h2>Recruitment of Teachers</h2><div><a href="t.pdf">Detailed Advertisement - Click Here</a></div></div>""", None),
    ('<p><a href="a.pdf">Walk-in interview for Project Engineers (2 MB, PDF) Read More</a></p>', None),
    ("<table><tr><td>Walk-in-interview for Scientific Assistant</td><td><a href='v1.pdf'></a></td></tr>"
     "<tr><td>Walk-in-interview for Scientific Assistant</td><td><a href='v2.pdf'></a></td></tr></table>", None),
    ('<li><h5>Recruitment of Executive Trainees, Advt.18/26.</h5><a href="view.php?token=abc">Adv English</a></li>', None),
    ('<nav><ul><li><a href="/app">Engagement of Apprentices</a></li></ul></nav>'
     '<a href="/switch?destination=/recruitments">Recruitment colour theme dark</a>'
     '<a href="/careers/?page=2">Recruitment notifications page two</a><a href="#top">Recruitment of Trainees</a>'
     '<a href="javascript:x()">Recruitment of Trainees</a><a href="mailto:a@b.c">Recruitment of Trainees</a>'
     '<a href="http://[bad">Recruitment of Trainees</a>', None),
    ('<a href="e.pdf">Recruitment of ITI Fitter-English</a><a href="h.pdf">Recruitment of ITI Fitter-Hindi</a>'
     '<a href="h2.pdf">आईटीआई फिटर की भर्ती</a>', None),
    ('<a href="h2.pdf">आईटीआई फिटर की भर्ती</a><a href="h3.pdf">प्रशिक्षु भर्ती २०२६</a>', None),
    ("".join(f'<li><a href="{y}.pdf">Recruitment of Engineers Advt {y}</a></li>' for y in (2023, 2024, 2025, 2026)), None),
    ('<a href="1.pdf">Recruitment of Doctors</a><a href="2.pdf">Recruitment of Engineer Trainees</a>', "engineer"),
    ("", None),
    ('<a href="x.pdf">Walk-in for result oriented engineers for various posts</a>', None),
    ('<ul class="main-menu"><li><a href="/r2026.pdf">Recruitment of Engineers 2026</a></li></ul>'
     '<footer><a href="/f.pdf">Recruitment of Clerks</a></footer>', None),
    ('<div class="card"><h4>ISRO: Inviting applications for Scientists</h4><p>Last date 20.12.2026</p>'
     '<a href="/isro1.html">Read More</a></div><div class="card"><h4>Extension of last date: Inviting applications for Scientists'
     '</h4><p>Last date extended to 30.12.2026</p><a href="/isro1.html">Read More</a></div>', None),
    ('<table><tr><td>1</td><td>Recruitment of Officers &amp; Engineers (E2) &ndash; 2026</td>'
     '<td><a href=" /docs/Adv%2001_2026.pdf ">Download</a> <a href="/docs/apply">Apply Online</a></td></tr></table>', None),
    ('<p>Last date 10.12.2026</p><a href="http://psu.test/careers/old-archive/x.pdf">Recruitment of Engineers</a>'
     '<a href="https://psu.test/careers/">Recruitment of Engineers</a><a href="http://psu.test/n.pdf">Recruitment of Nurses</a>', None),
    ('<div><span>Post 1</span><a href="1.pdf">Advertisement</a></div><div><span>Engagement of Consultants 2026</span>'
     '<a href="2.pdf">Advertisement</a><a href="2h.pdf">Advertisement Hindi</a></div>', None),
    ('<a href="https://psu.test/careers/view?sid=1">Engagement of Advisor (Finance) on contract</a>'
     '<a href="https://psu.test/careers/view?sid=2">Engagement of Young Professionals and Advisors</a>', None),
]


def snippet_cases():
    return [{"html": html, "filter": fetch_filter, "url": PAGE, "year": NOW.year,
             "notices": [vars(n) for n in find_notices(html, PAGE, fetch_filter, NOW)],
             "advert_pdf": find_advert_pdf(html, PAGE), "page_text": page_text(html)}
            for html, fetch_filter in SNIPPETS]


def sha(text):
    return hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()


def page_cases():
    index_file = FIXTURES / "index.json"
    if not index_file.exists():
        return []
    cases = []
    for name, item in json.loads(index_file.read_text(encoding="utf-8")).items():
        html = (FIXTURES / item["file"]).read_bytes().decode("utf-8", "replace")
        text = page_text(html)
        cases.append({"name": name, "file": item["file"], "url": item["final_url"], "year": 2026,
                      "notices": [vars(n) for n in find_notices(html, item["final_url"], None, NOW.replace(year=2026))],
                      "page_text_sha256": sha(text), "page_text_length": len(text)})
    return cases


def pypdf_texts():
    """Text of every saved PSU PDF, read by pdf_text.py (pypdf) like on King's PC. Kept in a file (slow)."""
    cache = FIXTURES / "pypdf_texts.json"
    texts = json.loads(cache.read_text(encoding="utf-8")) if cache.exists() else {}
    folder = DOWNLOADS / "psu"
    for path in sorted(folder.glob("*/*.pdf")):
        key = path.relative_to(folder).as_posix()
        if key not in texts:
            try:
                texts[key] = psu_download.read_pdf(path)
            except Exception as error:  # noqa: BLE001 - an unreadable PDF is a case too
                print("unreadable:", key, error)
                texts[key] = None
    cache.write_text(json.dumps(texts), encoding="utf-8")
    return texts


def details_of(text):
    """add_details' details for a PDF notice whose text is `text` (None = unreadable)."""
    if text is None:
        return None
    return " | ".join(filter(None, [psu_rules.summarise(text), psu.SCANNED if text == "" else ""])) or psu.NOTHING_FOUND


def pdf_cases(texts):
    cases = []
    for key, text in sorted(texts.items()):
        case = {"file": key, "readable": text is not None, "last_date": psu_rules.read_last_date(text or ""),
                "details": details_of(text), "rules_text_sha256": sha(text) if text is not None else None}
        if key in PDFJS_DIFFERENCES:
            case["pdfjs"] = PDFJS_DIFFERENCES[key]
        cases.append(case)
    return cases


def notice_page_cases():
    """read_notice on saved notice pages; their advertisement PDFs come from downloads/psu when saved there."""
    folder = FIXTURES / "notice_pages"
    index_file = folder / "index.json"
    if not index_file.exists():
        return []
    index = json.loads(index_file.read_text(encoding="utf-8"))
    files = {url: folder / item["file"] for url, item in index.items()}

    def fake_download(url, session=None):
        if url in files:
            return index[url]["final_url"], files[url].read_bytes()
        path = psu_download.safe_path(url)
        if path.exists():
            return url, path.read_bytes()
        raise OSError(f"not saved: {url}")

    cases = []
    scratch = FIXTURES / "read_pdf_scratch"  # read_pdf needs a file; removed again below
    for url, item in index.items():
        html = files[url].read_bytes().decode("utf-8", "replace")
        text = page_text(html)[: psu.MAX_LETTERS]
        with patch.object(psu, "download", fake_download), \
                patch.object(psu, "save_pdf", lambda u, c: psu_download.save_pdf(u, c, scratch)), \
                patch.object(psu, "DELAY_SECONDS", 0), patch.object(psu.log, "warning"):
            notice_text, last_date, scanned = psu.read_notice(url, None)
        advert = find_advert_pdf(html, item["final_url"])
        saved = bool(advert) and psu_download.safe_path(advert).exists()
        cases.append({"url": url, "file": item["file"], "final_url": item["final_url"], "page_text_sha256": sha(text),
                      "advert_pdf": advert, "pdf_saved": saved,
                      # where the advertisement is saved, inside downloads/psu (the TypeScript test reads it there)
                      "pdf_file": psu_download.safe_path(advert).relative_to(psu_download.PSU_FOLDER).as_posix()
                      if saved else None,
                      "result": {"summary": psu_rules.summarise(notice_text or ""), "last_date": last_date,
                                 "scanned": scanned, "has_text": notice_text is not None}})
    shutil.rmtree(scratch, ignore_errors=True)
    return cases


# --- whole checks (psu.complete through check_company), with made-up notices -------------------------------------
class Repo:
    """In-memory database rows, like tests/test_checker.FakeRepository, but keeping every saved column."""

    def __init__(self, company):
        self.company = company
        self.rows = {}  # external_id -> row
        self.waiting = set()

    def get_notices(self, company_id):
        return {ext: {"is_open": r["is_open"], "details": r["details"], "last_date": r["last_date"]}
                for ext, r in self.rows.items()}

    def get_open_job_ids(self, company_id):
        return {ext for ext, r in self.rows.items() if r["is_open"]}

    def save_jobs(self, company_id, jobs, with_details=False, alert_ids=()):
        for job in jobs:
            self.rows[job.external_id] = {"title": job.title, "url": job.url, "details": job.details,
                                          "last_date": job.last_date, "is_open": True}
            if job.external_id in alert_ids:
                self.waiting.add(job.external_id)

    def mark_closed(self, company_id, external_ids):
        for ext in external_ids:
            self.rows[ext]["is_open"] = False

    def mark_checked(self, company_id):
        self.company["last_checked_at"] = "now"


def scenario(name, steps):
    """steps: [{fetched: [[id, last_date or None, url or None]], reads: [[text, date, scanned] or 'error'], now}]"""
    company = {"id": "c", "name": "c", "ats_type": "psu", "ats_slug": PAGE, "last_checked_at": None}
    repo = Repo(company)
    for step in steps:
        jobs = [Job(external_id=ext, title=f"Notice {ext}", location="", url=url or f"https://psu.test/{ext}.pdf",
                    last_date=last_date) for ext, last_date, url in step["fetched"]]
        reads = [OSError("down") if read == "error" else tuple(read) for read in step.get("reads", [])]
        now = datetime.fromisoformat(step["now"]) if "now" in step else NOW
        with patch.object(psu, "read_notice", side_effect=reads) as opened, patch.object(psu, "DELAY_SECONDS", 0), \
                patch.object(psu.log, "warning"), patch("watcher.checker.log.warning"):
            result = check_company(company, repo, fetch=lambda *a: jobs, now=now)
        step["expect"] = {
            "notified": [job.external_id for job in result.to_notify],
            "opened": opened.call_count,
            "suspicious": result.suspicious_empty,
            "rows": {ext: dict(row) for ext, row in sorted(repo.rows.items())},
            "waiting": sorted(repo.waiting),
            "checked": company["last_checked_at"] == "now",
        }
    return {"name": name, "steps": steps}


def j(ext, last_date=None, url=None):
    return [str(ext), last_date, url]


SCANNED = [None, None, True]


def scenario_cases():
    many = [j(i) for i in range(psu.MAX_DOCUMENTS + 4)]
    return [
        scenario("new notices are opened; closed ones stored but not notified", [
            {"fetched": [j(1)], "reads": [[None, None, False]]},
            {"fetched": [j(1), j(2), j(3)], "reads": [[None, "2026-12-01", False], ["Diploma", "2026-12-20", False]]},
        ]),
        scenario("a closed notice that is extended alerts once", [
            {"fetched": [j(1, "2026-12-01")]},
            {"fetched": [j(1, "2026-12-15")], "reads": [["Diploma", None, False]]},
            {"fetched": [j(1, "2026-12-15")]},
            {"fetched": [j(1, "2026-12-20")]},
        ]),
        scenario("extended without a date alerts once", [
            {"fetched": [j(1, "2026-12-01")]},
            {"fetched": [j(1, "")], "reads": [["Diploma", "2026-12-01", False]]},
            {"fetched": [j(1, "")]},
        ]),
        scenario("notices without details are tried again later but not forever", [
            {"fetched": many, "reads": ["error"] + [SCANNED] * (psu.MAX_DOCUMENTS - 1)},
            {"fetched": many, "reads": ["error", SCANNED, SCANNED]},
            {"fetched": many, "reads": [SCANNED] * 3},
            {"fetched": many},
        ]),
        scenario("a notice that comes back keeps its details", [
            {"fetched": [j(1), j(2)], "reads": [["Diploma", None, False]] * 2},
            {"fetched": [j(2)]},
            {"fetched": [j(1), j(2)], "reads": ["error"]},
        ]),
        scenario("changing links are replaced by the notice page; an empty page is suspicious", [
            {"fetched": [j(1, None, "https://psu.test/view.php?token=abc")], "reads": [["Posts: 4 posts", None, False]]},
            {"fetched": [j(1, None, "https://psu.test/view.php?token=xyz"), j(2, "2026-12-30")],
             "reads": [["Total posts: 12. B.Tech. Upper age limit 30 years", "2026-12-11", False]]},
            {"fetched": []},
        ]),
        scenario("the last day is still open in India until midnight", [
            {"fetched": [j(1)], "reads": [[None, None, False]]},
            {"fetched": [j(1), j(2, "2026-12-04")], "now": "2026-12-04T18:00:00+00:00"},
            {"fetched": [j(1), j(3, "2026-12-04")], "now": "2026-12-04T18:31:00+00:00"},
        ]),
        scenario("page dates: unclear, earlier, later", [
            {"fetched": [j(1, "2026-12-10"), j(2, "2026-12-10")], "reads": [["x", None, False]] * 2},
            {"fetched": [j(1, ""), j(2, "2026-12-05")]},
            {"fetched": [j(1, "2026-12-01"), j(2, "")], "now": "2026-12-08T06:00:00+00:00"},
        ]),
    ]


def main():
    urls, unquotes = url_cases()
    texts = pypdf_texts() if (DOWNLOADS / "psu").is_dir() else {}
    cases = {
        "about": "Made by code/tests/fixtures/make_psu_cases.py from the Python reader. Do not edit by hand.",
        "now": NOW.isoformat(),
        "page": PAGE,
        "parser": parser_cases(),
        "unescape": [[s, __import__("html").unescape(s)] for s in
                     ["&amp;&lt;&gt;", "&ampx", "&notin;&notit;", "&#x1F600;", "&#0;&#128;&#159;", "&;&#;", "&AMP;&Amp;"]],
        "urls": urls,
        "unquote": unquotes,
        "rules": rule_cases(),
        "snippets": snippet_cases(),
        "pages": page_cases(),
        "notice_pages": notice_page_cases(),
        "pdfs": pdf_cases(texts),
        "scenarios": scenario_cases(),
    }
    OUT.write_text(json.dumps(cases, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"Wrote {OUT} ({OUT.stat().st_size // 1024} KB): {len(cases['parser'])} parser, {len(urls)} url, "
          f"{len(cases['rules'])} rule, {len(cases['pages'])} page, {len(cases['pdfs'])} PDF, "
          f"{len(cases['notice_pages'])} notice page, {len(cases['scenarios'])} scenario cases")


if __name__ == "__main__":
    main()

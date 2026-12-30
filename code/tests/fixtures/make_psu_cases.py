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
from watcher.psu_lists import read_page  # noqa: E402
from watcher.psu_page import find_advert_pdf, find_notices, is_old, page_text  # noqa: E402

OUT = Path(__file__).with_name("psu_cases.json")
DOWNLOADS = CODE.parent / "downloads"
FIXTURES = DOWNLOADS / "psu_fixtures"
PAGE = "https://psu.test/careers/"
NOW = datetime(2026, 12, 4, 6, 0, tzinfo=timezone.utc)

# pdf.js (TypeScript) reads these PDFs differently from pypdf, so the rules find other facts. Value = what pdf.js
# gives (the TypeScript test checks it, so a library update that changes it is noticed) and why.
PDFJS_DIFFERENCES = {
    "bel-india.in/WEB_Advt_CBIC_25Posts_Final1-c332a4ff.pdf": {
        "last_date": "2027-01-06", "details": "Qualification mentioned: B.E/B.Tech, Electronics/ECE | Age limit: 28 years",
        "why": "pypdf puts a few more spaces between 'Last date' and the date, so it is just too far away; pdf.js finds it",
    },
    "www.isro.gov.in/Advertisement_NESAC_30092026-6ab8d7b5.pdf": {
        "last_date": "2026-10-31", "details": "Age limit: 56 years",
        "why": "pypdf misses the sentence 'The last date for receipt of application is 31.10.2026'; pdf.js reads it",
    },
    "www.eximbankindia.in/Detailed_SRD_Advertisement_for_Website_11-09-2026-b8db658b.pdf": {
        "last_date": "", "details": "Open the notice to see the details",
        "why": "pypdf puts more spaces and lines between 'registration' and 'candidates who have changed their name', so it is "
               "just too far away to look like a changed last date; both readers store no last date",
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
    # SSC: the fee has its own, later last date; the Coast Guard's papers must stay valid until 31 Dec 2027
    "Last date and time for receipt of online applications 30.09.2026 (23:00 hrs) Last date and time for online fee payment 01.10.2026",
    "Last date and time for receipt of Online Application Form 22.09.2026 Last date and time for making online fee payment 23.09.2026",
    "uploaded on or before closing date of application and the validity of all documents has to be at least up to 31 Dec 27 during",
    "Last date for receipt of valid applications: 15.01.2027", "Last date 15.01.2027, certificate valid up to 31.03.2027",
    "closing date of application and certificates valid upto 31.12.2027", "closing date, papers valid till 31.12.2027",
    "Applications will be accepted 'Online only' from 06 OCT (1100 HRS) TO 21 OCT 26 (1730 HRS). Candidates are to login",
    "Application will be accepted online from 01.12.2026 to 21.12.2026 (6 PM)", "Applications accepted from all States up to 21.12.2026",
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


ROWS = """<table><tr><th>Sr No</th><th>Post</th><th>Last Date</th></tr>
  <tr><td>1</td><td>Manager (Finance)</td><td>15-01-2027</td></tr>
  <tr><td>2</td><td>Accounts Officer</td><td>01-09-2026</td><td><a href="ao_hindi.pdf">Hindi</a><a href="ao.pdf">View</a></td></tr>
  <tr><td>3</td><td>Result of Clerk</td><td>01-09-2026</td></tr><tr><td>4</td><td>Constable 2024</td><td></td></tr></table>"""
CARDS = """<a href="/apply/one"><div class="card new"><h3>Canara</h3><p>Officers, Scale II</p><div class="d">24-Dec-26 09-Jan-27</div></div></a>
  <a href="/apply/two"><div class="card"><h3>SBI</h3><p>Clerks</p><div class="d">to be announced</div></div></a>
  <div class="card"><h3>No text here</h3></div><div class="cards"><h3>Other</h3><p>Not a card</p></div>"""
JSON_LIST = json.dumps({"data": {"total": 5, "rows": [
    {"subject": "Notification for the post of GM &amp; AGM", "end": "2027-01-12T00:00", "file": "careers\\gm agm (1).pdf", "closed": False},
    {"subject": "Notification for the post of GM &amp; AGM", "end": "2027-01-20", "file": "second.pdf", "closed": False},
    {"subject": "Final result of the recruitment", "end": None, "file": "r.pdf", "closed": False},
    {"subject": "Recruitment of Drivers", "end": "2027-01-20", "file": "d.pdf", "closed": True},
    {"subject": "Recruitment of Nurses", "end": "", "docs": [{"path": "x"}], "closed": False},
    {"subject": 7}, {"subject": "Recruitment of Clerks", "issued": "2026-01-02", "file": "c.pdf", "closed": False}]}})
JSON_HINT = "json:title=subject, last=end, date=issued, file=file, base=https://files.test/up/, page=https://psu.test/jobs, only=closed:false"
# Links that stop at the dot, and undated copies of an old advertisement (NOW is 4 Dec 2026).
SHOW_MORE = """<div><h3>Recruitment of Officer Trainees Advt No. 02/2026</h3>
    <div><a href="files/Advt%2002_2026.">Detailed Advertisement</a> <a href="n6.">Notice-6 dated 01.09.2026</a></div>
    <div class="more"><a href="files/Advt%2002_2026.pdf">Detailed Advertisement</a> Notice-1 dated 02.03.2026</div></div>"""
CARD = """<li><div><h5>Advt No. {0} - Open <a href="login.php">Apply</a> <span>Time Left: --</span></h5>
    <ul><li><b>Advertisement text: </b>{1}</li></ul><ul><li><a href="view.php?token={0}a">Adv English</a></li>
    <li><b>Application Start dt: </b>2026-11-{2}</li><li><b>End dt: </b>2026-12-{2}</li></ul>
    <ul><li>(Dated: 2026-11-{2}): Recruitment of Assistant Officer (Communication), Advt.{0}. Portal open to {2}-12-2026</li>
    <li><a href="view.php?token={0}b">Short Ad</a></li></ul></div></li>"""
NTPC_LISTS = """<ul><li><div><h5>Recruitment of Assistant Officer (Communication), Advt.20/26. Portal open to 12-12-2026</h5>
    <ul><li><a href="view.php?token=x">Adv English</a></li><li>End dt: 2026-12-12</li></ul></div><a href="login.php">Apply</a></li></ul>
    <ul class=second>""" + CARD.format("20/26", "Assistant Officer", 12) + CARD.format("19/26", "Assistant Officer", 14) + "</ul>"
SNIPPETS += [(html, None) for html in (
    SHOW_MORE,
    SHOW_MORE.replace("Advt%2002_2026.pdf", "X").replace("Advt%2002_2026.", "Advt%2002_2026.pdf").replace("X", "Advt%2002_2026."),
    SHOW_MORE.replace("01.09.2026", "01.03.2026"),
    # no real copy: listed alone, never instead of another document, not once that document is old
    """<ul><li><a href="Advt_Clerk.">Recruitment of Clerks</a></li></ul>""",
    """<ul><li><a href="Advt_Clerk_2026.">Recruitment of Clerks</a></li><li><a href="clerk.pdf">Recruitment of Clerks</a></li></ul>""",
    """<ul><li><a href="Advt_Clerk_2026.">Recruitment of Clerks</a></li><li><a href="clerk_02.03.2026.pdf">Recruitment of Clerks</a></li></ul>""",
    # the advertisement is old: its Hindi copy and the apply page are not new notices; a dated or better one is
    """<div><h3>Engagement of Hindi Translators</h3><p><a href="Advt_02.03.2026.pdf">Advertisement</a></p>
        <p><a href="hindi.pdf">Hindi Advertisement</a></p><p><a href="https://apply.test/">Apply online</a></p></div>""",
    """<ul><li><a href="KP_08.pdf">Recruitment of Executives</a> dated 02.03.2026</li>
        <li><a href="KP_29.pdf">Recruitment of Executives</a> dated 02.11.2026</li></ul>""",
    """<ul><li><a href="iti-2.pdf">Engagement of ITI Apprentices for one year</a></li>
        <li><a href="iti_02.03.2026.pdf">Engagement of ITI Apprentices for one year</a></li></ul>""",
    # NTPC, Dec 2026: the same adverts in a second list with their own words, a log-in link and no lasting links
    NTPC_LISTS,
    NTPC_LISTS.replace("Advt.20/26", "at Barh").replace("Advt No. 20/26", "Advt No. Barh/02/2026"),
    NTPC_LISTS[NTPC_LISTS.index("<ul class=second>"):],
    """<ul><li><a href="old">Recruitment of Drivers</a> dated 02.03.2026</li><li><a href="advt.pdf">Recruitment of Drivers</a></li></ul>""",
)]

HINT_SNIPPETS = [  # (text, companies.fetch_filter): the options of psu_lists.py
    (ROWS, "box:tr ;; title:2 ;; link:no"), (ROWS, "box:tr ;; title:2+3"), (ROWS, "box:tr ;; title:2 ;; officer"),
    (ROWS, "box:tr ;; title:9"), (ROWS, "box:tr ;; title:2 ;; not:^accounts ;; first:1"),
    (CARDS, "box:.card ;; title:h3+p ;; last:.d"), (CARDS, "box:div.card, .cards ;; title:p ;; id:title"),
    ('<ul><li>Centralised Employment Notice (06/2026) Indicative Notice for Level 1</li><li>(05/2026) Results</li></ul>',
     "box:li ;; take:\\((\\d\\d/20\\d\\d)\\)\\s+Indicative ;; say:Railway Boards: notice CEN {} ;; link:no"),
    (JSON_LIST, JSON_HINT), (JSON_LIST, JSON_HINT + " ;; days:9000 ;; ^recruitment"), ("{}", JSON_HINT), ("[]", "json:title=t"),
    ("<p>There are no current openings at the moment</p>", None), ("<p>Welcome to our careers page</p>", None),
    ("<p>No vacancies</p>", "box:tr ;; title:1"), ('<a href="r.pdf">Final results of the recruitment of clerks</a>', None),
    ('<li><a href="/v?token=1">Recruitment of Clerks, Advt No. 7/2026</a></li>', "id:title"),
    ('<li><a href="1.pdf">Recruitment of Clerks</a></li><li><a href="2.pdf">Recruitment of Drivers</a></li>', "not:clerk"),
    ('<li><a href="1.pdf">Recruitment of Clerks</a></li>', "not:clerk"),
    # titles that need cleaning, and links whose text is no title
    ('<a href="1.pdf">\u27a4 Recruitment of: Fitters (opens in new tab)</a><a href="2.pdf">Vacancy_List.pdf</a>'
     '<a href="3.pdf">Notification PDF for Engagement of Doctors.pdf</a><a href="4.pdf">Recruitment of Welders open_in_new 2.5 MB</a>'
     '<a href="5.pdf">रिक्ति परिपत्र / Vacancy Circular for the post of Engineer</a><a href="6.pdf">Recruitment details</a>', None),
    # old notices without a last date; one with a last date is judged by that date
    ("".join(f'<li>{text}<a href="{n}.pdf">Recruitment of Post {n}</a></li>' for n, text in enumerate(
        ["Published 02.01.2026", "Published 02.01.2026, Last date 31.12.2026", "Published 01.11.2026", "Year 2025",
         "For 2026-27, published 02.01.2026", "Dated 05.02.2025, extended in 2026", ""], 10))
     + '<li><a href="/uploads/2026-01/a.pdf">Recruitment of Post 30</a></li>', None),
]
# Titles that must come through, and titles that must not (tests/test_psu.py says which is which).
OPENING_TITLES = [
    "Notice regarding engagement of Apprentices for 2026-27", "Notice No. 12/2026 - Recruitment of Junior Engineers",
    "Link for online application - Recruitment of Graduate Apprentices 2026",
    "Information Brochure - Recruitment of Executive Trainees through GATE 2026",
    "Advertisement pertaining to recruitment of Assistant Managers", "Recruitment of Assistant Managers (Status: Open)",
    "Recruitment of Nurses (closure date 15.01.2027)", "Engagement of Consultants (Retired personnel may also apply)",
    "Recruitment of Officers in various scales (Regular, Contractual & on Deputation)",
    "Recruitment of DGM (Finance) & other posts on Contract/ Deputation basis",
    "Notification for the posts of Director (Finance), Manager (HR) and Assistant Officer",
    "Director, DRDO invites applications for Junior Research Fellowship", "Recruitment in the Directorate of Printing",
    "Recruitment of Assistant Director (Systems)", "Recruitment of Deputy Director (Technical)",
    "Walk-in interview for Project Associate, Office of the Chairman", "Recruitment of MD Physicians",
    "JRF post: absorption spectroscopy of gases",
]
OTHER_TITLES = [
    "Notice regarding skill test of the recruitment 2026", "Notice No. 12/2026", "Notice 5 - Interview dates",
    "Link for admit card - Recruitment of Clerks", "Link for payment of fee for the recruitment", "Information Brochure for PhD admission",
    "Office order pertaining to recruitment cell", "Application status of recruitment 2026", "Closure of recruitment 02/2026",
    "Engagement of retired officers", "Recruitment of Clerks (Status: result declared)",
    "Filling up of 5 posts of Upper Division Clerk on deputation basis (including short-term contract)",
    "Recruitment of Manager on Deputation basis from Regular Employees of Government",
    "Filling up of the post of Traffic Manager by absorption through Composite Method",
    "Advertisement for the post of Director(Technical) in ECIL", "Vacancy Notification - Director (Projects)",
    "Selection of the post of Chairman & Managing Director, Garden Reach Shipbuilders & Engineers Limited",
    "Selection for the post of Director (Rail and Metro Business), a schedule 'A' CPSE", "Advt. No 126/2026, Ref 7/78/2026-PESB",
    "Advertisement for MD, a subsidiary of the company", "Recruitment of Company Secretary: प्रतिनियुक्ति",
]


def links(titles):
    return "".join(f'<li><a href="/n{i}.pdf">{title}</a></li>' for i, title in enumerate(titles))


HINT_SNIPPETS += [
    (links(OPENING_TITLES), None), (links(OTHER_TITLES), None),
    # half loaded: a link beside the list proves nothing about the list; the list itself with only results does
    ('<p>Database error</p><footer><a href="/r.pdf">Recruitment results</a></footer>', None),
    ('<p>Database error</p><a href="/r.pdf">Recruitment of Clerks: result</a>', "not:driver"),
    ('<p>Database error</p>', "box:tr ;; title:1"), ("<table><tr><td>Result of Clerks</td></tr></table>", "box:tr ;; title:1"),
    # ids without the part that only says when the file was put there; the full address is opened
    ('<a href="/a.pdf?v=1.4.113">Recruitment of Clerks</a><a href="/b.pdf/uuid?t=1797933817281">Recruitment of Drivers</a>'
     '<a href="/b.pdf/uuid2?t=1797933817281&download=true">Recruitment of Nurses</a><a href="/view.php?v=12">Recruitment of Cooks</a>'
     '<a href="/view.php?id=3&t=5">Recruitment of Tailors</a><a href="/x.pdf?id=3&t=1797933817281">Recruitment of Welders</a>', None),
    ('<table><tr><td>3. Recruitment of Officers</td><td><a href="/o.pdf?v=2">View</a></td></tr></table>', "box:tr ;; title:1"),
    ('[{"t": "Recruitment of Clerks", "f": "c.pdf?t=1797933817281"}, {"t": "Recruitment of Drivers on deputation", "f": "d.pdf"}]',
     "json:title=t, file=f, base=https://files.test/"),
]
JANUARY = datetime(2027, 1, 10, 6, 0, tzinfo=timezone.utc)
OLD_CASES = [  # title, text around it, last date, now
    ("Recruitment 2024", "", None, NOW), ("Recruitment 2024", "", "2026-12-31", NOW), ("Recruitment 2025", "", None, NOW),
    ("Recruitment 2025", "", "2026-12-31", NOW), ("Recruitment 2025", "", None, NOW.replace(month=2)),
    ("Recruitment 2025-26", "", None, NOW), ("Recruitment 2025-2026", "", None, NOW), ("Advt 2025-11", "", None, NOW),
    ("Post", "dated 01.01.2026", None, NOW), ("Post", "dated 01.01.2026", "", NOW), ("Post", "dated 01.09.2026", None, NOW),
    ("Post", "", None, NOW), ("Post", "dated 01.01.2026 for the year 2027", None, NOW), ("Advt 5/2026", "dated 03.12.2025", None, NOW),
    ("Post 2024", "extended to 20.12.2026", None, NOW), ("Post", "2024, new date 20.12.2026", None, NOW),
    # a last date that has not passed wins, but not one more than 120 days ahead
    ("Advt. 2024/03 (re-opened)", "", "2026-12-20", NOW), ("Advt. 2024/03", "", "2026-12-04", NOW),
    ("Advt. 2024/03", "", "2026-12-03", NOW), ("Advt. 2024/03", "", "2027-04-03", NOW), ("Advt. 2024/03", "", "2027-04-04", NOW),
    ("CEN 06/2024 Recruitment", "", "2026-12-31", NOW), ("Recruitment 2025-26", "", "2027-01-20", JANUARY),
    ("Recruitment 2025-26", "", "2026-12-20", JANUARY), ("Recruitment 2025-26", "", None, JANUARY),
    ("Recruitment 2024-25", "", "2025-03-01", JANUARY), ("Recruitment 2024-25", "", None, JANUARY),
    # a financial year is old six months after its end, when nothing newer stands there
    ("Apprentices FY 2025-26", "", None, datetime(2026, 9, 30, 6, 0, tzinfo=timezone.utc)),
    ("Apprentices FY 2025-26", "", None, datetime(2026, 10, 1, 6, 0, tzinfo=timezone.utc)),
    ("Apprentices FY 2025-26", "dated 05.11.2026", None, NOW), ("Advt HRM/2025-26/03", "", None, NOW), ("Advt HRM/2026-27/03", "", None, NOW),
    ("Apprentices 2025\u201326", "", None, NOW), ("File 2025-11", "2026", None, NOW),
    ("Post", "08.04.2026", None, NOW), ("Post", "07.04.2026", None, NOW), ("Post", "dated 31.02.2026", None, NOW),
]


def notice_rows(text, url, fetch_filter, now):
    notices, readable = read_page(text, url, fetch_filter, now)
    return {"notices": [vars(n) for n in notices], "readable": readable}


def snippet_cases():
    return [{"html": html, "filter": fetch_filter, "url": PAGE, **notice_rows(html, PAGE, fetch_filter, NOW),
             "advert_pdf": find_advert_pdf(html, PAGE), "page_text": page_text(html)}
            for html, fetch_filter in SNIPPETS + HINT_SNIPPETS]


def old_cases():
    return [{"title": title, "around": around, "last_date": last_date, "now": now.isoformat(),
             "old": is_old(title, around, now, last_date)} for title, around, last_date, now in OLD_CASES]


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
        cases.append({"name": name, "file": item["file"], "url": item["final_url"],
                      "notices": [vars(n) for n in find_notices(html, item["final_url"], None, NOW)],
                      "page_text_sha256": sha(text), "page_text_length": len(text)})
    return cases


def hint_page_cases():
    """The pages of migration step 25 with their hints (companies.fetch_filter), as saved on the day in the index."""
    cases = []
    for folder in ("step25", "step27"):  # step27: SSC and NTPC as they were on 30 Dec 2026
        index_file = FIXTURES / folder / "index.json"
        if not index_file.exists():
            return []
        index = json.loads(index_file.read_text(encoding="utf-8"))
        now = datetime.fromisoformat(index["now"])
        cases += [{"name": item["name"], "file": f"{folder}/{item['file']}", "url": item["url"], "filter": item["filter"],
                   "now": index["now"], **notice_rows((FIXTURES / folder / item["file"]).read_bytes().decode("utf-8", "replace"),
                                                       item["url"], item["filter"], now)} for item in index["pages"]]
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


def scenario(name, steps, fetch_filter=None):
    """steps: [{fetched: [[id, last_date, url, details, dated (each or None)]], reads: [[text, date, scanned] or 'error'], now}]"""
    company = {"id": "c", "name": "c", "ats_type": "psu", "ats_slug": PAGE, "last_checked_at": None,
               "fetch_filter": fetch_filter}
    repo = Repo(company)
    for step in steps:
        jobs = [Job(external_id=ext, title=f"Notice {ext}", location="", url=url or f"https://psu.test/{ext}.pdf",
                    last_date=last_date, details=details, dated=dated, unverified=ext == psu.NO_NOTICES)
                for ext, last_date, url, details, dated in step["fetched"]]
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
    return {"name": name, "filter": fetch_filter, "steps": steps}


def j(ext, last_date=None, url=None, details=None, dated=None):
    return [str(ext), last_date, url, details, dated]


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
        scenario("a notice with a date on the page that could not be opened is opened later", [
            {"fetched": [j(1, "2026-12-20")], "reads": ["error"]},
            {"fetched": [j(1, "2026-12-20")], "reads": [["Diploma", None, False]]},
        ]),
        scenario("a notice that was away (half-loaded page) is opened again quietly; with a later last date it alerts", [
            {"fetched": [j(1, "2026-12-20"), j(2), j(3)], "reads": [["Diploma", None, False]] * 3},
            {"fetched": [j(3)]},
            {"fetched": [j(1, "2026-12-20"), j(2, "2026-12-20"), j(3)], "reads": []},
            {"fetched": [j(3)]},
            {"fetched": [j(1, "2026-12-30"), j(2), j(3)], "reads": []},
        ]),
        scenario("POWERGRID, 28 Dec 2026: broken links took the place of the .pdf ones; these come back quietly", [
            {"fetched": [j("Advt 02.pdf"), j("Posts 2026.pdf"), j(3)], "reads": [["Diploma", None, False]] * 3},
            {"fetched": [j("Advt 02."), j("Posts 2026."), j(3)], "reads": [["Diploma", None, False]] * 2},
            {"fetched": [j("Advt 02.pdf"), j("Posts 2026.pdf"), j(3)], "reads": [["Diploma", None, False]] * 2},
        ]),
        scenario("SSC, 29 Dec 2026: a list without openings suddenly has adverts of September: stored, not announced", [
            {"fetched": [j(psu.NO_NOTICES)]},
            {"fetched": [j("je", dated="2026-09-02"), j("chsl", dated="2026-09-07"), j("cgept", dated="2026-10-06"), j("new", dated="2026-12-01")],
             "reads": [["Diploma", None, False], ["Diploma", "2026-10-07", False], ["Diploma", "2027-12-31", False], ["Diploma", None, False]]},
            {"fetched": [j("steno", dated="2026-11-03"), j("capf", dated="2026-08-02"), j("next", dated="2026-12-04")],
             "reads": [["Diploma", None, False], ["Diploma", "2026-12-30", False], ["Diploma", None, False]]},
        ], "json:title=t, date=d ;; keep:yes"),
        scenario("the first notice of a site that had none is announced: undated, dated lately, or still open", [
            {"fetched": [j(psu.NO_NOTICES)]},
            {"fetched": [j(1), j(2)], "reads": [["Diploma", None, False]] * 2},
            {"fetched": [j(psu.NO_NOTICES)]},
            {"fetched": [j(3, dated="2026-11-20"), j(4, "2026-12-20", dated="2026-09-01"), j(5, dated="2026-09-01")],
             "reads": [["Diploma", None, False]] * 3},
        ]),
        scenario("a page nothing was recognised on, then a whole old list: quiet, except what is open for sure", [
            {"fetched": []},
            {"fetched": [j(1), j(2), j(3), j(4)],
             "reads": [["Diploma", None, False], ["Diploma", "", False], ["Diploma", "2026-12-24", False], ["Diploma", None, False]]},
            {"fetched": [j(1), j(2), j(3), j(4), j(5), j(6), j(7)], "reads": [["Diploma", None, False]] * 3},
        ]),
        scenario("a list that was empty for some time: known notices come back quietly, three unknown undated ones too", [
            {"fetched": [j(1), j(2)], "reads": [["Diploma", None, False]] * 2},
            {"fetched": [j(psu.NO_NOTICES)]},
            {"fetched": [j(1), j(2), j(3), j(4), j(5)], "reads": [["Diploma", None, False]] * 5},
        ]),
        scenario("a readable list without openings closes what we had; it is no first notice and no alert", [
            {"fetched": [j(psu.NO_NOTICES)]},
            {"fetched": [j(1)], "reads": [["Diploma", None, False]]},
            {"fetched": [j(psu.NO_NOTICES)]},
        ]),
        scenario("a notice without its own link is not opened and shows the page", [
            {"fetched": [j(PAGE + "#clerk", None, PAGE + "?x=1", psu.NOTHING_FOUND)]},
            {"fetched": [j(PAGE + "#clerk", None, PAGE, psu.NOTHING_FOUND), j(PAGE + "#driver", "2026-12-20", PAGE, psu.NOTHING_FOUND)]},
        ]),
        scenario("keep: a notice that left a list of newest entries stays open until its last date", [
            {"fetched": [j(1, "2026-12-20"), j(2), j(3, "2026-12-10")], "reads": [["Diploma", None, False]] * 3},
            {"fetched": [j(4)], "reads": [["Diploma", None, False]]},
            {"fetched": [j(4)], "now": "2026-12-12T06:00:00+00:00"},
        ], "first:5 ;; keep:yes"),
        scenario("first: an old notice that moves up is stored without an alert, a new one on top alerts", [
            {"fetched": [j(1), j(2)], "reads": [["Diploma", None, False]] * 2},
            {"fetched": [j(2), j(3)], "reads": [["Diploma", None, False]]},
            {"fetched": [j(4), j(2)], "reads": [["Diploma", None, False]]},
            {"fetched": [j(5), j(6)], "reads": [["Diploma", None, False]] * 2},
        ], "first:2"),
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
        "old": old_cases(),
        "pages": page_cases(),
        "hint_pages": hint_page_cases(),
        "notice_pages": notice_page_cases(),
        "pdfs": pdf_cases(texts),
        "scenarios": scenario_cases(),
    }
    OUT.write_text(json.dumps(cases, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"Wrote {OUT} ({OUT.stat().st_size // 1024} KB): {len(cases['parser'])} parser, {len(urls)} url, "
          f"{len(cases['rules'])} rule, {len(cases['pages'])} + {len(cases['hint_pages'])} page, {len(cases['pdfs'])} PDF, "
          f"{len(cases['notice_pages'])} notice page, {len(cases['scenarios'])} scenario cases")


if __name__ == "__main__":
    main()

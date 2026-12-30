# Tests for the government company (PSU) reader. All offline: pages, downloads and PDFs are faked.
import socket
import threading
import time
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from tests.test_checker import FakeRepository
from watcher import psu, psu_download, psu_rules
from watcher.checker import check_company, run_all
from watcher.detector import CheckResult
from watcher.models import Job
from watcher.psu_page import find_advert_pdf, find_notices
from watcher.repository import SupabaseRepository

NOW = datetime(2026, 12, 4, 6, 0, tzinfo=timezone.utc)
PAGE = "https://psu.test/careers/"


def notices(html, fetch_filter=None):
    return find_notices(html, PAGE, fetch_filter, NOW)


def titles(html):
    return [notice.title for notice in notices(html)]


class TitleTests(unittest.TestCase):
    def test_title_comes_from_the_table_row_and_the_date_from_the_column_name(self):
        found = notices("""<table><tr><th>No</th><th>Post</th><th>Last Date</th><th>Details</th></tr>
            <tr><td>12/2026</td><td>Graduate Engineer Apprentices (ECE)</td><td>13-Dec-2026</td>
            <td><ul><li><a href="Advt_12.pdf">Advertisement</a> (pdf / 586 KiB)<li><a href="Advt_12_Hindi.pdf">Hindi</a>
            <li><a href="annexure.pdf">Annexure</a><li><a href="corr.pdf">Corrigendum</a></ul></td></tr></table>""")
        self.assertEqual([(n.title, n.url, n.last_date) for n in found],
                         [("Graduate Engineer Apprentices (ECE)", PAGE + "Advt_12.pdf", "2026-12-13")])

    def test_title_comes_from_the_heading_above_the_link(self):
        found = notices("""<div><h2>Selection of Trainee Engineers for Panchkula Unit</h2><div><h3>Advertisements</h3>
            <div><a href="te.pdf">Detailed Advertisement - Click Here - [pdf, 1.53 MB]</a></div>
            <div><a href="https://apply.test/te">Click here to Apply</a></div></div><p>Last Date to Apply: 10-12-2026</p></div>
            <div><h2>Recruitment of Teachers</h2><div><a href="t.pdf">Detailed Advertisement - Click Here</a></div></div>""")
        self.assertEqual([(n.title, n.last_date) for n in found],
                         [("Selection of Trainee Engineers for Panchkula Unit", "2026-12-10"), ("Recruitment of Teachers", None)])

    def test_link_text_that_names_the_job_is_the_title(self):
        self.assertEqual(titles('<p><a href="a.pdf">Walk-in interview for Project Engineers (2 MB, PDF) Read More</a></p>'),
                         ["Walk-in interview for Project Engineers"])

    def test_two_rows_with_the_same_title_are_two_notices(self):
        row = "<tr><td>Walk-in-interview for Scientific Assistant</td><td><a href='v{}.pdf'></a></td></tr>"
        self.assertEqual(len(notices("<table>" + row.format(1) + row.format(2) + "</table>")), 2)

    def test_changing_links_do_not_change_the_id(self):
        page = '<li><h5>Recruitment of Executive Trainees, Advt.18/26.</h5><a href="view.php?token={}">Adv English</a></li>'
        first, second = notices(page.format("abc")), notices(page.format("xyz"))
        self.assertEqual(first[0].external_id, PAGE + "#18-26")
        self.assertEqual(first[0].external_id, second[0].external_id)


class FilterTests(unittest.TestCase):
    def test_other_links_are_dropped(self):
        for text in ("Home", "Recruitment", "Central Recruitment", "Result of recruitment of Trainees", "Admit card for Trainee exam",
                     "Answer key - Trainee recruitment", "List of shortlisted candidates for Apprentice posts",
                     "Corrigendum to recruitment of Engineers", "Tender notification for canteen",
                     "Empanelment of retired officers, notification 2026", "Interview schedule for Trainee Engineer posts"):
            self.assertEqual(titles(f'<p><a href="x.pdf">{text}</a></p>'), [], text)

    def test_result_oriented_is_not_a_result(self):
        self.assertEqual(len(titles('<a href="x.pdf">Walk-in for result oriented engineers for various posts</a>')), 1)

    def test_menus_theme_buttons_and_paging_are_dropped(self):
        html = ('<nav><ul><li><a href="/app">Engagement of Apprentices</a></li></ul></nav>'
                '<a href="/switch?destination=/recruitments">Recruitment colour theme dark</a>'
                '<a href="/careers/?page=2">Recruitment notifications page two</a><a href="#top">Recruitment of Trainees</a>'
                '<a href="javascript:x()">Recruitment of Trainees</a><a href="mailto:a@b.c">Recruitment of Trainees</a>'
                '<a href="http://[bad">Recruitment of Trainees</a>')
        self.assertEqual(titles(html), [])

    def test_hindi_copy_is_skipped(self):
        html = ('<a href="e.pdf">Recruitment of ITI Fitter-English</a><a href="h.pdf">Recruitment of ITI Fitter-Hindi</a>'
                '<a href="h2.pdf">आईटीआई फिटर की भर्ती</a>')
        self.assertEqual([n.url for n in notices(html)], [PAGE + "e.pdf"])

    def test_old_notices_are_dropped_and_last_year_is_kept(self):
        html = "".join(f'<li><a href="{y}.pdf">Recruitment of Engineers Advt {y}</a></li>' for y in (2023, 2024, 2025, 2026))
        for month, kept in ((3, ["2025.pdf", "2026.pdf"]), (4, ["2026.pdf"])):  # last year's stay until March
            now = datetime(2026, month, 15, tzinfo=timezone.utc)
            self.assertEqual([n.url[-8:] for n in find_notices(html, PAGE, None, now)], kept)

    def test_a_list_that_is_not_json_is_an_error_and_a_hint_without_openings_is_no_doubt(self):
        with patch.object(psu, "download", return_value=(PAGE, b"<html>Request Rejected</html>")), \
                self.assertRaisesRegex(ValueError, "not JSON"):
            psu.fetch_psu(PAGE, "json:title=headline")
        for page, marked in ((b"<p>No current vacancies</p>", True), (b"<p>Please wait</p>", False)):
            with patch.object(psu, "download", return_value=(PAGE, page)):
                jobs = psu.fetch_psu(PAGE, "box:tr ;; title:2")
            self.assertEqual([(job.external_id, job.unverified) for job in jobs], [(psu.NO_NOTICES, True)] if marked else [])

    def test_real_openings_come_through_and_other_titles_do_not(self):
        from tests.test_psu_port import make
        found = {n.title for n in notices(make.links(make.OPENING_TITLES))}
        self.assertEqual([title for title in make.OPENING_TITLES if title not in found], [])
        self.assertEqual([n.title for n in notices(make.links(make.OTHER_TITLES))], [])

    def test_a_link_beside_the_list_does_not_prove_that_the_list_is_empty(self):
        page = b'<p>Database error</p><footer><a href="/r.pdf">Recruitment results 2023</a></footer>'
        with patch.object(psu, "download", return_value=(PAGE, page)):
            self.assertEqual(psu.fetch_psu(PAGE), [])

    def test_extra_filter_and_empty_page(self):
        html = '<a href="1.pdf">Recruitment of Doctors</a><a href="2.pdf">Recruitment of Engineer Trainees</a>'
        self.assertEqual([n.url for n in notices(html, "engineer")], [PAGE + "2.pdf"])
        self.assertEqual(notices(""), [])

    def test_huge_page_is_read_quickly(self):
        row = "<li><div><span>Post {0}</span><a href='{0}.pdf'>Advertisement</a></div></li>"
        began = time.monotonic()
        notices("<div><ul>" + "".join(row.format(i) for i in range(2000)) + "</ul></div>")
        notices("<div>" + "".join(f"<a href='{i}.pdf'>Advertisement</a>" for i in range(2000)) + "</div>")
        self.assertLess(time.monotonic() - began, 15)

    def test_advert_pdf_on_a_notice_page(self):
        html = ('<a href="form.pdf">Application Form</a><a href="adv_hindi.pdf">Advertisement (Hindi)</a>'
                '<a href="adv.pdf">Advertisement</a><a href="result.pdf">Result</a>')
        self.assertEqual(find_advert_pdf(html, PAGE), PAGE + "adv.pdf")
        self.assertIsNone(find_advert_pdf("<p>No links</p>", PAGE))


class RulesTests(unittest.TestCase):
    def test_last_date_formats(self):
        for text in ("Last date to apply: 10.12.2026", "Closing Date 10/12/2026 (till 6 PM)", "Last Date for online application December 10, 2026",
                     "End dt: 2026-12-10", "Applications should reach us on or before 10th December, 2026",
                     "Start date 01-12-2026. Last date of receipt of online application and payment of fee 10-12-2026"):
            self.assertEqual(psu_rules.find_last_date(text), "2026-12-10", text)

    def test_extension_wins(self):
        self.assertEqual(psu_rules.find_last_date("Last date 01.12.2026. Last date is extended till 15.12.2026"), "2026-12-15")

    def test_unclear_last_dates_are_left_out(self):
        for text in ("", "Last date: to be announced", "Last date for payment of fee: 10.12.2026", "Last date 31.02.2026",
                     "Certificate issued on or before 10.12.2026", "Candidates born on or before 10.12.2000",
                     "Last date 10.12.2026 for post A. Last date 12.12.2026 for post B",
                     "Closing date of registration in GOAPS (without late fee) 27th September 2026"):
            self.assertIsNone(psu_rules.find_last_date(text), text)

    def test_moved_and_unclear_last_dates_never_give_a_date_that_has_passed(self):
        for text, expected in (
            ("Last date to apply has been extended from 01.12.2026 to 15.12.2026", "2026-12-15"),
            ("Last date (earlier 01.12.2026) now 15.12.2026", None),
            ("Last Date : 25-Nov-2026 Date Extended : 15-Dec-2026", "2026-12-15"),
            ("Last date 25.11.2026 extended by two weeks", None),
            ("Last date 25.11.2026. Extended by two weeks", None),
            ("Last date to apply is 21 days from the date of publication in Employment News dated 01.11.2026", None),
            ("Last Date:  | Published on: 01.11.2026", None),
            ("Last date: 10.12.26 | Date of upload: 01.11.2026", "2026-12-10"),
            ("Apprenticeship training may be extended up to 31.03.2026. Last date to apply 20.12.2026", "2026-12-20"),
            ("Candidates who apply must have completed the degree on or before 31.07.2026", None),
            ("Opening Date Closing Date 01.12.2026 15.12.2026", None),
            ("final marks are declared on or before 30.06.2026", None),
            ("Candidates may apply if their final marks are declared on or before 30.06.2026", None),
            ("Cut off date for age/qualification will be last date i.e. 01.11.2026", None),
            ("Application fee must be submitted on or before 25.11.2026", None),
            ("Candidates fulfilling the eligibility criteria may apply on or before 20.12.2026. "
             "Hard copies submitted by post must be received on or before 25.11.2026.", None),
            ("Last date for submission of application and fee: 15.12.2026", "2026-12-15"),
            ("Application fee: Rs 500. Last date to apply: 15.12.2026", "2026-12-15"),
            ("Applications along with fee must reach on or before 15.12.2026", "2026-12-15"),
            ("Last date extended to 01.12.2026, further extended by a week", None),
            ("Last date: 10 Dec, 24:00 hrs", None),
            ("Last date 08.12.2026. Any corrigendum, time extension etc. will be on our site", "2026-12-08"),
            ("Last date: 10-Dec-26", "2026-12-10"),
        ):
            self.assertEqual(psu_rules.find_last_date(text), expected, text)

    def test_unclear_is_not_the_same_as_missing(self):
        self.assertEqual(psu_rules.read_last_date("Last date 25.11.2026 extended by two weeks"), "")
        self.assertEqual(psu_rules.read_last_date("Candidates fulfilling the eligibility criteria may apply on or before "
                                                  "20.12.2026. Hard copies must be received on or before 25.11.2026."), "")
        self.assertIsNone(psu_rules.read_last_date("Recruitment of engineers"))

    def test_posts(self):
        self.assertEqual(psu_rules.find_posts("Total No. of Posts: 45"), 45)
        self.assertEqual(psu_rules.find_posts("Medical Officer - 02 Posts on fixed term"), 2)
        self.assertIsNone(psu_rules.find_posts("5 posts in Pune and 7 posts in Delhi"))
        self.assertIsNone(psu_rules.find_posts("RPwD Act 2016 posts"))

    def test_qualifications_ignore_company_names(self):
        self.assertEqual(psu_rules.find_qualifications("Bharat Electronics Limited needs doctors. Main gate, TO BE filled"), [])
        self.assertEqual(psu_rules.find_qualifications("B.E/B.Tech in Electronics & Communication with valid GATE score, or Diploma"),
                         ["B.E/B.Tech", "Electronics/ECE", "GATE score", "Diploma"])

    def test_age_limits_ignore_relaxation(self):
        text = "Upper age limit: 28 years as on 01.11.2026. Upper age limit is relaxable by 10 years for PwBD"
        self.assertEqual(psu_rules.find_age_limits(text), [28])

    def test_last_date_is_still_open_on_the_day_itself_in_india(self):
        late_evening = datetime(2026, 12, 4, 19, 0, tzinfo=timezone.utc)  # already 5 December in India
        self.assertFalse(psu_rules.has_passed("2026-12-04", NOW))
        self.assertTrue(psu_rules.has_passed("2026-12-04", late_evening))
        self.assertFalse(psu_rules.has_passed(None, NOW))


class DownloadTests(unittest.TestCase):
    def test_file_names_cannot_leave_the_folder(self):
        folder = psu_download.PSU_FOLDER
        for url in ("https://a.test/..%2F..%2F..%2Fevil.pdf", "https://a.test/..%5C..%5Cevil.pdf", "https://../x.pdf",
                    "https://a.test/C:%5Cwindows%5Cevil.pdf", "https://a.test/%00.pdf", "https://a.test/" + "x" * 500 + ".pdf",
                    "https://a.test/"):
            path = psu_download.safe_path(url, folder)
            self.assertEqual(path.resolve().parent.parent, folder.resolve(), url)
            self.assertRegex(path.name, r"^[A-Za-z0-9_-]+\.pdf$")
            self.assertLess(len(path.name), 100)

    def _session(self, *responses):
        session = MagicMock()
        session.get.return_value.__enter__.side_effect = list(responses)
        return session

    def _address(self, ip):
        return patch.object(psu_download.socket, "getaddrinfo", return_value=[(2, 1, 6, "", (ip, 443))])

    def test_only_public_web_addresses_are_opened(self):
        session = MagicMock()
        for url in ("file:///C:/secret.txt", "ftp://a.test/x", "javascript:alert(1)"):
            with self.assertRaises(ValueError):
                psu_download.download(url, session)
        for ip in ("127.0.0.1", "192.168.1.1", "169.254.169.254", "::1"):
            with self._address(ip), self.assertRaises(ValueError):
                psu_download.download("https://a.test/x.pdf", session)
        session.get.assert_not_called()

    def test_redirect_to_an_unsafe_address_is_refused(self):
        redirect = SimpleNamespace(is_redirect=True, headers={"Location": "file:///C:/secret.txt"})
        with self._address("8.8.8.8"), self.assertRaises(ValueError):
            psu_download.download("https://a.test/x.pdf", self._session(redirect))

    def test_too_big_file_is_refused_and_a_normal_one_is_returned(self):
        def response():
            return MagicMock(is_redirect=False, iter_content=lambda size: [b"12345", b"67890"])
        with self._address("8.8.8.8"):
            self.assertEqual(psu_download.download("https://a.test/x", self._session(response())), ("https://a.test/x", b"1234567890"))
            with patch.object(psu_download, "MAX_BYTES", 8), self.assertRaises(ValueError):
                psu_download.download("https://a.test/x", self._session(response()))

    def test_a_site_that_sends_one_letter_at_a_time_is_given_up(self):
        for start in (b"", b"HTTP/1.1 200 OK\r\nContent-Length: 9999\r\n\r\n"):  # slow headers, slow content
            server = socket.create_server(("127.0.0.1", 0))
            self.addCleanup(server.close)
            stop = threading.Event()
            self.addCleanup(stop.set)

            def drip():
                connection, _ = server.accept()
                with connection:
                    try:
                        connection.sendall(start)
                        while not stop.wait(0.05):
                            connection.sendall(b"x")
                    except OSError:
                        pass

            threading.Thread(target=drip, daemon=True).start()
            began = time.monotonic()
            with patch.object(psu_download, "check_address"), patch.object(psu_download, "MAX_SECONDS", 0.5), \
                    self.assertRaises(TimeoutError):
                psu_download.download(f"http://127.0.0.1:{server.getsockname()[1]}/x.pdf")
            self.assertLess(time.monotonic() - began, 2)

    def test_missing_pdf_library_gives_no_text_and_a_broken_pdf_an_error(self):
        with patch.object(psu_download.subprocess, "run", return_value=SimpleNamespace(returncode=3)):
            self.assertIsNone(psu_download.read_pdf("x.pdf"))
        with patch.object(psu_download.subprocess, "run", return_value=SimpleNamespace(returncode=1)), self.assertRaises(ValueError):
            psu_download.read_pdf("x.pdf")

    def test_works_without_truststore(self):
        with patch.dict("sys.modules", {"truststore": None}):
            self.assertTrue(psu_download.new_session().verify)


def job(number, last_date=None):
    return Job(external_id=str(number), title=f"Notice {number}", location="", url=f"https://psu.test/{number}.pdf", last_date=last_date)


class DetailsTests(unittest.TestCase):
    def setUp(self):
        for name, value in (("DELAY_SECONDS", 0), ("new_session", MagicMock())):
            patcher = patch.object(psu, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_pdf_is_read_into_details(self):
        text = "Last date to apply: 10.12.2026. Total posts: 45. B.E/B.Tech in ECE. Upper age limit 28 years"
        with patch.object(psu, "download", return_value=("https://psu.test/1.pdf", b"%PDF-1.7")), \
                patch.object(psu, "save_pdf"), patch.object(psu, "read_pdf", return_value=text):
            result = psu.add_details([job(1)], PAGE, NOW)[0]
        self.assertEqual(result.last_date, "2026-12-10")
        self.assertEqual(result.details, "Last date to apply: 10 Dec 2026 | Posts: 45 | "
                                         "Qualification mentioned: B.E/B.Tech, Electronics/ECE | Age limit: 28 years")

    def test_scanned_pdf_says_so(self):
        with patch.object(psu, "download", return_value=("u", b"%PDF-1.7")), \
                patch.object(psu, "save_pdf"), patch.object(psu, "read_pdf", return_value=""):
            self.assertEqual(psu.add_details([job(1)], PAGE, NOW)[0].details, psu.SCANNED)

    def test_page_text_is_kept_when_its_pdf_fails(self):
        html = b'<p>Last date to apply 10.12.2026. Diploma holders.</p><a href="adv.pdf">Advertisement</a>'
        with patch.object(psu, "download", side_effect=[("https://psu.test/n", html), OSError("down")]), \
                self.assertLogs("watcher", "WARNING"):
            result = psu.add_details([job(1)], PAGE, NOW)[0]
        self.assertEqual(result.details, "Last date to apply: 10 Dec 2026 | Qualification mentioned: Diploma")

    def test_failed_document_never_loses_the_notice(self):
        with patch.object(psu, "read_notice", side_effect=[OSError("down"), ("Diploma", None, False)]), \
                self.assertLogs("watcher", "WARNING"):
            result = psu.add_details([job(1, "2026-12-10"), job(2)], PAGE, NOW)
        self.assertEqual([(j.external_id, j.details) for j in result],
                         [("1", "Last date to apply: 10 Dec 2026"), ("2", "Qualification mentioned: Diploma")])

    def test_only_some_documents_are_opened(self):
        with patch.object(psu, "read_notice", return_value=(None, None, False)) as read:
            result = psu.add_details([job(0, "2026-01-01")] + [job(i) for i in range(1, 30)], PAGE, NOW)
        self.assertEqual(read.call_count, psu.MAX_DOCUMENTS)
        self.assertNotIn("https://psu.test/0.pdf", [call.args[0] for call in read.call_args_list])  # already closed
        self.assertEqual(len(result), 30)

    def test_old_date_in_the_pdf_is_not_used_when_the_page_says_extended(self):
        with patch.object(psu, "read_notice", return_value=("Diploma", "2026-11-25", False)):
            self.assertIsNone(psu.add_details([job(1, "")], PAGE, NOW)[0].last_date)
            self.assertEqual(psu.add_details([job(1)], PAGE, NOW)[0].last_date, "2026-11-25")

    def test_error_while_summarising_never_loses_the_notice(self):
        with patch.object(psu, "read_notice", return_value=("x", None, False)), \
                patch.object(psu, "summarise", side_effect=RuntimeError), self.assertLogs("watcher", "WARNING"):
            self.assertEqual(len(psu.add_details([job(1), job(2)], PAGE, NOW)), 2)

    def test_link_that_stops_working_is_replaced_by_the_notice_page(self):
        notice = Job("1", "Notice", "", "https://psu.test/view.php?token=abc")
        with patch.object(psu, "read_notice", return_value=(None, None, False)):
            self.assertEqual(psu.add_details([notice], PAGE, NOW)[0].url, PAGE)

    def test_fetch_psu(self):
        page = '<a href="t.pdf">Recruitment of Trainee Engineers</a>'.encode()
        with patch.object(psu, "download", return_value=(PAGE, page)):
            self.assertEqual([(j.title, j.url) for j in psu.fetch_psu(PAGE)], [("Recruitment of Trainee Engineers", PAGE + "t.pdf")])


def psu_company(name="c", last_checked_at=None):
    return {"id": name, "name": name, "ats_type": "psu", "ats_slug": PAGE, "last_checked_at": last_checked_at}


class CheckTests(unittest.TestCase):
    def setUp(self):
        self.company = psu_company()
        self.repo = FakeRepository([self.company])
        patcher = patch.object(psu, "DELAY_SECONDS", 0)
        patcher.start()
        self.addCleanup(patcher.stop)

    def check(self, jobs, read=(), now=NOW):
        """Returns (ids notified, number of notices opened). read = what each opened notice contains."""
        with patch.object(psu, "read_notice", side_effect=list(read)) as opened:
            result = check_company(self.company, self.repo, fetch=lambda *a: jobs, now=now)
        return [j.external_id for j in result.to_notify], opened.call_count

    def test_new_notices_are_opened_and_closed_ones_are_stored_but_not_notified(self):
        self.assertEqual(self.check([job(1)], [(None, None, False)]), ([], 1))
        self.assertEqual(self.check([job(1), job(2), job(3)], [(None, "2026-12-01", False), ("Diploma", "2026-12-20", False)]),
                         (["3"], 2))  # notice 1 is not opened again
        self.assertEqual(self.repo.notices["c", "2"], (psu.with_last_date(psu.NOTHING_FOUND, "2026-12-01"), "2026-12-01"))
        self.assertEqual(self.repo.notices["c", "3"],
                         ("Last date to apply: 20 Dec 2026 | Qualification mentioned: Diploma", "2026-12-20"))

    def test_closed_notice_that_is_extended_alerts_once(self):
        self.check([job(1, "2026-12-01")])
        self.assertEqual(self.check([job(1, "2026-12-15")], [("Diploma", None, False)]), (["1"], 1))
        self.assertEqual(self.repo.notices["c", "1"],
                         ("Last date to apply: 15 Dec 2026 | Qualification mentioned: Diploma", "2026-12-15"))
        self.assertEqual(self.check([job(1, "2026-12-15")]), ([], 0))
        self.assertEqual(self.check([job(1, "2026-12-20")]), ([], 0))  # still open: new date saved, no second alert
        self.assertEqual(self.repo.notices["c", "1"][1], "2026-12-20")

    def test_closed_notice_that_is_extended_without_a_date_alerts_once(self):
        self.check([job(1, "2026-12-01")])
        old_pdf = ("Diploma", "2026-12-01", False)
        self.assertEqual(self.check([job(1, "")], [old_pdf]), (["1"], 1))
        self.assertEqual(self.check([job(1, "")]), ([], 0))

    def test_notices_without_details_are_tried_again_later_but_not_forever(self):
        jobs = [job(i) for i in range(psu.MAX_DOCUMENTS + 4)]
        scanned = (None, None, True)
        self.check(jobs, [OSError("down")] + [scanned] * (psu.MAX_DOCUMENTS - 1))
        self.assertEqual(self.check(jobs, [OSError("down"), scanned, scanned]), ([], psu.MAX_RETRIES))
        self.assertEqual(self.check(jobs, [scanned] * 3), ([], 2))
        self.assertEqual(self.check(jobs), ([], 0))

    def test_notice_that_comes_back_keeps_its_details(self):
        self.check([job(1), job(2)], [("Diploma", None, False)] * 2)
        self.check([job(2)])
        self.assertEqual(self.check([job(1), job(2)], [OSError("down")]), ([], 1))  # opened again, not announced again
        self.assertEqual(self.repo.notices["c", "1"], ("Qualification mentioned: Diploma", None))


class OldNewsTests(unittest.TestCase):
    """Which new notices of a company checked before are announced (psu._old_finds in psu.complete). NOW = 4 Dec 2026."""

    def complete(self, new, stored=None, hint=None):
        """Returns (ids announced, number stored quietly as old news). The notices have details, so nothing is opened."""
        new = [Job(external_id=str(i), title="Recruitment", location="", url=f"https://psu.test/{i}", details=psu.NOTHING_FOUND,
                   last_date=last_date, dated=dated) for i, (last_date, dated) in enumerate(new)]
        result = CheckResult(to_store=new, to_notify=new)
        with patch.object(psu, "read_notice", side_effect=AssertionError("nothing to open")):
            psu.complete(result, new, stored or {}, "https://psu.test/", NOW, fetch_filter=hint)
        self.assertEqual(len(result.to_store), len(new))  # quiet or not: every notice is stored
        return [job.external_id for job in result.to_notify], result.old_news

    OPEN = {"known": {"is_open": True, "details": "x", "last_date": None}}
    CLOSED = {"known": {"is_open": False, "details": "x", "last_date": None}}
    LONG_AGO, LATELY = "2026-11-03", "2026-11-04"  # 31 and 30 days before NOW
    JSON = "json:title=t, date=d"

    def test_undated_notices_where_nothing_was_open(self):
        for stored in ({}, self.CLOSED):
            self.assertEqual(self.complete([(None, None)] * 3, stored), ([], 3))
            self.assertEqual(self.complete([(None, None)] * 2, stored), (["0", "1"], 0))
        self.assertEqual(self.complete([(None, None)] * 3, self.OPEN), (["0", "1", "2"], 0))

    def test_a_last_date_ahead_is_always_news(self):
        self.assertEqual(self.complete([("2026-12-04", self.LONG_AGO)] + [(None, None)] * 3), (["0"], 3))
        self.assertEqual(self.complete([("2026-12-20", self.LONG_AGO)], hint=self.JSON), (["0"], 0))
        self.assertEqual(self.complete([("2027-12-31", self.LONG_AGO)], hint=self.JSON), ([], 1))  # too far ahead to be true

    def test_dated_notices(self):
        old, lately = (None, self.LONG_AGO), (None, self.LATELY)
        self.assertEqual(self.complete([old, lately]), (["1"], 1))
        self.assertEqual(self.complete([old, lately], self.OPEN), (["0", "1"], 0))  # a page, with notices open: news
        self.assertEqual(self.complete([old, lately], self.OPEN, self.JSON), (["1"], 1))  # a JSON list: never news

    def test_the_check_logs_the_number_with_the_company(self):
        company = psu_company()
        repo = FakeRepository([company])
        jobs = [Job(external_id=str(i), title="t", location="", url="https://psu.test/", details="x") for i in range(3)]
        check_company(company, repo, fetch=lambda *a: [], now=NOW)  # nothing recognised: counts as the first check
        with self.assertLogs("watcher", "INFO") as logs:
            result = check_company(company, repo, fetch=lambda *a: jobs, now=NOW)
        self.assertEqual(result.to_notify, [])
        self.assertIn(f"3 notices stored quietly as old news ({company['name']})", "\n".join(logs.output))


class QueueTests(unittest.TestCase):
    def setUp(self):
        self.clock, self.tried, self.order = 0, {}, []
        for target, name, value in ((psu, "_last_tried", lambda: self.tried), (psu, "mark_tried", self.mark),
                                    (time, "monotonic", lambda: self.clock)):
            patcher = patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def mark(self, company):
        self.tried[company["id"]] = f"2026-12-04T{len(self.tried) + self.clock:09}"

    def run_once(self, companies):
        self.order.clear()

        def fetch(ats_type, slug, *rest):
            self.order.append(slug)
            self.clock += 200
            if slug == "broken":
                raise OSError("down")
            return []

        run_all(FakeRepository(companies), fetch=fetch)
        return list(self.order)

    def test_government_companies_are_last_oldest_first_and_within_the_time_budget(self):
        companies = [dict(psu_company(name, checked), ats_slug=name) for name, checked in
                     (("b", "2026-12-02"), ("c", "2026-12-03"), ("broken", None))]
        companies.append(dict(psu_company("workday"), ats_type="workday", ats_slug="workday"))
        with self.assertLogs("watcher", "INFO"):
            self.assertEqual(self.run_once(companies), ["workday", "broken", "b"])
            self.assertEqual(companies[1]["last_checked_at"], "2026-12-03")  # no time left: unchanged
            self.assertIsNone(companies[2]["last_checked_at"])
            self.assertEqual(self.run_once(companies)[:2], ["workday", "c"])  # the broken site is not first again


class TriedFileTests(unittest.TestCase):
    def test_missing_or_damaged_file_is_ignored(self):
        for answer in ({"side_effect": FileNotFoundError}, {"return_value": "{damaged"}, {"return_value": "[]"},
                       {"return_value": "null"}, {"return_value": '{"c": 5}'}):
            with patch.object(psu, "TRIED_FILE", MagicMock(read_text=MagicMock(**answer))):
                self.assertEqual(psu.in_turn([psu_company()]), [psu_company()])


class SaveTests(unittest.TestCase):
    def _saved(self, jobs, **options):
        client = MagicMock()
        SupabaseRepository(client).save_jobs("c", jobs, **options)
        client.table.return_value.upsert.assert_called_once()
        return client.table.return_value.upsert.call_args.args[0]

    def test_other_readers_save_the_same_columns_as_before(self):
        self.assertEqual(set(self._saved([job(1), job(2)])[0]),
                         {"company_id", "external_id", "title", "location", "apply_url", "posted_at", "is_open"})

    def test_government_notices_are_saved_in_one_request_with_the_same_columns(self):
        rows = self._saved([job(1), Job("2", "T", "", "u", details="Posts: 4", last_date="2026-12-10")], with_details=True)
        self.assertEqual([(row["details"], row["last_date"]) for row in rows], [(None, None), ("Posts: 4", "2026-12-10")])

    def test_all_pages_of_rows_are_read(self):
        query = MagicMock()
        for name in ("table", "select", "eq", "order", "range"):
            getattr(query, name).return_value = query
        pages = [[{"external_id": f"{page}-{i}"} for i in range(count)] for page, count in enumerate((1000, 5))]
        query.execute.side_effect = [SimpleNamespace(data=page) for page in pages] * 2
        self.assertEqual(len(SupabaseRepository(query).get_open_job_ids("c")), 1005)
        self.assertEqual(len(SupabaseRepository(query).get_notices("c")), 1005)
        self.assertEqual([call.args for call in query.range.call_args_list[:2]], [(0, 999), (1000, 1999)])


if __name__ == "__main__":
    unittest.main()

# Checks that the Python PSU reader still gives what tests/fixtures/psu_cases.json says. That file is what the Edge
# Function port (supabase/functions/psu-checker) is tested against, so a change to a PSU rule in Python makes this
# test fail until the file is made again (python tests/fixtures/make_psu_cases.py) and the change is ported to
# TypeScript (supabase/functions/tests/psu_checker_test.ts then shows what differs). All offline.
# The parts made from saved pages and PDFs (downloads/psu_fixtures, King's PC) are checked only when those exist;
# the notice-page cases (they run pypdf on every advertisement) are checked by the TypeScript test only.
import importlib.util
import json
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

FIXTURES = Path(__file__).resolve().parent / "fixtures"
CASES = json.loads((FIXTURES / "psu_cases.json").read_text(encoding="utf-8"))

_spec = importlib.util.spec_from_file_location("make_psu_cases", FIXTURES / "make_psu_cases.py")
make = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(make)


def as_json(value):
    """The same value after a trip through JSON (tuples become lists), as stored in the file."""
    return json.loads(json.dumps(value, ensure_ascii=False))


class PsuPortFixtureTests(unittest.TestCase):
    def assertSection(self, name, made):
        stored = CASES[name]
        made = as_json(made)
        self.assertEqual(len(made), len(stored), f"{name}: number of cases changed; run make_psu_cases.py")
        for i, (new, old) in enumerate(zip(made, stored)):
            with self.subTest(section=name, case=i):
                self.assertEqual(new, old)

    def test_html_parser_cases(self):
        self.assertSection("parser", make.parser_cases())

    def test_url_cases(self):
        urls, unquotes = make.url_cases()
        self.assertSection("urls", urls)
        self.assertSection("unquote", unquotes)

    def test_rule_cases(self):
        self.assertSection("rules", make.rule_cases())

    def test_snippet_cases(self):
        self.assertSection("snippets", make.snippet_cases())

    def test_old_notice_cases(self):
        self.assertSection("old", make.old_cases())

    def test_scenario_cases(self):
        self.assertSection("scenarios", make.scenario_cases())

    def test_saved_pages(self):
        if not (make.FIXTURES / "index.json").exists():
            self.skipTest("saved pages are only on King's PC (downloads/psu_fixtures)")
        self.assertSection("pages", make.page_cases())

    def test_saved_pages_give_no_id_the_old_reader_did_not_give(self):
        """Compared by id, on several days: which copy of a notice is old depends on the day (POWERGRID, 28 Dec 2026).
        Allowed: adverts of NTPC's second list that got their number as id (30 Dec 2026), only while their last date has
        passed, because those never alert."""
        if not (make.FIXTURES / "index.json").exists():
            self.skipTest("saved pages are only on King's PC (downloads/psu_fixtures)")
        pages = json.loads((FIXTURES / "psu_old_ids.json").read_text(encoding="utf-8"))["pages"]
        self.assertEqual(len(pages), 15)
        for name, page in pages.items():
            html = (make.FIXTURES / page["file"]).read_bytes().decode("utf-8", "replace")
            for day, old_ids in page["ids"].items():
                with self.subTest(page=name, day=day):
                    now = datetime.fromisoformat(day)
                    ids = {n.external_id for n in make.find_notices(html, page["url"], None, now)
                           if not (name == "NTPC" and make.psu_rules.has_passed(n.last_date, now))}
                    self.assertEqual(ids - set(old_ids), set())

    def test_powergrid_real_files_come_back_quietly_and_broken_links_close(self):
        """Rows as stored since the check of 28 Dec 2026, 12:35: 2 broken links open, their .pdf files closed."""
        if not (make.FIXTURES / "index.json").exists():
            self.skipTest("saved pages are only on King's PC (downloads/psu_fixtures)")
        page = json.loads((FIXTURES / "psu_old_ids.json").read_text(encoding="utf-8"))["pages"]["POWERGRID"]
        html = (make.FIXTURES / page["file"]).read_bytes().decode("utf-8", "replace")
        now = datetime.fromisoformat("2026-12-28T07:00:00+00:00")
        found = make.find_notices(html, page["url"], None, now)
        ids = {n.external_id for n in found}
        folder = "https://www.powergrid.in/sites/default/files/job_opportunities_document/"
        broken = {folder + "Advt%20No%2002_2026.", folder + "Detailed%20Advertisement%20-%20Non%20Executive%20Posts%202026."}
        real = {link + "pdf" for link in broken}
        self.assertLessEqual(real, ids)
        company = {"id": "c", "name": "POWERGRID", "ats_type": "psu", "ats_slug": page["url"], "last_checked_at": "before",
                   "fetch_filter": None}
        repo = make.Repo(company)
        for ext in set(page["ids"]["2026-12-28T07:00:00+00:00"]) | broken:
            repo.rows[ext] = {"title": "t", "url": ext, "details": "Diploma", "last_date": None,
                              "is_open": ext in broken or ext in ids - real}
        self.assertEqual(sum(row["is_open"] for row in repo.rows.values()), 8)
        jobs = [make.Job(external_id=n.external_id, title=n.title, location="", url=n.url, last_date=n.last_date) for n in found]
        with patch.object(make.psu, "read_notice", return_value=("Diploma", None, False)), \
                patch.object(make.psu, "DELAY_SECONDS", 0):
            result = make.check_company(company, repo, fetch=lambda *a: jobs, now=now)
        self.assertEqual((result.to_notify, repo.waiting), ([], set()))
        self.assertEqual(repo.get_open_job_ids("c"), ids)
        self.assertFalse(any(repo.rows[ext]["is_open"] for ext in broken))

    def test_saved_pages_with_hints(self):
        if not all((make.FIXTURES / folder / "index.json").exists() for folder in ("step25", "step27")):
            self.skipTest("saved pages are only on King's PC (downloads/psu_fixtures/step25 and step27)")
        self.assertSection("hint_pages", make.hint_page_cases())

    def test_saved_pdf_rules(self):
        cache = make.FIXTURES / "pypdf_texts.json"
        if not cache.exists():
            self.skipTest("saved PDF texts are only on King's PC (downloads/psu_fixtures/pypdf_texts.json)")
        texts = json.loads(cache.read_text(encoding="utf-8"))
        self.assertSection("pdfs", make.pdf_cases(texts))

    def test_known_pdfjs_differences_are_listed_in_the_file(self):
        listed = {case["file"]: case["pdfjs"] for case in CASES["pdfs"] if "pdfjs" in case}
        self.assertEqual(listed, make.PDFJS_DIFFERENCES)

    def test_generator_does_not_need_the_network(self):
        # The parts above never download: a download attempt would fail loudly here.
        with patch("watcher.psu.download", side_effect=AssertionError("network used")):
            make.scenario_cases()
            make.snippet_cases()


if __name__ == "__main__":
    unittest.main()

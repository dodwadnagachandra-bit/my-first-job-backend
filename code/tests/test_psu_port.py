# Checks that the Python PSU reader still gives what tests/fixtures/psu_cases.json says. That file is what the Edge
# Function port (supabase/functions/psu-checker) is tested against, so a change to a PSU rule in Python makes this
# test fail until the file is made again (python tests/fixtures/make_psu_cases.py) and the change is ported to
# TypeScript (supabase/functions/tests/psu_checker_test.ts then shows what differs). All offline.
# The parts made from saved pages and PDFs (downloads/psu_fixtures, King's PC) are checked only when those exist;
# the notice-page cases (they run pypdf on every advertisement) are checked by the TypeScript test only.
import importlib.util
import json
import unittest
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

    def test_saved_pages_with_hints(self):
        if not (make.FIXTURES / "step25" / "index.json").exists():
            self.skipTest("saved pages are only on King's PC (downloads/psu_fixtures/step25)")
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

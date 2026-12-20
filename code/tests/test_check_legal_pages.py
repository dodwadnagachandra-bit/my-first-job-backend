# Tests for check_legal_pages.py on small sample pages (not on the real docs folder, which may still have blanks).
import io
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

import check_legal_pages as checker


class BlankTests(unittest.TestCase):
    def test_finds_each_blank_once_also_over_two_lines_and_with_a_note(self):
        html = ("<p>From <mark>[DATE]</mark> to [DATE], kept for [PERIOD]</p>"
                "<b>[EMAIL SENDER\n IN USE: Resend and/or Google (Gmail)]</b>")
        self.assertEqual(checker.find_blanks(html),
                         ["[DATE]", "[PERIOD]", "[EMAIL SENDER IN USE: Resend and/or Google (Gmail)]"])

    def test_finds_blanks_in_attributes(self):
        self.assertEqual(checker.find_blanks('<a href="[PAGE LINK]">x</a><img alt="[LOGO TEXT]" src="a.png">'),
                         ["[LOGO TEXT]", "[PAGE LINK]"])

    def test_ordinary_text_is_fine(self):
        self.assertEqual(checker.find_blanks("<p>See [1], [a note] and DATE. India (IN).</p>"), [])
        self.assertEqual(checker.find_blanks(""), [])


class FolderTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        for name in checker.REQUIRED_PAGES:
            self.write(name, "<h1 id='top'>Page</h1>")

    def write(self, name, html):
        (self.folder / name).write_text(html, encoding="utf-8")

    def run_main(self):
        out = io.StringIO()
        with redirect_stdout(out):
            code = checker.main(self.folder)
        return code, out.getvalue()

    def test_good_pages_are_ready(self):
        self.write("index.html", '<a href="terms.html">T</a><a href="terms.html#top">T</a><a href="./privacy.html">P</a>'
                                 '<a href="mailto:a@x.test?subject=Hi">M</a><a href="https://x.test/no">X</a>')
        self.assertEqual(checker.check(self.folder), [])
        code, text = self.run_main()
        self.assertEqual(code, 0)
        self.assertIn("Ready to publish", text)

    def test_broken_links_are_listed(self):
        self.write("index.html", '<a href="gone.html">1</a><img src="Terms.html"><a href="/terms.html">3</a>'
                                 '<a href="terms.html#nothing">4</a><a href="#nothing">5</a><a href="">6</a>'
                                 '<a href="../secret.html">7</a>')
        self.assertEqual(checker.check(self.folder), [f"index.html: broken link: {link}" for link in (
            "gone.html", "Terms.html", "/terms.html", "terms.html#nothing", "#nothing", "(empty link)",
            "../secret.html")])

    def test_blank_or_missing_page_fails(self):
        self.write("terms.html", "<p>Effective date: [DATE]</p>")
        (self.folder / "privacy.html").unlink()
        code, text = self.run_main()
        self.assertEqual(code, 1)
        self.assertIn("privacy.html: page missing", text)
        self.assertIn("terms.html: blank to fill in: [DATE]", text)
        self.assertIn("NOT ready to publish: 2", text)


if __name__ == "__main__":
    unittest.main()

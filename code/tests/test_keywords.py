# Tests for the "My roles" keyword rule (watcher/keywords.py). MATCH_CASES is the same table as in
# App/src/lib/__tests__/keywords.test.ts, so the app and the backend are checked against the same examples.
import unittest

from watcher.keywords import normalize_keyword, title_matches, title_matches_any

# (title, keyword, matches)
MATCH_CASES = [
    ("Interns", "Intern", True),
    ("Internship - Embedded", "Intern", True),
    ("Summer Intern-2026", "Intern", True),
    ("International Sales", "Intern", False),
    ("Internal Audit", "Intern", False),
    ("SDE-1", "SDE", True),
    ("SDE II, Payments", "sde", True),
    ("SDE", "SDE", True),
    ("SDEs-lead", "SDE", True),  # plural "s" allowed
    ("SDET", "SDE", False),
    ("Software Development Engineer", "SDE", False),
    ("HR Executive", "HR", True),
    ("Senior HR-Generalist", "hr", True),
    ("Chrome Developer", "HR", False),
    ("RTL Design Engineer", "RTL design", True),
    ("Design Engineer RTL", "RTL design", True),
    ("RTL Verification Engineer", "RTL Design", False),
    ("Trainee - Graduate Engineer", "Graduate Trainee", True),
    ("Graduate Engineer", "Graduate Trainee", False),
    ("C++ Developer", "C++", True),
    ("C++s Developer", "C++", False),  # no ending after a non-letter
    (".NET Developer", ".NET", True),
    ("dotnet Developer", ".NET", False),
    ("Data Analysts", "Data Analyst", True),
    ("Analyst", "Data Analyst", False),
    ("Engineer", "x", False),  # too short: not a keyword
    ("Engineer", 'Eng"ineer', False),  # not allowed characters
]


class KeywordRuleTests(unittest.TestCase):
    def test_shared_cases(self):
        for title, keyword, expected in MATCH_CASES:
            with self.subTest(title=title, keyword=keyword):
                self.assertEqual(title_matches(title, keyword), expected)

    def test_normalize(self):
        self.assertEqual(normalize_keyword("  RTL    design "), "RTL design")
        self.assertIsNone(normalize_keyword("a"))
        self.assertIsNone(normalize_keyword("x" * 41))
        self.assertIsNone(normalize_keyword("HR, Admin"))
        self.assertIsNone(normalize_keyword(None))

    def test_junk_and_any(self):
        self.assertFalse(title_matches(None, "HR"))
        self.assertFalse(title_matches_any("HR Executive", []))
        self.assertTrue(title_matches_any("HR Executive", ["SDE", "HR"]))


if __name__ == "__main__":
    unittest.main()

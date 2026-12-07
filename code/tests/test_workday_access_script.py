# Tests for test_workday_access.py (the Workday 429 measurement), fully offline with fake requests.
# (Named *_script so it does not hide the module it tests: discover puts tests/ first on sys.path.)
import io
import re
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import requests

import test_workday_access as wa


def fake_response(status, body=None, headers=None):
    response = Mock()
    response.status_code = status
    response.headers = headers or {}
    if isinstance(body, Exception):
        response.json.side_effect = body
    else:
        response.json.return_value = body
    return response


def ticking_clock(step=0.5):
    """A clock that moves `step` seconds each call."""
    now = [0.0]

    def clock():
        now[0] += step
        return now[0]
    return clock


class ParseSlugsTests(unittest.TestCase):
    def test_comma_and_space_separated_slugs(self):
        self.assertEqual(wa.parse_slugs(" visa/wd5/Visa , intel/wd1/External,"),
                         ["visa/wd5/Visa", "intel/wd1/External"])

    def test_empty_text_gives_defaults(self):
        self.assertEqual(wa.parse_slugs(""), wa.DEFAULT_SLUGS)
        self.assertEqual(wa.parse_slugs(None), wa.DEFAULT_SLUGS)
        self.assertIsNot(wa.parse_slugs(""), wa.DEFAULT_SLUGS)  # a copy, so callers cannot change the default

    def test_bad_slug_is_rejected(self):
        bad_slugs = ("visa/Visa", "visa//Visa", "a/b/c/d", "evil.com?/wd1/x", "evil.com#/wd1/x", "a/notwd/x",
                     "a b/wd1/x", "a/wd1/x?y", "a/wd1/x/../y", "evil.com/wd1/x", "a/wd1234/x", "a/wd1/x#y")
        for bad in bad_slugs:
            with self.subTest(slug=bad), self.assertRaises(ValueError):
                wa.parse_slugs(bad)

    def test_every_workday_slug_in_the_database_files_is_accepted(self):
        sql_folder = Path(__file__).resolve().parents[2] / "database"
        slugs = []
        for sql_file in sql_folder.glob("*.sql"):
            slugs += re.findall(r"'workday',\s*'([^']+/[^']+)'", sql_file.read_text(encoding="utf-8"))
        self.assertGreaterEqual(len(slugs), 40)
        self.assertEqual(len(wa.parse_slugs(",".join(slugs[:20]))), 20)
        for slug in slugs:
            with self.subTest(slug=slug):
                self.assertEqual(wa.parse_slugs(slug), [slug])

    def test_at_most_20_slugs(self):
        self.assertEqual(len(wa.parse_slugs(",".join(["a/wd1/x"] * 20))), 20)
        with self.assertRaises(ValueError):
            wa.parse_slugs(",".join(["a/wd1/x"] * 21))


class RunLengthTests(unittest.TestCase):
    def test_fits(self):
        self.assertEqual(wa.check_run_length(4, 60), 180)
        self.assertEqual(wa.check_run_length(1, 900), 0)  # one company never waits
        self.assertEqual(wa.check_run_length(6, 300), 1500)  # exactly 25 minutes is allowed

    def test_too_long_is_refused(self):
        with self.assertRaises(ValueError):
            wa.check_run_length(7, 300)  # 30 minutes of waiting


class RequestTests(unittest.TestCase):
    def test_request_matches_the_watcher(self):
        url, payload, headers = wa.workday_request("novartis/wd3/Novartis_Careers", "India")
        self.assertEqual(url, "https://novartis.wd3.myworkdayjobs.com/wday/cxs/novartis/Novartis_Careers/jobs")
        self.assertEqual(payload, {"appliedFacets": {}, "limit": 20, "offset": 0, "searchText": "India"})
        self.assertEqual(headers["Origin"], "https://novartis.wd3.myworkdayjobs.com")
        self.assertEqual(headers["Referer"], "https://novartis.wd3.myworkdayjobs.com/Novartis_Careers")


class CheckOneTests(unittest.TestCase):
    def test_ok_counts_jobs_on_page_one(self):
        post = Mock(return_value=fake_response(200, {"total": 57, "jobPostings": [{}, {}, {}]}))
        result = wa.check_one("visa/wd5/Visa", "India", post=post, clock=ticking_clock())
        self.assertEqual((result["status"], result["jobs"], result["total"]), (200, 3, 57))
        self.assertAlmostEqual(result["seconds"], 0.5)
        self.assertEqual(post.call_count, 1)  # one request, no retries

    def test_429_keeps_retry_after_and_does_not_retry(self):
        post = Mock(return_value=fake_response(429, headers={"Retry-After": "120"}))
        result = wa.check_one("visa/wd5/Visa", "India", post=post, clock=ticking_clock())
        self.assertEqual((result["status"], result["retry_after"], result["jobs"]), (429, "120", None))
        self.assertEqual(post.call_count, 1)

    def test_network_error_is_reported_not_raised(self):
        post = Mock(side_effect=requests.Timeout("slow"))
        result = wa.check_one("visa/wd5/Visa", "India", post=post, clock=ticking_clock())
        self.assertIsNone(result["status"])
        self.assertIn("Timeout", result["error"])

    def test_200_with_html_body_is_an_error_not_ok(self):
        post = Mock(return_value=fake_response(200, ValueError("not json")))
        result = wa.check_one("visa/wd5/Visa", "India", post=post, clock=ticking_clock())
        self.assertEqual(result["error"], "answer was not Workday JSON")
        self.assertIn("other 1/1", wa.summarize([result]))


class SummaryTests(unittest.TestCase):
    def make(self, status, error=None):
        return {"slug": "a/wd1/b", "status": status, "jobs": None, "total": None, "seconds": 1.0,
                "retry_after": None, "error": error}

    def test_ok_and_429(self):
        results = [self.make(200), self.make(200), self.make(200), self.make(429)]
        self.assertEqual(wa.summarize(results), "Workday from this machine: OK 3/4, 429 1/4")

    def test_other_and_error_shown_only_when_present(self):
        results = [self.make(403), self.make(None, "ConnectionError: x")]
        self.assertEqual(wa.summarize(results), "Workday from this machine: OK 0/2, 429 0/2, other 1/2, error 1/2")

    def test_no_results(self):
        self.assertEqual(wa.summarize([]), "Workday from this machine: OK 0/0, 429 0/0")

    def test_format_result_line(self):
        result = self.make(429)
        result["retry_after"] = "30"
        self.assertEqual(wa.format_result(result), "a/wd1/b | status=429 | time=1.00s | retry_after=30")


class PublicIpTests(unittest.TestCase):
    def test_ip_text(self):
        response = Mock(text="1.2.3.4\n")
        self.assertEqual(wa.public_ip(get=Mock(return_value=response)), "1.2.3.4")

    def test_unknown_when_unreachable(self):
        self.assertEqual(wa.public_ip(get=Mock(side_effect=requests.ConnectionError("down"))), "unknown")


class MainTests(unittest.TestCase):
    def run_main(self, argv, results):
        out = io.StringIO()
        sleep = Mock()
        with patch.object(wa, "public_ip", return_value="9.9.9.9"), \
                patch.object(wa, "check_one", side_effect=results) as check, \
                patch("sys.stdout", out):
            code = wa.main(argv, sleep=sleep)
        return code, out.getvalue(), sleep, check

    def test_blocked_run_still_exits_zero_and_waits_between_companies(self):
        results = [{"slug": s, "status": 429, "jobs": None, "total": None, "seconds": 0.2,
                    "retry_after": None, "error": None} for s in ("a/wd1/x", "b/wd3/y", "c/wd5/z")]
        code, text, sleep, check = self.run_main(["--gap", "20", "--slugs", "a/wd1/x,b/wd3/y,c/wd5/z"], results)
        self.assertEqual(code, 0)
        self.assertEqual(sleep.call_count, 2)  # between companies only, not before the first
        sleep.assert_called_with(20.0)
        self.assertEqual(check.call_count, 3)
        self.assertIn("Public IP of this machine: 9.9.9.9", text)
        self.assertIn("Workday from this machine: OK 0/3, 429 3/3", text)

    def test_bad_slug_gives_message_and_exit_2(self):
        code, text, _, check = self.run_main(["--slugs", "nonsense"], [])
        self.assertEqual(code, 2)
        self.assertIn("Bad --slugs", text)
        check.assert_not_called()

    def test_bad_gap_is_rejected(self):
        for gap in ("-5", "901", "abc"):
            with self.subTest(gap=gap), patch("sys.stderr", io.StringIO()), \
                    self.assertRaises(SystemExit) as stop:
                wa.main(["--gap", gap], sleep=Mock())
            self.assertEqual(stop.exception.code, 2)

    def test_run_longer_than_25_minutes_is_refused(self):
        slugs = ",".join(["a/wd1/x"] * 7)
        code, text, sleep, check = self.run_main(["--gap", "300", "--slugs", slugs], [])
        self.assertEqual(code, 2)
        self.assertIn("Run too long", text)
        check.assert_not_called()
        sleep.assert_not_called()

    def test_expected_time_and_runner_name_are_printed(self):
        result = {"slug": "a/wd1/x", "status": 200, "jobs": 1, "total": 1, "seconds": 0.2,
                  "retry_after": None, "error": None}
        with patch.dict("os.environ", {"RUNNER_NAME": "GitHub Actions 7"}):
            _, text, _, _ = self.run_main(["--gap", "60", "--slugs", "a/wd1/x,b/wd1/y"], [result, result])
        self.assertIn("Runner: GitHub Actions 7", text)
        self.assertIn("Expected run time: about 1.0 min of waiting", text)


if __name__ == "__main__":
    unittest.main()

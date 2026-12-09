# Tests for the alert email (watcher/notifier.py) and its settings. Offline: the HTTP post and sleep are faked.
import logging
import os
import unittest
from unittest.mock import patch

import requests

from watcher import config, notifier
from watcher.models import Job

SETTINGS = {"api_key": "re_SECRET_KEY_123", "from": "My First Job <onboarding@resend.dev>", "cooldown_minutes": 60,
            "daily_limit": 90}


def job(number, title="Engineer", location="Pune", **extra):
    return Job(external_id=str(number), title=title, location=location, url=f"https://x.test/{number}", **extra)


class FakeResponse:
    def __init__(self, status_code, text="", headers=None):
        self.status_code = status_code
        self.text = text
        self.headers = headers or {}


class FakePost:
    """Answers each call with the next item: a FakeResponse or an exception to raise."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.calls = []

    def __call__(self, url, **kwargs):
        self.calls.append((url, kwargs))
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


class SubjectTests(unittest.TestCase):
    def test_counts_jobs_and_names_two_companies_plus_the_rest(self):
        new_jobs = [("Salesforce", job(1)), ("Salesforce", job(2)), ("Accenture", job(3)), ("Intel", job(4))]
        self.assertEqual(notifier.build_subject(new_jobs), "4 new jobs for you: Salesforce, Accenture +1")

    def test_one_job(self):
        self.assertEqual(notifier.build_subject([("Intel", job(1))]), "1 new job for you: Intel")

    def test_long_subject_is_shortened(self):
        new_jobs = [("C" * 300, job(1)), ("D", job(2))]
        subject = notifier.build_subject(new_jobs)
        self.assertLessEqual(len(subject), notifier.MAX_SUBJECT)
        self.assertTrue(subject.endswith("..."))


class DigestContentTests(unittest.TestCase):
    def test_jobs_are_grouped_by_company_with_details(self):
        psu_notice = job(3, title="Recruitment of Engineers", location="India", last_date="2026-12-20",
                         details="Last date to apply: 20 Dec 2026 | Posts: 4 | Age limit: 28 years")
        new_jobs = [("Acme", job(1, posted_at="2026-12-05T10:00:00Z")), ("BHEL", psu_notice), ("Acme", job(2))]
        text = notifier.build_text(new_jobs)
        html_body = notifier.build_html(new_jobs)

        self.assertIn("Acme (2)", text)
        self.assertIn("BHEL (1)", text)
        self.assertLess(text.index("x.test/2"), text.index("BHEL"))  # Acme's two jobs sit together
        self.assertIn("Posted: 2026-12-05", text)
        self.assertIn("Last date to apply: 20 Dec 2026", text)  # the friendly one from details is kept
        self.assertNotIn("2026-12-20", text)
        self.assertIn("Posts: 4", text)
        self.assertIn("Age limit: 28 years", text)
        self.assertEqual(text.count("Last date to apply"), 1)  # not shown twice
        self.assertIn('href="https://x.test/1"', html_body)
        self.assertIn("Posts: 4", html_body)

    def test_raw_last_date_is_shown_when_details_has_none(self):
        notice = job(1, last_date="2026-12-20", details="Posts: 4")
        text = notifier.build_text([("BHEL", notice)])
        self.assertIn("Last date to apply: 2026-12-20", text)
        self.assertIn("Posts: 4", text)

    def test_job_text_is_html_escaped(self):
        bad = Job(external_id="1", title="<script>alert(1)</script>", location="Pune & <b>Delhi</b>",
                  url='https://x.test/a"onmouseover="x', details="Qualification mentioned: <i>B.E.</i>")
        html_body = notifier.build_html([("A<b>C</b>", bad)])
        self.assertNotIn("<script>", html_body)
        self.assertNotIn("<b>Delhi", html_body)
        self.assertNotIn("<i>", html_body)
        self.assertNotIn('"onmouseover', html_body)
        self.assertIn("&lt;script&gt;", html_body)
        self.assertIn("A&lt;b&gt;C&lt;/b&gt;", html_body)

    def test_non_web_link_is_not_clickable(self):
        bad = Job(external_id="1", title="Engineer", location="", url="javascript:alert(1)")
        html_body = notifier.build_html([("A", bad)])
        self.assertNotIn("href", html_body)
        self.assertIn("javascript:alert(1)", html_body)  # shown as plain text only

    def test_long_list_is_capped(self):
        new_jobs = [("Acme", job(number)) for number in range(notifier.MAX_JOBS + 7)]
        text = notifier.build_text(new_jobs)
        html_body = notifier.build_html(new_jobs)
        self.assertIn("and 7 more new jobs", text)
        self.assertIn("and 7 more new jobs", html_body)
        self.assertIn(f"Acme ({notifier.MAX_JOBS})", text)
        self.assertNotIn(f"x.test/{notifier.MAX_JOBS}\n", text)
        self.assertIn(f"{notifier.MAX_JOBS + 7} new jobs for you", notifier.build_subject(new_jobs))

    def test_footer_says_how_to_stop_the_emails(self):
        new_jobs = [("Acme", job(1))]
        self.assertTrue(notifier.build_text(new_jobs).endswith(notifier.FOOTER))
        self.assertIn("Profile, Email alerts", notifier.build_html(new_jobs))


class SendTests(unittest.TestCase):
    def setUp(self):
        self.sleeps = []
        self.new_jobs = [("Acme", job(1)), ("Beta", job(2))]

    def send(self, post, settings=SETTINGS):
        return notifier.send_email("king@x.test", self.new_jobs, settings, post=post, sleep=self.sleeps.append)

    def test_sends_one_request_with_the_right_shape(self):
        post = FakePost(FakeResponse(200, '{"id": "abc"}'))
        with self.assertLogs("watcher", level="INFO") as logs:
            self.assertIs(self.send(post), True)
        self.assertEqual(len(post.calls), 1)
        url, kwargs = post.calls[0]
        self.assertEqual(url, "https://api.resend.com/emails")
        self.assertEqual(kwargs["headers"]["Authorization"], "Bearer re_SECRET_KEY_123")
        self.assertEqual(kwargs["timeout"], notifier.TIMEOUT_SECONDS)
        body = kwargs["json"]
        self.assertEqual(set(body), {"from", "to", "subject", "html", "text"})
        self.assertEqual(body["to"], ["king@x.test"])
        self.assertEqual(body["subject"], "2 new jobs for you: Acme, Beta")
        self.assertFalse(any("king@x.test" in line for line in logs.output))  # addresses are never logged

    def test_given_idempotency_key_is_used(self):
        post = FakePost(FakeResponse(200))
        with self.assertLogs("watcher", level="INFO"):
            notifier.send_email("a@x.test", self.new_jobs, SETTINGS, post=post, sleep=self.sleeps.append,
                                idempotency_key="alert-email-b1", label="user 1234abcd")
        self.assertEqual(post.calls[0][1]["headers"]["Idempotency-Key"], "alert-email-b1")

    def test_missing_address_is_a_failure_without_a_request(self):
        for to in (None, "", "  "):
            post = FakePost()
            with self.assertLogs("watcher", level="ERROR"):
                self.assertIs(notifier.send_email(to, self.new_jobs, SETTINGS, post=post), False)
            self.assertEqual(post.calls, [])

    def test_refused_address_is_logged_without_any_address_and_not_retried(self):
        # Resend's answer for the test sender names the account owner's address; GitHub logs are public.
        refusal = ("{\"statusCode\":403,\"message\":\"You can only send testing emails to your own email address "
                   "(king.owner@gmail.com). To send emails to other recipients, please verify a domain\"}")
        post = FakePost(FakeResponse(403, refusal))
        with self.assertLogs("watcher", level="ERROR") as logs:
            self.assertIs(notifier.send_email("friend@x.test", self.new_jobs, SETTINGS, post=post,
                                              sleep=self.sleeps.append, label="user 1234abcd"), False)
        self.assertEqual(len(post.calls), 1)
        self.assertEqual(self.sleeps, [])
        text = "\n".join(logs.output)
        self.assertIn("user 1234abcd", text)
        self.assertIn("HTTP 403", text)
        self.assertNotIn("gmail.com", text)
        self.assertNotIn("friend@x.test", text)

    def test_skipped_when_not_configured(self):
        post = FakePost()
        with self.assertLogs("watcher", level="INFO") as logs:
            self.assertIsNone(self.send(post, settings=None))
        self.assertEqual(post.calls, [])
        self.assertIn("Email alerts are off", logs.output[0])

    def test_nothing_sent_without_new_jobs(self):
        post = FakePost()
        self.assertIsNone(notifier.send_email("king@x.test", [], SETTINGS, post=post, sleep=self.sleeps.append))
        self.assertEqual(post.calls, [])

    def test_retries_after_429_and_server_error_then_succeeds(self):
        post = FakePost(FakeResponse(429, headers={"Retry-After": "3"}), FakeResponse(503), FakeResponse(200))
        with self.assertLogs("watcher", level="INFO"):
            self.assertIs(self.send(post), True)
        self.assertEqual(len(post.calls), 3)
        self.assertEqual(self.sleeps, [3.0, notifier.RETRY_WAITS[1]])
        keys = {kwargs["headers"]["Idempotency-Key"] for _, kwargs in post.calls}
        self.assertEqual(len(keys), 1)  # same key on every try, so no double email

    def test_huge_retry_after_is_capped(self):
        post = FakePost(FakeResponse(429, headers={"Retry-After": "9999"}), FakeResponse(200))
        with self.assertLogs("watcher", level="INFO"):
            self.assertIs(self.send(post), True)
        self.assertEqual(self.sleeps, [notifier.MAX_RETRY_AFTER])

    def test_nan_or_inf_retry_after_uses_the_normal_wait(self):
        for value in ("nan", "inf", "-inf"):
            self.sleeps = []
            post = FakePost(FakeResponse(429, headers={"Retry-After": value}), FakeResponse(200))
            with self.assertLogs("watcher", level="INFO"):
                self.assertIs(self.send(post), True)
            self.assertEqual(self.sleeps, [notifier.RETRY_WAITS[0]], value)

    def test_error_outside_the_request_returns_false(self):
        def broken_sleep(seconds):
            raise ValueError("sleep broke")

        post = FakePost(FakeResponse(503), FakeResponse(200))
        with self.assertLogs("watcher", level="ERROR") as logs:
            result = notifier.send_email("king@x.test", self.new_jobs, SETTINGS, post=post, sleep=broken_sleep)
        self.assertIs(result, False)
        self.assertTrue(any("NOT sent" in line for line in logs.output))

    def test_409_is_retried_then_success(self):
        post = FakePost(FakeResponse(409, "concurrent idempotent request"), FakeResponse(200))
        with self.assertLogs("watcher", level="INFO"):
            self.assertIs(self.send(post), True)
        self.assertEqual(len(post.calls), 2)

    def test_409_on_every_try_counts_as_probably_sent(self):
        post = FakePost(*(FakeResponse(409) for _ in range(notifier.MAX_TRIES)))
        with self.assertLogs("watcher", level="WARNING") as logs:
            self.assertIs(self.send(post), True)
        self.assertEqual(len(post.calls), notifier.MAX_TRIES)
        self.assertTrue(any("probably sent" in line for line in logs.output))
        self.assertFalse(any(line.startswith("ERROR") for line in logs.output))

    def test_key_in_an_error_message_is_masked(self):
        leak = requests.exceptions.InvalidHeader("Invalid header value b'Bearer re_SECRET_KEY_123'")
        post = FakePost(leak, leak, leak)
        with self.assertLogs("watcher", level="WARNING") as logs:
            self.assertIs(self.send(post), False)
        self.assertFalse(any("re_SECRET_KEY_123" in line for line in logs.output))
        self.assertTrue(any("***" in line for line in logs.output))

    def test_retries_after_connection_error(self):
        post = FakePost(requests.ConnectionError("no network"), FakeResponse(200))
        with self.assertLogs("watcher", level="INFO"):
            self.assertIs(self.send(post), True)
        self.assertEqual(len(post.calls), 2)

    def test_final_failure_returns_false_without_raising_or_logging_the_key(self):
        post = FakePost(requests.Timeout("slow"), FakeResponse(500, "oops"), FakeResponse(502, "bad gateway"))
        with self.assertLogs("watcher", level="WARNING") as logs:
            self.assertIs(self.send(post), False)
        self.assertEqual(len(post.calls), notifier.MAX_TRIES)
        self.assertEqual(len(self.sleeps), notifier.MAX_TRIES - 1)
        self.assertTrue(any("NOT sent" in line and line.startswith("ERROR") for line in logs.output))
        self.assertFalse(any("re_SECRET_KEY_123" in line for line in logs.output))

    def test_wrong_key_is_not_retried(self):
        post = FakePost(FakeResponse(401, "invalid api key"))
        with self.assertLogs("watcher", level="ERROR"):
            self.assertIs(self.send(post), False)
        self.assertEqual(len(post.calls), 1)
        self.assertEqual(self.sleeps, [])

    def test_unexpected_error_never_reaches_the_run(self):
        post = FakePost(ValueError("weird"), ValueError("weird"), ValueError("weird"))
        with self.assertLogs("watcher", level="WARNING"):
            self.assertIs(self.send(post), False)


class EmailSettingsTests(unittest.TestCase):
    def load(self, **env):
        with patch.object(config, "load_dotenv"), patch.dict(os.environ, env, clear=True):
            return config.load_email_settings()

    def test_off_when_key_missing(self):
        self.assertIsNone(self.load())
        self.assertIsNone(self.load(RESEND_API_KEY=""))  # empty GitHub secret
        self.assertIsNone(self.load(RESEND_API_KEY="  "))

    def test_defaults_without_alert_email_to(self):
        settings = self.load(RESEND_API_KEY=" k ")
        self.assertEqual(settings, {"method": "resend", "api_key": "k", "from": config.DEFAULT_ALERT_FROM,
                                    "cooldown_minutes": 60, "daily_limit": 90})

    def test_old_alert_email_to_is_ignored_with_a_note(self):
        with self.assertLogs("watcher", level="INFO") as logs:
            settings = self.load(RESEND_API_KEY="k", ALERT_EMAIL_TO="a@x.test")
        self.assertNotIn("to", settings)
        self.assertIn("ALERT_EMAIL_TO is no longer used", logs.output[0])
        self.assertFalse(any("a@x.test" in line for line in logs.output))
        with self.assertLogs("watcher", level="INFO"):
            self.assertIsNone(self.load(ALERT_EMAIL_TO="a@x.test"))  # an address alone does not switch emails on

    def test_wait_and_daily_limit_settings(self):
        settings = self.load(RESEND_API_KEY="k", EMAIL_ALERT_MINUTES=" 120 ", EMAIL_DAILY_LIMIT="50")
        self.assertEqual((settings["cooldown_minutes"], settings["daily_limit"]), (120, 50))
        settings = self.load(RESEND_API_KEY="k", EMAIL_ALERT_MINUTES="0", EMAIL_DAILY_LIMIT="-3")
        self.assertEqual((settings["cooldown_minutes"], settings["daily_limit"]), (1, 0))  # 0 emails = none sent
        with self.assertLogs("watcher", level="WARNING") as logs:
            settings = self.load(RESEND_API_KEY="k", EMAIL_ALERT_MINUTES="hourly", EMAIL_DAILY_LIMIT="lots")
        self.assertEqual((settings["cooldown_minutes"], settings["daily_limit"]), (60, 90))
        self.assertEqual(len(logs.output), 2)

    def test_pasted_newline_around_key_is_stripped(self):
        settings = self.load(RESEND_API_KEY="re_abc\r\n")
        self.assertEqual(settings["api_key"], "re_abc")

    def test_key_with_hidden_characters_turns_alerts_off_without_logging_it(self):
        for bad in ("re_abc\r\nxyz", "re_abc xyz", "re_abc\x07xyz"):
            with self.assertLogs("watcher", level="ERROR") as logs:
                self.assertIsNone(self.load(RESEND_API_KEY=bad))
            self.assertFalse(any("re_abc" in line for line in logs.output))
            self.assertIn("Email alerts are off", logs.output[0])

    def test_own_sender(self):
        settings = self.load(RESEND_API_KEY="k", ALERT_EMAIL_FROM="Jobs <j@x.test>")
        self.assertEqual(settings["from"], "Jobs <j@x.test>")


if __name__ == "__main__":
    logging.basicConfig(level=logging.CRITICAL)
    unittest.main()

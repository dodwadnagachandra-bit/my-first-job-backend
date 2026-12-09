# Tests for sending the alert emails through SMTP (e.g. Gmail with an App Password): the settings in
# watcher/config.py, notifier.SmtpSession / send_email and the run in watcher/email_alerts.py.
# Offline: the smtplib classes are replaced by FakeSmtp below, and sleep is faked.
import os
import smtplib
import unittest
from unittest.mock import patch

from tests.test_notifier import FakePost, FakeResponse
from watcher import config, email_alerts, notifier
from watcher.models import Job

PASSWORD = "abcdefghijklmnop"
USER = "myfirstjob.alerts@gmail.com"
SMTP_SETTINGS = {"method": "smtp", "smtp_host": "smtp.gmail.com", "smtp_port": 465, "smtp_user": USER,
                 "smtp_password": PASSWORD, "from": f"My First Job <{USER}>", "cooldown_minutes": 60,
                 "daily_limit": 90}
U1 = "11111111-aaaa-4aaa-8aaa-111111111111"
U2 = "22222222-bbbb-4bbb-8bbb-222222222222"
U3 = "33333333-cccc-4ccc-8ccc-333333333333"
REAL_SMTP_SESSION = notifier.SmtpSession  # some tests replace notifier.SmtpSession with one built on FakeSmtp


def job(number, title="Engineer"):
    return Job(external_id=str(number), title=title, location="Pune", url=f"https://x.test/{number}")


class FakeSmtpWorld:
    """Stands in for the mail server. connect/login/send: lists of what each call does in turn (None = works,
    an exception = raised); when a list is empty the call works. Every connection made is kept in `connections`."""

    def __init__(self, connect=(), login=(), send=()):
        self.plan = {"connect": list(connect), "login": list(login), "send": list(send)}
        self.connections = []

    def next(self, step):
        answer = self.plan[step].pop(0) if self.plan[step] else None
        if answer is not None:
            raise answer

    def smtp_class(self, kind):
        world = self

        class FakeSmtp:
            def __init__(self, host, port, timeout=None, context=None):
                self.kind, self.host, self.port, self.timeout, self.context = kind, host, port, timeout, context
                self.calls = []
                world.connections.append(self)
                world.next("connect")

            def starttls(self, context=None):
                self.calls.append(("starttls", context))

            def login(self, user, password):
                self.calls.append(("login", user, password))
                world.next("login")

            def send_message(self, message, from_addr=None, to_addrs=None):
                self.calls.append(("send", message, from_addr, list(to_addrs)))
                world.next("send")

            def quit(self):
                self.calls.append(("quit",))

            def close(self):
                self.calls.append(("close",))

        return FakeSmtp

    def session(self, settings=SMTP_SETTINGS):
        return REAL_SMTP_SESSION(settings, smtp_ssl=self.smtp_class("ssl"), smtp_plain=self.smtp_class("plain"))

    def sent(self):
        return [call for connection in self.connections for call in connection.calls if call[0] == "send"]

    def logins(self):
        return [call for connection in self.connections for call in connection.calls if call[0] == "login"]


def assert_nothing_secret(test, lines, *extra):
    text = "\n".join(lines)
    for secret in (PASSWORD, USER, "gmail.com", "@x.test") + extra:
        test.assertNotIn(secret, text)


class SmtpSettingsTests(unittest.TestCase):
    def load(self, **env):
        with patch.object(config, "load_dotenv"), patch.dict(os.environ, env, clear=True):
            return config.load_email_settings()

    def test_smtp_wins_over_resend_with_gmail_defaults(self):
        settings = self.load(SMTP_HOST=" smtp.gmail.com ", SMTP_USER=USER, SMTP_PASSWORD="abcd efgh ijkl mnop\r\n",
                             RESEND_API_KEY="re_key")
        self.assertEqual(settings, SMTP_SETTINGS)  # port 465, spaces of the App Password removed, From = account

    def test_port_587_and_wrong_port(self):
        settings = self.load(SMTP_HOST="smtp.gmail.com", SMTP_USER=USER, SMTP_PASSWORD=PASSWORD, SMTP_PORT="587")
        self.assertEqual(settings["smtp_port"], 587)
        for bad in ("ssl", "0", "70000"):
            with self.assertLogs("watcher", "WARNING"):
                settings = self.load(SMTP_HOST="smtp.gmail.com", SMTP_USER=USER, SMTP_PASSWORD=PASSWORD,
                                     SMTP_PORT=bad)
            self.assertEqual(settings["smtp_port"], 465, bad)

    def test_resend_when_smtp_is_not_set(self):
        settings = self.load(RESEND_API_KEY="re_key", SMTP_HOST="", SMTP_USER="", SMTP_PASSWORD="", SMTP_PORT="")
        self.assertEqual((settings["method"], settings["api_key"], settings["from"]),
                         ("resend", "re_key", config.DEFAULT_ALERT_FROM))
        self.assertNotIn("smtp_password", settings)

    def test_incomplete_smtp_falls_back_to_resend_or_off_with_a_warning(self):
        with self.assertLogs("watcher", "WARNING") as logs:
            settings = self.load(SMTP_HOST="smtp.gmail.com", SMTP_USER=USER, SMTP_PASSWORD="   ",
                                 RESEND_API_KEY="re_key")
        self.assertEqual(settings["method"], "resend")
        self.assertIn("must all be set", logs.output[0])
        assert_nothing_secret(self, logs.output)
        with self.assertLogs("watcher", "WARNING"):
            self.assertIsNone(self.load(SMTP_PASSWORD=PASSWORD))  # no Resend key either: off

    def test_hidden_characters_turn_smtp_off_without_logging_them(self):
        with self.assertLogs("watcher", "ERROR") as logs:
            settings = self.load(SMTP_HOST="smtp.gmail.com", SMTP_USER=USER, SMTP_PASSWORD="abcd\x07efgh")
        self.assertIsNone(settings)
        assert_nothing_secret(self, logs.output, "abcd")

    def test_own_from_that_is_not_the_account_gives_a_warning_without_addresses(self):
        with self.assertLogs("watcher", "WARNING") as logs:
            settings = self.load(SMTP_HOST="smtp.gmail.com", SMTP_USER=USER, SMTP_PASSWORD=PASSWORD,
                                 ALERT_EMAIL_FROM="Jobs <alerts@other.test>")
        self.assertEqual(settings["from"], "Jobs <alerts@other.test>")
        self.assertIn("Gmail will probably show", logs.output[0])
        assert_nothing_secret(self, logs.output, "other.test")

    def test_own_from_with_the_account_address_is_fine(self):
        with patch.object(config.logging.getLogger("watcher"), "warning") as warning:
            settings = self.load(SMTP_HOST="smtp.gmail.com", SMTP_USER=USER, SMTP_PASSWORD=PASSWORD,
                                 ALERT_EMAIL_FROM=f"Job Alerts <{USER.upper()}>")
        self.assertEqual(settings["from"], f"Job Alerts <{USER.upper()}>")
        warning.assert_not_called()


class SmtpSendTests(unittest.TestCase):
    def setUp(self):
        self.sleeps = []
        self.new_jobs = [("Acme", job(1)), ("Beta", job(2))]

    def send(self, session, to="friend@x.test", key="alert-email-b1", settings=SMTP_SETTINGS):
        return notifier.send_email(to, self.new_jobs, settings, post=FakePost(), sleep=self.sleeps.append,
                                   idempotency_key=key, label="user 1234abcd", smtp_session=session)

    def test_ssl_on_465_sends_the_same_email_as_resend(self):
        world = FakeSmtpWorld()
        with self.assertLogs("watcher", "INFO") as logs:
            self.assertIs(self.send(world.session()), True)
        connection = world.connections[0]
        self.assertEqual((connection.kind, connection.host, connection.port, connection.timeout),
                         ("ssl", "smtp.gmail.com", 465, notifier.TIMEOUT_SECONDS))
        self.assertIsNotNone(connection.context)
        self.assertEqual([call[0] for call in connection.calls], ["login", "send"])  # no STARTTLS on 465
        self.assertEqual(connection.calls[0], ("login", USER, PASSWORD))
        _, message, from_addr, to_addrs = connection.calls[1]
        self.assertEqual((from_addr, to_addrs), (USER, ["friend@x.test"]))
        self.assertEqual(message["Subject"], notifier.build_subject(self.new_jobs))
        self.assertEqual(message["From"], f"My First Job <{USER}>")
        self.assertEqual(message["To"], "friend@x.test")
        self.assertEqual(message["Message-ID"], "<alert-email-b1@gmail.com>")
        self.assertEqual(message.get_content_type(), "multipart/alternative")
        text_part = message.get_body(("plain",)).get_content()
        html_part = message.get_body(("html",)).get_content()
        self.assertEqual(text_part.strip(), notifier.build_text(self.new_jobs).strip())
        self.assertEqual(html_part.strip(), notifier.build_html(self.new_jobs).strip())
        message.as_bytes()  # renders as a real email
        assert_nothing_secret(self, logs.output)

    def test_starttls_on_587_before_the_login(self):
        world = FakeSmtpWorld()
        settings = dict(SMTP_SETTINGS, smtp_port=587)
        with self.assertLogs("watcher", "INFO"):
            self.assertIs(self.send(world.session(settings), settings=settings), True)
        connection = world.connections[0]
        self.assertEqual((connection.kind, connection.port), ("plain", 587))
        self.assertEqual([call[0] for call in connection.calls], ["starttls", "login", "send"])
        self.assertIsNotNone(connection.calls[0][1])  # certificate-checking TLS context

    def test_one_connection_and_login_for_several_emails(self):
        world = FakeSmtpWorld()
        session = world.session()
        with self.assertLogs("watcher", "INFO"):
            self.assertIs(self.send(session, key="alert-email-b1"), True)
            self.assertIs(self.send(session, to="other@x.test", key="alert-email-b2"), True)
        self.assertEqual(len(world.connections), 1)
        self.assertEqual(len(world.logins()), 1)
        self.assertEqual(len(world.sent()), 2)
        session.close()
        self.assertEqual(world.connections[0].calls[-1], ("quit",))

    def test_without_a_session_one_is_made_and_closed(self):
        world = FakeSmtpWorld()
        with patch.object(notifier, "SmtpSession", lambda settings: world.session(settings)):
            with self.assertLogs("watcher", "INFO"):
                self.assertIs(self.send(None), True)
        self.assertEqual(world.connections[0].calls[-1], ("quit",))

    def test_dropped_connection_is_retried_on_a_new_connection(self):
        world = FakeSmtpWorld(send=[smtplib.SMTPServerDisconnected("Connection unexpectedly closed")])
        with self.assertLogs("watcher", "INFO"):
            self.assertIs(self.send(world.session()), True)
        self.assertEqual(len(world.connections), 2)
        self.assertEqual(self.sleeps, [notifier.RETRY_WAITS[0]])
        message_ids = {call[1]["Message-ID"] for call in world.sent()}
        self.assertEqual(message_ids, {"<alert-email-b1@gmail.com>"})  # the same email on every try

    def test_temporary_4xx_and_timeout_are_retried_at_most_three_times(self):
        world = FakeSmtpWorld(send=[smtplib.SMTPDataError(451, b"4.3.0 Try again later"), TimeoutError("timed out"),
                                    smtplib.SMTPDataError(421, b"4.7.0 Temporary System Problem")])
        session = world.session()
        with self.assertLogs("watcher", "WARNING") as logs:
            self.assertIs(self.send(session), False)
        self.assertEqual(len(world.sent()), notifier.MAX_TRIES)
        self.assertEqual(self.sleeps, list(notifier.RETRY_WAITS))
        self.assertTrue(any(line.startswith("ERROR") and "NOT sent" in line for line in logs.output))
        self.assertFalse(session.stopped)  # the login worked: the next email may still go

    def test_refused_address_5xx_is_failed_without_retry_and_masked(self):
        refusal = smtplib.SMTPRecipientsRefused(
            {"friend@x.test": (550, b"5.1.1 The email account that you tried to reach does not exist: friend@x.test")})
        world = FakeSmtpWorld(send=[refusal])
        session = world.session()
        with self.assertLogs("watcher", "ERROR") as logs:
            self.assertIs(self.send(session), False)
        self.assertEqual(len(world.sent()), 1)
        self.assertEqual(self.sleeps, [])
        self.assertIn("user 1234abcd", logs.output[-1])
        assert_nothing_secret(self, logs.output, "friend")
        self.assertFalse(session.stopped)
        with self.assertLogs("watcher", "INFO"):
            self.assertIs(self.send(session, key="alert-email-b2"), True)
        self.assertEqual(len(world.connections), 1)  # the connection is still good after a refused address

    def test_other_5xx_is_not_retried(self):
        world = FakeSmtpWorld(send=[smtplib.SMTPDataError(552, b"5.7.0 message content rejected")])
        with self.assertLogs("watcher", "ERROR"):
            self.assertIs(self.send(world.session()), False)
        self.assertEqual((len(world.sent()), self.sleeps), (1, []))

    def test_login_refused_535_gives_one_hint_and_stops_the_session(self):
        error = smtplib.SMTPAuthenticationError(
            535, f"5.7.8 Username and Password not accepted for {USER} ({PASSWORD})".encode())
        world = FakeSmtpWorld(login=[error])
        session = world.session()
        with self.assertLogs("watcher", "ERROR") as logs:
            self.assertIs(self.send(session), False)
        self.assertEqual(len(world.logins()), 1)  # no second wrong login
        self.assertEqual(self.sleeps, [])
        self.assertEqual(sum(notifier.LOGIN_REFUSED_HINT in line for line in logs.output), 1)
        self.assertTrue(session.stopped)
        assert_nothing_secret(self, logs.output)
        self.assertEqual(world.connections[0].calls[-1], ("quit",))  # the refused connection is closed

    def test_temporary_login_problem_454_is_retried(self):
        world = FakeSmtpWorld(login=[smtplib.SMTPAuthenticationError(454, b"4.7.0 Too many login attempts")])
        with self.assertLogs("watcher", "INFO"):
            self.assertIs(self.send(world.session()), True)
        self.assertEqual(len(world.logins()), 2)

    def test_unreachable_server_stops_the_session_after_three_tries(self):
        world = FakeSmtpWorld(connect=[ConnectionRefusedError("refused")] * 3)
        session = world.session()
        with self.assertLogs("watcher", "WARNING"):
            self.assertIs(self.send(session), False)
        self.assertEqual(len(world.connections), notifier.MAX_TRIES)
        self.assertTrue(session.stopped)

    def test_server_without_starttls_is_not_retried_and_stops_the_session(self):
        world = FakeSmtpWorld(login=[smtplib.SMTPNotSupportedError("STARTTLS extension not supported by server.")])
        settings = dict(SMTP_SETTINGS, smtp_port=587)
        session = world.session(settings)
        with self.assertLogs("watcher", "ERROR"):
            self.assertIs(self.send(session, settings=settings), False)
        self.assertEqual((len(world.connections), self.sleeps), (1, []))
        self.assertTrue(session.stopped)
        with self.assertLogs("watcher", "ERROR"):
            self.assertIs(self.send(session, settings=settings), False)  # a stopped session sends nothing more
        self.assertEqual(len(world.connections), 1)

    def test_line_break_in_a_company_name_does_not_reach_the_header(self):
        world = FakeSmtpWorld()
        self.new_jobs = [("Acme\r\nBcc: evil@x.test", job(1))]
        with self.assertLogs("watcher", "INFO"):
            self.assertIs(self.send(world.session()), True)
        message = world.sent()[0][1]
        self.assertNotIn("\n", message["Subject"])
        self.assertIsNone(message["Bcc"])

    def test_bad_address_is_failed_not_raised(self):
        world = FakeSmtpWorld()
        with self.assertLogs("watcher", "ERROR") as logs:
            self.assertIs(self.send(world.session(), to="friend@x.test\r\nBcc: a@x.test"), False)
        self.assertEqual(world.sent(), [])
        assert_nothing_secret(self, logs.output)


def batch(batch_id, user_id, email, *jobs):
    return {"batch_id": batch_id, "user_id": user_id, "email": email, "jobs": [("Acme", j) for j in jobs]}


class FakeRepo:
    def __init__(self, batches):
        self.batches, self.finished = batches, []

    def claim_email_batches(self, cooldown_minutes, daily_limit, max_emails):
        return self.batches

    def finish_email_batch(self, batch_id, outcome):
        self.finished.append((batch_id, outcome))
        return True


class SmtpRunTests(unittest.TestCase):
    def setUp(self):
        self.sleeps = []
        self.repo = FakeRepo([batch("b1", U1, "one@x.test", job(1)), batch("b2", U2, "two@x.test", job(2)),
                              batch("b3", U3, "three@x.test", job(3))])

    def run_emails(self, world, settings=SMTP_SETTINGS, post=None):
        with patch.object(notifier, "SmtpSession", lambda s: world.session(s)):
            return email_alerts.send_due_emails(self.repo, settings, post=post or FakePost(),
                                                sleep=self.sleeps.append, clock=lambda: 0)

    def test_all_emails_through_one_connection_and_closed_at_the_end(self):
        world = FakeSmtpWorld()
        with self.assertLogs("watcher", "INFO") as logs:
            result = self.run_emails(world)
        self.assertEqual(result, {"emails": 3, "sent": 3, "failed": 0, "skipped": 0})
        self.assertEqual(self.repo.finished, [("b1", "sent"), ("b2", "sent"), ("b3", "sent")])
        self.assertEqual(len(world.connections), 1)
        self.assertEqual([call[3] for call in world.sent()], [["one@x.test"], ["two@x.test"], ["three@x.test"]])
        self.assertEqual(self.sleeps, [email_alerts.SEND_GAP_SECONDS] * 2)
        self.assertEqual(world.connections[0].calls[-1], ("quit",))
        self.assertTrue(any("sending through SMTP" in line for line in logs.output))
        assert_nothing_secret(self, logs.output, "one@", "two@", "three@")

    def test_login_refused_fails_one_email_and_skips_the_rest(self):
        world = FakeSmtpWorld(login=[smtplib.SMTPAuthenticationError(535, b"5.7.8 BadCredentials")])
        with self.assertLogs("watcher", "INFO") as logs:
            result = self.run_emails(world)
        self.assertEqual(result, {"emails": 3, "sent": 0, "failed": 1, "skipped": 2})
        self.assertEqual(self.repo.finished, [("b1", "failed"), ("b2", "skipped"), ("b3", "skipped")])
        self.assertEqual(len(world.logins()), 1)
        self.assertEqual(self.sleeps, [])  # no gaps or retries for the skipped ones
        self.assertEqual(sum(notifier.LOGIN_REFUSED_HINT in line for line in logs.output), 1)
        self.assertTrue(any("2 left for the next run (sending stopped: the email login was refused)" in line
                            for line in logs.output))
        assert_nothing_secret(self, logs.output)

    def test_one_refused_address_does_not_stop_the_others(self):
        world = FakeSmtpWorld(send=[None, smtplib.SMTPRecipientsRefused({"two@x.test": (550, b"5.1.1 no such user")})])
        with self.assertLogs("watcher", "INFO"):
            result = self.run_emails(world)
        self.assertEqual(self.repo.finished, [("b1", "sent"), ("b2", "failed"), ("b3", "sent")])
        self.assertEqual(result["sent"], 2)

    def test_resend_path_is_unchanged_when_smtp_is_not_set(self):
        world = FakeSmtpWorld()
        settings = {"method": "resend", "api_key": "re_SECRET", "from": config.DEFAULT_ALERT_FROM,
                    "cooldown_minutes": 60, "daily_limit": 90}
        post = FakePost(FakeResponse(200), FakeResponse(200), FakeResponse(200))
        with self.assertLogs("watcher", "INFO") as logs:
            result = self.run_emails(world, settings=settings, post=post)
        self.assertEqual(result["sent"], 3)
        self.assertEqual(world.connections, [])  # no SMTP at all
        self.assertEqual(len(post.calls), 3)
        self.assertEqual(post.calls[0][0], notifier.RESEND_URL)
        self.assertTrue(any("sending through Resend" in line for line in logs.output))


if __name__ == "__main__":
    unittest.main()

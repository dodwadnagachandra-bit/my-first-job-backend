# Tests that the run logs (public on GitHub) contain no user ids, phone tokens or email addresses.
import io
import logging
import time
import unittest

from watcher.log_privacy import NOISY_LOGGERS, PrivateFormatter, redact, setup_logging

USER_ID = "11111111-aaaa-4aaa-8aaa-111111111111"


class RedactTests(unittest.TestCase):
    def test_ids_tokens_and_addresses_are_hidden(self):
        cases = {
            f"Key (user_id)=({USER_ID}) is not present": "Key (user_id)=(<id>) is not present",
            f"push_tokens?user_id=in.%28{USER_ID}%2C{USER_ID.upper()}%29": "push_tokens?user_id=in.%28<id>%2C<id>%29",
            '"ExponentPushToken[abc-12_x]" is not registered': '"<phone>" is not registered',
            "token=in.%28ExponentPushToken%5Babc%5D%29": "token=in.%28<phone>%29",
            "refused: some.one@mail.example.com (550)": "refused: <email> (550)",
            "email=eq.some.one%40mail.example.com&limit=1": "email=<email>&limit=1",
        }
        for text, expected in cases.items():
            with self.subTest(text):
                self.assertEqual(redact(text), expected)

    def test_a_token_cut_off_in_the_middle_is_hidden_too(self):
        # push.py logs only the first 200 characters of an answer, so a token can lose its end
        self.assertEqual(redact("HTTP 400: ExponentPushToken[abc"), "HTTP 400: <phone>")

    def test_very_long_unbroken_text_is_quick(self):
        # An error text can hold a whole page without spaces; the first version needed 79 s for 100,000 letters.
        size = 100_000
        for piece in ("a", "a.", "%40", "a%40", "a@", "a@b.", "a" * 64 + "@", "ExpoPushToken[", "ExpoPushToken%5B",
                      "0123abcd-", "0123abcd-0123-"):
            with self.subTest(piece):
                start = time.perf_counter()
                redact(piece * (size // len(piece)))
                self.assertLess(time.perf_counter() - start, 5)  # seconds; far below that on any machine

    def test_an_address_inside_long_text_is_still_hidden(self):
        text = redact("x" * 5000 + " some.one@mail.example.com " + "y" * 5000)
        self.assertEqual(text, "x" * 5000 + " <email> " + "y" * 5000)

    def test_ordinary_lines_stay_as_they_are(self):
        for text in ("", "Checked 157 companies, 0 failed, 3 new jobs", "Failed to check Johnson & Johnson",
                     "Alert email sent to user 1 (2 job(s))", "https://x.test/jobs/2026-12-20-engineer?id=12345678"):
            with self.subTest(text):
                self.assertEqual(redact(text), text)


class LoggingSetupTests(unittest.TestCase):
    def setUp(self):
        root = logging.getLogger()
        loggers = [root, *map(logging.getLogger, NOISY_LOGGERS)]
        levels = [logger.level for logger in loggers]
        handlers = root.handlers[:]

        def restore():
            root.handlers[:] = handlers
            for logger, level in zip(loggers, levels):
                logger.setLevel(level)

        self.addCleanup(restore)
        self.out = io.StringIO()
        root.handlers[:] = [logging.StreamHandler(self.out)]
        root.setLevel(logging.INFO)

    def test_database_addresses_are_not_logged_but_problems_are(self):
        setup_logging()
        logging.getLogger("httpx").info("HTTP Request: GET https://x.test/push_tokens?user_id=in.(%s)", USER_ID)
        logging.getLogger("watcher").info("Push alerts: 1 of 1 phone(s) accepted by Expo")
        text = self.out.getvalue()
        self.assertNotIn("HTTP Request", text)
        self.assertIn("INFO Push alerts: 1 of 1", text)

    def test_error_texts_and_tracebacks_are_cleaned(self):
        setup_logging()
        try:
            raise RuntimeError(f"no row for {USER_ID}")
        except RuntimeError as error:
            logging.getLogger("watcher").exception("Failed (%s)", error)
        text = self.out.getvalue()
        self.assertIn("Traceback", text)
        self.assertEqual(text.count("<id>"), 2)  # in the message and in the traceback
        self.assertNotIn(USER_ID, text)

    def test_formatter_keeps_the_normal_format(self):
        record = logging.LogRecord("watcher", logging.INFO, "f", 1, "Checked %d", (3,), None)
        self.assertEqual(PrivateFormatter("%(levelname)s %(message)s").format(record), "INFO Checked 3")


if __name__ == "__main__":
    unittest.main()

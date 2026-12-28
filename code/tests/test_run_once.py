# Tests for run_once.py, with the settings, database and company checks all faked.
import io
import logging
import unittest
from unittest.mock import patch

import run_once
from watcher.log_privacy import PrivateFormatter
from watcher.models import Job


class FakeRunRepo:
    """Stands in for SupabaseRepository: only the alert-queue methods run_once itself calls."""

    def __init__(self, claims=False, claimed=None, error=None):
        self.claims, self.claimed, self.error = claims, claimed or [], error
        self.claim_calls = 0

    def check_alert_claims(self):
        return self.claims

    def claim_job_alerts(self):
        self.claim_calls += 1
        if self.error:
            raise self.error
        return self.claimed


class OutputEncodingTests(unittest.TestCase):
    def test_new_job_outside_cp1252_is_printed_when_output_goes_to_a_file(self):
        jobs = [
            Job(external_id="1", title="Engineer", location="Bengalūru, Karnātaka", url="https://x.test/1"),
            Job(external_id="2", title="Analyst", location="Pune", url="https://x.test/2", details="Posts: 4"),
        ]
        summary = {"checked": 1, "failed": 0, "new_jobs": [("Company A", job) for job in jobs]}
        # Windows Python gives redirected output this encoding, which has no "ā".
        raw = io.BytesIO()
        stdout = io.TextIOWrapper(raw, encoding="cp1252")

        with patch.object(run_once, "load_settings", return_value=("https://x.test", "k", 2)), \
                patch.object(run_once, "load_ats_filters", return_value=(set(), set())), \
                patch.object(run_once, "load_workday_backup_minutes", return_value=45), \
                patch.object(run_once, "load_psu_backup_minutes", return_value=120), \
                patch.object(run_once, "create_repository", return_value=FakeRunRepo()), \
                patch.object(run_once, "run_all", return_value=summary), \
                patch.object(run_once, "load_email_settings", return_value=None), \
                patch.object(run_once, "load_push_settings", return_value=None), \
                patch.object(run_once.logging, "basicConfig"), \
                patch("sys.stdout", stdout):
            run_once.main()

        stdout.flush()
        text = raw.getvalue().decode("utf-8")
        self.assertIn("Karnātaka", text)
        self.assertIn("NEW: Company A - Analyst", text)
        self.assertIn("Posts: 4", text)


SENT_NONE = {"emails": 0, "sent": 0, "failed": 0, "skipped": 0}


class AlertEmailTests(unittest.TestCase):
    """run_once queues the new jobs for each app user's email, then sends the emails that are due (every run,
    also without new jobs). Nothing real is sent: queue_emails and send_due_emails are faked."""

    def _run(self, new_jobs, sent=SENT_NONE, queued=1, pushed=None, company_ids=None, repo=None, skipped=0,
             skipped_psu=0, settings="default", edge_only=0):
        if company_ids is None:
            company_ids = [f"c{i}" for i in range(len(new_jobs))]
        summary = {"checked": 1, "failed": 0, "new_jobs": new_jobs, "new_job_company_ids": company_ids,
                   "skipped_recent": skipped, "skipped_recent_psu": skipped_psu, "edge_only": edge_only}
        self.repo = repo or FakeRunRepo()
        if settings == "default":
            settings = {"api_key": "k", "from": "a@x.test", "cooldown_minutes": 60, "daily_limit": 90}
        self.settings = settings
        raw = io.BytesIO()
        out = io.TextIOWrapper(raw, encoding="utf-8")
        with patch.object(run_once, "load_settings", return_value=("https://x.test", "k", 2)), \
                patch.object(run_once, "load_ats_filters", return_value=(set(), set())), \
                patch.object(run_once, "load_workday_backup_minutes", return_value=45), \
                patch.object(run_once, "load_psu_backup_minutes", return_value=120), \
                patch.object(run_once, "create_repository", return_value=self.repo), \
                patch.object(run_once, "run_all", return_value=summary) as run_all, \
                patch.object(run_once, "load_email_settings", return_value=settings), \
                patch.object(run_once, "queue_emails", return_value=queued) as queue, \
                patch.object(run_once, "send_due_emails", return_value=sent) as send, \
                patch.object(run_once, "load_push_settings", return_value={"access_token": None}), \
                patch.object(run_once, "send_push", return_value=pushed) as send_push, \
                patch.object(run_once.logging, "basicConfig"), \
                patch("sys.stdout", out):
            run_once.main()
        out.flush()
        self.send_push = send_push
        self.run_all = run_all
        self.queue = queue
        return send, raw.getvalue().decode("utf-8")

    jobs = [("Company A", Job(external_id="1", title="Engineer", location="Pune", url="https://x.test/1"))]

    def test_named_companies_reach_the_run_and_the_log(self):
        with patch.object(run_once, "load_company_filters", return_value=(["RTX", "Tata AIG"], ["Merck KGaA"])):
            _, text = self._run([])
        self.assertEqual(self.run_all.call_args.kwargs["also_companies"], ["RTX", "Tata AIG"])
        self.assertEqual(self.run_all.call_args.kwargs["skip_companies"], ["Merck KGaA"])
        self.assertIn("And also these companies: RTX, Tata AIG", text)
        self.assertIn("Skipping these companies: Merck KGaA", text)

    def test_new_jobs_are_queued_then_due_emails_sent(self):
        send, text = self._run(self.jobs, queued=2, sent={"emails": 2, "sent": 2, "failed": 0, "skipped": 0})
        self.queue.assert_called_once_with([("c0", "Company A", self.jobs[0][1])], self.repo, self.settings)
        send.assert_called_once_with(self.repo, self.settings)
        self.assertIn("Alert emails: 2 job alert(s) queued for app users", text)
        self.assertIn("Alert emails: 2 of 2 sent", text)

    def test_without_new_jobs_waiting_emails_are_still_sent(self):
        send, text = self._run([], sent={"emails": 1, "sent": 1, "failed": 0, "skipped": 0})
        self.queue.assert_not_called()
        send.assert_called_once()
        self.assertIn("Alert emails: 1 of 1 sent", text)

    def test_nothing_due_prints_nothing(self):
        send, text = self._run([])
        send.assert_called_once()
        self.assertNotIn("Alert email", text)

    def test_failed_and_left_over_emails_are_reported_not_raised(self):
        _, text = self._run(self.jobs, sent={"emails": 4, "sent": 1, "failed": 2, "skipped": 1})
        self.assertIn("Alert emails: 1 of 4 sent, 2 failed (tried again after the user's wait), "
                      "1 left for the next run", text)
        _, text = self._run(self.jobs, sent=False, queued=False)
        self.assertIn("Alert emails NOT queued (see the error above)", text)
        self.assertIn("Alert emails NOT sent (see the error above)", text)

    def test_alerts_off_is_reported(self):
        _, text = self._run(self.jobs, sent=None, queued=None, settings=None)
        self.queue.assert_called_once()  # queue_emails itself does nothing when settings is None
        self.assertIn("email alerts are off", text)
        self.assertNotIn("queued", text)

    def test_missing_company_ids_are_not_queued(self):
        _, text = self._run(self.jobs, company_ids=[])
        self.queue.assert_not_called()
        self.assertIn("Alert emails NOT queued: company ids missing", text)

    def test_backup_setting_reaches_the_run_and_skips_are_printed(self):
        _, text = self._run([], skipped=47)
        self.assertEqual(self.run_all.call_args.kwargs["backup_minutes"], 45)
        self.assertEqual(self.run_all.call_args.kwargs["psu_backup_minutes"], 120)
        self.assertIn("Left out 47 Workday companies the Supabase checker checked in the last 45 min", text)
        _, text = self._run([])
        self.assertNotIn("Left out", text)

    def test_psu_skips_are_printed_on_their_own_line(self):
        _, text = self._run([], skipped=0, skipped_psu=13)
        self.assertIn("Left out 13 government (PSU) companies the Supabase checker checked in the last 120 min", text)
        self.assertNotIn("Workday companies", text)
        self.assertNotIn("only Supabase can read", text)
        _, text = self._run([], edge_only=1)
        self.assertIn("Left out 1 government (PSU) companies only Supabase can read", text)


class CrashTests(unittest.TestCase):
    def _main(self, error):
        """Runs main() with a run that raises `error`; returns what was raised and what was written to the log."""
        out = io.StringIO()
        handler = logging.StreamHandler(out)
        handler.setFormatter(PrivateFormatter("%(levelname)s %(message)s"))
        logger = logging.getLogger("watcher")
        logger.addHandler(handler)
        self.addCleanup(logger.removeHandler, handler)
        with patch.object(run_once, "setup_logging"), patch.object(run_once, "run", side_effect=error), \
                patch("sys.stdout", io.TextIOWrapper(io.BytesIO())), \
                patch("sys.stderr", io.TextIOWrapper(io.BytesIO())):
            with self.assertRaises(BaseException) as caught:
                run_once.main()
        return caught.exception, out.getvalue()

    def test_a_crash_is_logged_without_user_data_and_exits_with_1(self):
        user_id = "11111111-aaaa-4aaa-8aaa-111111111111"
        raised, text = self._main(RuntimeError(f"no row for {user_id}, one@mail.test"))
        self.assertIsInstance(raised, SystemExit)
        self.assertEqual(raised.code, 1)
        self.assertIn("Traceback", text)
        self.assertIn("RuntimeError: no row for <id>, <email>", text)
        self.assertNotIn(user_id, text)

    def test_stopping_the_program_is_not_swallowed(self):
        for error in (KeyboardInterrupt(), SystemExit(3)):
            with self.subTest(type(error).__name__):
                raised, text = self._main(error)
                self.assertIs(raised, error)
                self.assertEqual(text, "")


class AlertQueueTests(unittest.TestCase):
    """With migration step 14 the run sends the WAITING alerts, also those the Supabase Edge checker found."""

    _run = AlertEmailTests._run
    here = Job(external_id="1", title="Engineer", location="Pune", url="https://x.test/1")
    edge = Job(external_id="/job/Pune/Analyst_R9", title="Analyst", location="Pune, India", url="https://wd.test/9")

    def test_waiting_alerts_from_every_checker_are_queued_once(self):
        repo = FakeRunRepo(claims=True, claimed=[("c0", "Company A", self.here), ("w1", "Visa", self.edge)])
        _, text = self._run([("Company A", self.here)], repo=repo,
                            pushed={"phones": 1, "sent": 1, "failed": 0, "removed": 0})
        self.assertEqual(repo.claim_calls, 1)
        self.assertEqual(self.queue.call_args.args[0], repo.claimed)
        self.assertEqual(self.send_push.call_args.args[0], repo.claimed)
        self.assertIn("Alerts to send: 2 new job(s), 1 of them found by the Supabase checker", text)
        self.assertIn("ALSO NEW: Visa - Analyst (Pune, India) https://wd.test/9", text)
        self.assertNotIn("ALSO NEW: Company A", text)  # already printed as NEW

    def test_edge_alerts_are_queued_even_when_this_run_found_nothing(self):
        repo = FakeRunRepo(claims=True, claimed=[("w1", "Visa", self.edge)])
        self._run([], repo=repo)
        self.queue.assert_called_once()

    def test_nothing_waiting_queues_and_pushes_nothing(self):
        send, text = self._run([("Company A", self.here)], repo=FakeRunRepo(claims=True, claimed=[]))
        self.queue.assert_not_called()  # e.g. another run took this job first
        self.send_push.assert_not_called()
        send.assert_called_once()  # emails held back from earlier runs may be due
        self.assertNotIn("Alert", text)

    def test_queue_error_queues_nothing_and_keeps_the_alerts_waiting(self):
        repo = FakeRunRepo(claims=True, error=RuntimeError("database down"))
        with self.assertLogs("watcher", "ERROR"):
            send, text = self._run([("Company A", self.here)], repo=repo)
        self.queue.assert_not_called()
        self.send_push.assert_not_called()
        send.assert_called_once()  # harmless: it reports its own error if the database is down
        self.assertIn("Alerts NOT sent: the waiting alerts could not be read", text)

    def test_without_the_queue_only_this_runs_jobs_are_queued(self):
        repo = FakeRunRepo(claims=False, claimed=[("w1", "Visa", self.edge)])
        self._run([("Company A", self.here)], repo=repo)
        self.assertEqual(repo.claim_calls, 0)
        self.assertEqual(self.queue.call_args.args[0], [("c0", "Company A", self.here)])


class PushAlertTests(unittest.TestCase):
    """run_once sends push alerts with the company id of each new job. Nothing real is sent."""

    _run = AlertEmailTests._run  # same faked run (also fakes the push)
    jobs = [("Company A", Job(external_id="1", title="Engineer", location="Pune", url="https://x.test/1"))]

    def test_push_gets_company_ids_and_repo_even_when_email_failed(self):
        _, text = self._run(self.jobs, sent=False, queued=False,
                            pushed={"phones": 2, "sent": 2, "failed": 0, "removed": 1})
        self.send_push.assert_called_once()
        alerts, repo, settings = self.send_push.call_args.args
        self.assertEqual(alerts, [("c0", "Company A", self.jobs[0][1])])
        self.assertIs(repo, self.repo)
        self.assertIn("Push alerts sent to 2 of 2 phone(s), 1 old phone(s) removed", text)

    def test_no_new_jobs_no_push(self):
        _, text = self._run([])
        self.send_push.assert_not_called()
        self.assertNotIn("Push", text)

    def test_push_results_are_printed(self):
        for pushed, expected in ((None, "push alerts are off"), (False, "Push alerts NOT sent"),
                                 ({"phones": 0, "sent": 0, "failed": 0, "removed": 0}, "no phone watches")):
            _, text = self._run(self.jobs, pushed=pushed)
            self.assertIn(expected, text)

    def test_missing_company_ids_are_reported_not_raised(self):
        _, text = self._run(self.jobs, company_ids=[])
        self.send_push.assert_not_called()
        self.assertIn("company ids missing", text)


if __name__ == "__main__":
    unittest.main()

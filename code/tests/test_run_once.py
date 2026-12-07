# Tests for run_once.py, with the settings, database and company checks all faked.
import io
import unittest
from unittest.mock import patch

import run_once
from watcher.models import Job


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
                patch.object(run_once, "create_repository"), \
                patch.object(run_once, "run_all", return_value=summary), \
                patch.object(run_once, "load_email_settings", return_value=None), \
                patch.object(run_once.logging, "basicConfig"), \
                patch("sys.stdout", stdout):
            run_once.main()

        stdout.flush()
        text = raw.getvalue().decode("utf-8")
        self.assertIn("Karnātaka", text)
        self.assertIn("NEW: Company A - Analyst", text)
        self.assertIn("Posts: 4", text)


class AlertEmailTests(unittest.TestCase):
    """run_once sends one digest after the run, only when there are new jobs. Nothing real is sent."""

    def _run(self, new_jobs, sent=True, pushed=None, company_ids=None):
        if company_ids is None:
            company_ids = [f"c{i}" for i in range(len(new_jobs))]
        summary = {"checked": 1, "failed": 0, "new_jobs": new_jobs, "new_job_company_ids": company_ids}
        settings = {"api_key": "k", "to": ["me@x.test"], "from": "a@x.test"}
        raw = io.BytesIO()
        out = io.TextIOWrapper(raw, encoding="utf-8")
        with patch.object(run_once, "load_settings", return_value=("https://x.test", "k", 2)), \
                patch.object(run_once, "load_ats_filters", return_value=(set(), set())), \
                patch.object(run_once, "create_repository", return_value="REPO"), \
                patch.object(run_once, "run_all", return_value=summary), \
                patch.object(run_once, "load_email_settings", return_value=settings), \
                patch.object(run_once, "send_digest", return_value=sent) as send, \
                patch.object(run_once, "load_push_settings", return_value={"access_token": None}), \
                patch.object(run_once, "send_push", return_value=pushed) as send_push, \
                patch.object(run_once.logging, "basicConfig"), \
                patch("sys.stdout", out):
            run_once.main()
        out.flush()
        self.send_push = send_push
        return send, raw.getvalue().decode("utf-8")

    def test_new_jobs_are_emailed_once(self):
        jobs = [("Company A", Job(external_id="1", title="Engineer", location="Pune", url="https://x.test/1"))]
        send, text = self._run(jobs)
        send.assert_called_once()
        self.assertEqual(send.call_args.args[0], jobs)
        self.assertIn("Alert email sent", text)

    def test_no_new_jobs_sends_nothing(self):
        send, text = self._run([])
        send.assert_not_called()
        self.assertNotIn("Alert email", text)

    def test_failed_send_is_reported_not_raised(self):
        jobs = [("Company A", Job(external_id="1", title="Engineer", location="Pune", url="https://x.test/1"))]
        _, text = self._run(jobs, sent=False)
        self.assertIn("Alert email NOT sent", text)

    def test_alerts_off_is_reported(self):
        jobs = [("Company A", Job(external_id="1", title="Engineer", location="Pune", url="https://x.test/1"))]
        _, text = self._run(jobs, sent=None)
        self.assertIn("email alerts are off", text)


class PushAlertTests(unittest.TestCase):
    """run_once sends push alerts after the email, with the company id of each new job. Nothing real is sent."""

    _run = AlertEmailTests._run  # same faked run (also fakes the push)
    jobs = [("Company A", Job(external_id="1", title="Engineer", location="Pune", url="https://x.test/1"))]

    def test_push_gets_company_ids_and_repo_even_when_email_failed(self):
        _, text = self._run(self.jobs, sent=False, pushed={"phones": 2, "sent": 2, "failed": 0, "removed": 1})
        self.send_push.assert_called_once()
        alerts, repo, settings = self.send_push.call_args.args
        self.assertEqual(alerts, [("c0", "Company A", self.jobs[0][1])])
        self.assertEqual(repo, "REPO")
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

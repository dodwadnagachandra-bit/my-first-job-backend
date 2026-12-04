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
                patch.object(run_once.logging, "basicConfig"), \
                patch("sys.stdout", stdout):
            run_once.main()

        stdout.flush()
        text = raw.getvalue().decode("utf-8")
        self.assertIn("Karnātaka", text)
        self.assertIn("NEW: Company A - Analyst", text)
        self.assertIn("Posts: 4", text)


if __name__ == "__main__":
    unittest.main()

import os
import unittest
from dataclasses import replace
from unittest.mock import patch
from datetime import datetime, timezone

from watcher.checker import check_company, run_all
from watcher.models import Job


def make_job(job_id):
    return Job(external_id=job_id, title=f"Job {job_id}", location="Bengaluru", url=f"https://x.test/{job_id}")


class FakeRepository:
    """In-memory stand-in for the database, same methods as SupabaseRepository."""

    def __init__(self, companies):
        self.companies = companies
        self.jobs = {}  # (company_id, external_id) -> is_open
        self.notices = {}  # (company_id, external_id) -> (details, last_date), government companies only
        self.waiting = set()  # (company_id, external_id) saved with alert_ids = alert still to send

    def get_active_companies(self):
        return [c for c in self.companies if c.get("active", True)]

    def get_open_job_ids(self, company_id):
        return {ext for (cid, ext), is_open in self.jobs.items() if cid == company_id and is_open}

    def get_notices(self, company_id):
        return {ext: dict(zip(("details", "last_date"), self.notices[cid, ext]), is_open=is_open)
                for (cid, ext), is_open in self.jobs.items() if cid == company_id}

    def save_jobs(self, company_id, jobs, with_details=False, alert_ids=()):
        for job in jobs:
            self.jobs[(company_id, job.external_id)] = True
            if job.external_id in alert_ids:
                self.waiting.add((company_id, job.external_id))
            if with_details:
                self.notices[(company_id, job.external_id)] = (job.details, job.last_date)

    def mark_closed(self, company_id, external_ids):
        for ext in external_ids:
            self.jobs[(company_id, ext)] = False

    def mark_checked(self, company_id):
        for c in self.companies:
            if c["id"] == company_id:
                c["last_checked_at"] = "now"


def make_company(cid="c1", name="Company A"):
    return {"id": cid, "name": name, "ats_type": "greenhouse", "ats_slug": cid, "last_checked_at": None}


class CheckerTests(unittest.TestCase):
    def test_first_run_stores_without_notifying_then_new_job_notifies(self):
        company = make_company()
        repo = FakeRepository([company])

        first = check_company(company, repo, fetch=lambda t, s, f=None, c=None: [make_job("1"), make_job("2")])
        self.assertEqual(first.to_notify, [])
        self.assertEqual(repo.get_open_job_ids("c1"), {"1", "2"})
        self.assertEqual(company["last_checked_at"], "now")

        second = check_company(company, repo, fetch=lambda t, s, f=None, c=None: [make_job("1"), make_job("2"), make_job("3")])
        self.assertEqual([j.external_id for j in second.to_notify], ["3"])

    def test_closed_job_is_marked_closed(self):
        company = make_company()
        repo = FakeRepository([company])
        check_company(company, repo, fetch=lambda t, s, f=None, c=None: [make_job("1"), make_job("2")])
        check_company(company, repo, fetch=lambda t, s, f=None, c=None: [make_job("1")])
        self.assertEqual(repo.get_open_job_ids("c1"), {"1"})

    def test_empty_feed_changes_nothing(self):
        company = make_company()
        repo = FakeRepository([company])
        check_company(company, repo, fetch=lambda t, s, f=None, c=None: [make_job("1")])
        result = check_company(company, repo, fetch=lambda t, s, f=None, c=None: [])
        self.assertTrue(result.suspicious_empty)
        self.assertEqual(repo.get_open_job_ids("c1"), {"1"})

    def test_one_failing_company_does_not_stop_the_others(self):
        good, bad = make_company("good", "Good Co"), make_company("bad", "Bad Co")
        repo = FakeRepository([bad, good])

        def fetch(ats_type, slug, fetch_filter=None, cutoff=None):
            if slug == "bad":
                raise RuntimeError("feed down")
            return [make_job("1")]

        summary = run_all(repo, fetch=fetch)
        self.assertEqual(summary["failed"], 1)
        self.assertEqual(summary["checked"], 1)
        self.assertIsNone(bad["last_checked_at"])

    def test_new_jobs_keep_their_company_id_for_push_alerts(self):
        first, second = make_company("c1", "Company A"), make_company("c2", "Company B")
        repo = FakeRepository([first, second])
        run_all(repo, fetch=lambda *a, **k: [make_job("1")])  # first check: stored, not announced
        summary = run_all(repo, fetch=lambda *a, **k: [make_job("1"), make_job("2"), make_job("3")])
        self.assertEqual([name for name, _ in summary["new_jobs"]], ["Company A"] * 2 + ["Company B"] * 2)
        self.assertEqual(summary["new_job_company_ids"], ["c1", "c1", "c2", "c2"])

    def test_unverified_workday_jobs_never_alert_and_stored_ones_stay_open(self):
        company = dict(make_company(), ats_type="workday", ats_slug="acme/wd1/External")
        repo = FakeRepository([company])
        calls = []

        def fetch(ats_type, slug, fetch_filter=None, cutoff=None, known_ids=None):
            calls.append(set(known_ids))
            return feed

        feed = [make_job("1"), replace(make_job("9"), unverified=True)]
        check_company(company, repo, fetch=fetch)  # first check: stores job 1 only
        self.assertEqual(repo.get_open_job_ids("c1"), {"1"})

        feed = [replace(make_job("1"), unverified=True), replace(make_job("9"), unverified=True)]
        result = check_company(company, repo, fetch=fetch)  # e.g. Workday's job pages failed this run
        self.assertEqual(result.to_notify, [])
        self.assertEqual(result.closed_ids, set())
        self.assertEqual(repo.get_open_job_ids("c1"), {"1"})
        self.assertEqual(calls, [set(), {"1"}])  # Workday is told which jobs are already stored

        feed = [make_job("1"), make_job("9")]  # next run job 9's page was read and it is in India
        result = check_company(company, repo, fetch=fetch)
        self.assertEqual([j.external_id for j in result.to_notify], ["9"])

    def test_other_readers_are_called_with_four_arguments(self):
        company = make_company()
        repo = FakeRepository([company])
        result = check_company(company, repo, fetch=lambda t, s, f=None, c=None: [make_job("1")])
        self.assertTrue(result.is_baseline)


class WindowTests(unittest.TestCase):
    NOW = datetime(2026, 11, 29, 12, 0, tzinfo=timezone.utc)

    def dated(self, job_id, posted_at):
        return Job(external_id=job_id, title="T", location="L", url="u", posted_at=posted_at)

    def test_only_recent_jobs_are_stored_and_old_ones_age_out(self):
        company = make_company()
        repo = FakeRepository([company])
        recent = self.dated("1", "2026-11-29T00:00:00+00:00")
        old = self.dated("2", "2026-11-10T00:00:00+00:00")
        check_company(company, repo, fetch=lambda t, s, f=None, c=None: [recent, old], now=self.NOW)
        self.assertEqual(repo.get_open_job_ids("c1"), {"1"})

        later = datetime(2026, 12, 2, 12, 0, tzinfo=timezone.utc)
        result = check_company(company, repo, fetch=lambda t, s, f=None, c=None: [recent, old], now=later)
        self.assertFalse(result.suspicious_empty)
        self.assertEqual(result.closed_ids, {"1"})
        self.assertEqual(repo.get_open_job_ids("c1"), set())

    def test_old_job_that_newly_appears_does_not_trigger_an_alert(self):
        company = make_company()
        repo = FakeRepository([company])
        recent = self.dated("1", "2026-11-29T00:00:00+00:00")
        old = self.dated("2", "2026-11-10T00:00:00+00:00")
        check_company(company, repo, fetch=lambda t, s, f=None, c=None: [recent], now=self.NOW)
        result = check_company(company, repo, fetch=lambda t, s, f=None, c=None: [recent, old], now=self.NOW)
        self.assertEqual(result.to_notify, [])

    def test_truly_empty_feed_is_still_suspicious(self):
        company = make_company()
        repo = FakeRepository([company])
        check_company(company, repo, fetch=lambda t, s, f=None, c=None: [self.dated("1", "2026-11-29T00:00:00+00:00")], now=self.NOW)
        result = check_company(company, repo, fetch=lambda t, s, f=None, c=None: [], now=self.NOW)
        self.assertTrue(result.suspicious_empty)
        self.assertEqual(repo.get_open_job_ids("c1"), {"1"})


class AtsFilterTests(unittest.TestCase):
    def _repo(self):
        workday = dict(make_company("w", "Workday Co"), ats_type="workday")
        eightfold = dict(make_company("e", "Eightfold Co"), ats_type="eightfold")
        return FakeRepository([workday, eightfold]), workday, eightfold

    def test_only_ats_checks_just_those_systems(self):
        repo, workday, eightfold = self._repo()
        summary = run_all(repo, fetch=lambda *a, **k: [make_job("1")], only_ats={"workday"})
        self.assertEqual(summary["checked"], 1)
        self.assertIsNotNone(workday["last_checked_at"])
        self.assertIsNone(eightfold["last_checked_at"])

    def test_skip_ats_leaves_those_systems_out(self):
        repo, workday, eightfold = self._repo()
        summary = run_all(repo, fetch=lambda *a, **k: [make_job("1")], skip_ats={"workday"})
        self.assertEqual(summary["checked"], 1)
        self.assertIsNone(workday["last_checked_at"])
        self.assertIsNotNone(eightfold["last_checked_at"])


class ConfigTests(unittest.TestCase):
    def test_settings_default_to_two_days_and_can_be_overridden(self):
        from watcher import config
        base = {"SUPABASE_URL": "https://x.supabase.co", "SUPABASE_SECRET_KEY": "k"}
        with patch.object(config, "load_dotenv"), patch.dict(os.environ, base, clear=True):
            self.assertEqual(config.load_settings(), ("https://x.supabase.co", "k", 2))
        with patch.object(config, "load_dotenv"), patch.dict(os.environ, dict(base, MAX_AGE_DAYS="7"), clear=True):
            self.assertEqual(config.load_settings()[2], 7)

    def test_ats_filters_are_read_from_the_environment(self):
        from watcher import config
        with patch.dict(os.environ, {"ONLY_ATS": "Workday, lever", "SKIP_ATS": ""}, clear=True):
            self.assertEqual(config.load_ats_filters(), ({"workday", "lever"}, set()))

    def test_missing_keys_give_a_clear_error(self):
        from watcher import config
        with patch.object(config, "load_dotenv"), patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(RuntimeError):
                config.load_settings()


if __name__ == "__main__":
    unittest.main()

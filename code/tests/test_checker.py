import os
import unittest
from dataclasses import replace
from unittest.mock import patch
from datetime import datetime, timedelta, timezone

from watcher.checker import CATCH_UP_MAX_DAYS, check_company, run_all, window_days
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
        self.dates = {}  # (company_id, external_id) -> {posted_at, alert_queued_at}
        self.now = None  # set = the database's clock

    def get_active_companies(self):
        return [c for c in self.companies if c.get("active", True)]

    def get_open_job_ids(self, company_id):
        return {ext for (cid, ext), is_open in self.jobs.items() if cid == company_id and is_open}

    def get_open_jobs(self, company_id):
        return {ext: self.dates[company_id, ext] for ext in self.get_open_job_ids(company_id)}

    def get_notices(self, company_id):
        return {ext: dict(zip(("details", "last_date"), self.notices[cid, ext]), is_open=is_open)
                for (cid, ext), is_open in self.jobs.items() if cid == company_id}

    def save_jobs(self, company_id, jobs, with_details=False, alert_ids=()):
        for job in jobs:
            self.jobs[(company_id, job.external_id)] = True
            queued = self.dates.get((company_id, job.external_id), {}).get("alert_queued_at")
            if job.external_id in alert_ids:
                self.waiting.add((company_id, job.external_id))
                queued = self.now and self.now.isoformat()
            self.dates[company_id, job.external_id] = {"posted_at": job.posted_at, "alert_queued_at": queued}
            if with_details:
                self.notices[(company_id, job.external_id)] = (job.details, job.last_date)

    def mark_closed(self, company_id, external_ids):
        for ext in external_ids:
            self.jobs[(company_id, ext)] = False

    def mark_checked(self, company_id):
        for c in self.companies:
            if c["id"] == company_id:
                c["last_checked_at"] = self.now.isoformat() if self.now else "now"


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


class CatchUpTests(unittest.TestCase):
    """Jobs posted during an outage are still found afterwards, once, and stay open long enough to be seen."""
    START = datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)

    def setUp(self):
        self.company = make_company()
        self.repo = FakeRepository([self.company])
        self.cutoffs = []
        self.feed = {}  # job id -> days after START it was posted

    def check(self, day):
        """One check `day` days after START; returns the ids it announces."""
        now = self.repo.now = self.START + timedelta(days=day)

        def fetch(ats_type, slug, fetch_filter=None, cutoff=None, *rest):
            self.cutoffs.append((cutoff - self.START) / timedelta(days=1))
            return [replace(make_job(job_id), posted_at=(self.START + timedelta(days=posted)).isoformat())
                    for job_id, posted in self.feed.items() if posted <= day]

        result = check_company(self.company, self.repo, fetch=fetch, now=now)
        return sorted(job.external_id for job in result.to_notify)

    def test_jobs_posted_during_an_outage_are_announced_once(self):
        self.feed = {"old": -30, "aged": -1.5, "before": -0.2, "early": 0.5, "late": 4.5}
        self.check(0)  # first check: stored without alert
        self.check(0.01)
        with self.assertLogs("watcher", "INFO") as logs:
            self.assertEqual(self.check(5), ["early", "late"])  # "early" is 4.5 days old by now
        self.assertIn("last 6.5 days", logs.output[0])
        for day in (5.01, 5.5, 6, 6.9):
            self.assertEqual(self.check(day), [])

    def test_a_caught_up_job_stays_open_two_days_then_ages_out_for_good(self):
        self.feed = {"early": 0.5}
        self.check(0)
        with self.assertLogs("watcher", "INFO"):
            self.check(5)
        self.check(5.01)
        self.assertEqual(self.repo.get_open_job_ids("c1"), {"early"})
        self.assertAlmostEqual(self.cutoffs[-1], 0.5)  # readers that stop early must still reach it
        self.check(6.9)
        self.assertEqual(self.repo.get_open_job_ids("c1"), {"early"})
        self.check(7.1)
        self.assertEqual(self.repo.get_open_job_ids("c1"), set())
        with self.assertLogs("watcher", "INFO"):
            self.assertEqual(self.check(12), [])  # also not after a second outage

    def test_a_job_with_only_a_us_date_posted_just_after_the_last_good_check_is_not_missed(self):
        # Last good check: 11 Dec 05:00 UTC = 10 Dec 21:00 in California. A job posted there an hour later says only
        # "10 Dec", read as midnight UTC: 29 hours before that check. "aged" was just closed because of its age.
        last_check = 17 / 24
        self.feed = {"aged": last_check - 2.05}
        self.check(0)
        self.check(last_check - 0.01)
        self.check(last_check)
        self.assertEqual(self.repo.get_open_job_ids("c1"), set())
        self.feed["us"] = -0.5
        with self.assertLogs("watcher", "INFO"):
            self.assertEqual(self.check(5), ["us"])
        self.assertEqual(self.check(5.01), [])

    def test_a_caught_up_job_that_is_filled_closes_at_once(self):
        self.feed = {"early": 0.5, "other": 4.9}
        self.check(0)
        with self.assertLogs("watcher", "INFO"):
            self.check(5)
        del self.feed["early"]
        self.check(5.01)
        self.assertEqual(self.repo.get_open_job_ids("c1"), {"other"})

    def test_no_job_is_ever_announced_twice_whatever_the_gaps(self):
        # One job every 0.3 days; gaps from minutes to weeks between the checks.
        self.feed = {f"{n:03}": n * 0.3 for n in range(-20, 200)}
        announced, day = [], 0.0
        self.check(day)
        with self.assertLogs("watcher", "INFO"):
            for gap in (0.01, 0.9, 1.1, 0.01, 2.0, 0.5, 2.9, 0.01, 1.0, 5.0, 0.01, 0.2, 3.0, 13.0, 0.01, 1.9, 2.1):
                day += gap
                announced += self.check(day)
        self.assertEqual(len(announced), len(set(announced)))
        # and none is missed: every job posted after the first check and before the last one
        self.assertEqual(sorted(announced), [job_id for job_id, posted in self.feed.items() if 0 < posted <= day])

    def test_ordinary_aging_is_as_before(self):
        self.feed = {"1": -0.5}
        self.check(0)
        self.check(0.5)
        self.check(1.4)
        self.assertEqual(self.repo.get_open_job_ids("c1"), {"1"})
        self.check(1.6)
        self.assertEqual(self.repo.get_open_job_ids("c1"), set())

    def test_window(self):
        def days(last, ats_type="greenhouse", max_age=2):
            last = last if last is None or isinstance(last, str) else (self.START - timedelta(days=last)).isoformat()
            return window_days({"ats_type": ats_type, "last_checked_at": last}, max_age, self.START)

        self.assertEqual(days(None), 2)  # first check
        self.assertEqual(days("not a date"), 2)
        self.assertEqual(days(0.01), 2)
        self.assertEqual(days(0.5), 2)
        self.assertEqual(days(-1), 2)  # a clock that is wrong
        self.assertAlmostEqual(days(3), 4.5)
        self.assertAlmostEqual(days(3, max_age=1), 3.75)  # the margin stays below max_age
        self.assertEqual(days(100), CATCH_UP_MAX_DAYS)
        self.assertEqual(days(100, max_age=30), 30)
        self.assertEqual((days(5, "workday"), days(5, "psu")), (2, 2))  # shared with the Edge checkers

    def test_workday_keeps_its_own_window(self):
        self.company["ats_type"] = "workday"
        self.feed = {"early": 0.5}
        self.check(0)
        self.assertEqual(self.check(5), [])
        self.assertEqual(self.cutoffs[-1], 3)


class CompanyFilterTests(unittest.TestCase):
    def run_names(self, **filters):
        rows = [("Visa", "workday"), ("BHEL", "psu"), ("Merck KGaA", "phenom"), ("AMD", "jibe"), ("RTX", "phenom")]
        companies = [dict(make_company(name, name), ats_type=ats_type) for name, ats_type in rows]
        order = []
        with patch("watcher.psu.mark_tried"), patch("watcher.psu._last_tried", return_value={}), \
                patch("watcher.psu.complete"):
            run_all(FakeRepository(companies), fetch=lambda ats, slug, *a: order.append(slug) or [make_job("1")],
                    **filters)
        return order

    def test_also_companies_are_added_and_come_first(self):
        self.assertEqual(self.run_names(only_ats={"workday", "psu"}, also_companies=["rtx", " MERCK kgaa"]),
                         ["Merck KGaA", "RTX", "Visa", "BHEL"])

    def test_skip_companies_are_left_out_also_when_named_twice(self):
        self.assertEqual(self.run_names(skip_ats={"workday", "psu"}, skip_companies=["Merck KGaA"]), ["AMD", "RTX"])
        self.assertEqual(self.run_names(only_ats={"jibe"}, also_companies=["RTX"], skip_companies=["RTX"]), ["AMD"])

    def test_a_government_company_in_the_list_keeps_its_place_and_time_budget(self):
        self.assertEqual(self.run_names(only_ats={"workday"}, also_companies=["BHEL"]), ["Visa", "BHEL"])

    def test_an_unknown_name_gives_one_log_line_and_the_run_goes_on(self):
        with self.assertLogs("watcher", "WARNING") as logs:
            self.assertEqual(self.run_names(only_ats={"jibe"}, also_companies=["Merk"], skip_companies=["Tata AIG"]),
                             ["AMD"])
        self.assertEqual(len(logs.output), 2)
        self.assertIn("ALSO_COMPANIES: no active company is called 'Merk'", logs.output[0])
        self.assertIn("SKIP_COMPANIES: no active company is called 'Tata AIG'", logs.output[1])

    def test_without_the_settings_nothing_changes(self):
        self.assertEqual(self.run_names(), ["Visa", "Merck KGaA", "AMD", "RTX", "BHEL"])
        self.assertEqual(self.run_names(also_companies=[], skip_companies=[]), self.run_names())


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

    def test_company_filters_are_read_from_the_environment(self):
        from watcher import config
        with patch.dict(os.environ, {"ALSO_COMPANIES": " Merck KGaA,Tata AIG,, RTX,RTX "}, clear=True):
            self.assertEqual(config.load_company_filters(), (["Merck KGaA", "Tata AIG", "RTX"], []))
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(config.load_company_filters(), ([], []))

    def test_missing_keys_give_a_clear_error(self):
        from watcher import config
        with patch.object(config, "load_dotenv"), patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(RuntimeError):
                config.load_settings()


if __name__ == "__main__":
    unittest.main()

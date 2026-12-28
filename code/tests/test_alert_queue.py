# Tests for the shared alert queue (jobs.notified_at, database/migration_step14_workday_edge.sql) and for the PC
# being only the backup for Workday companies the Supabase Edge checker already checked. All offline.
import os
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from tests.test_checker import FakeRepository, make_company, make_job
from watcher import config
from watcher.checker import check_company, checked_by_edge_recently, run_all
from watcher.models import Job
from watcher.repository import ALERT_MAX_AGE_HOURS, SupabaseRepository

NOW = datetime(2026, 12, 7, 12, 0, tzinfo=timezone.utc)


def minutes_ago(minutes):
    return (NOW - timedelta(minutes=minutes)).isoformat()


class SaveWithQueueTests(unittest.TestCase):
    def _upserts(self, claims, jobs, alert_ids):
        client = MagicMock()
        repo = SupabaseRepository(client)
        repo.alert_claims = claims
        repo.save_jobs("c", jobs, alert_ids=alert_ids)
        return [call.args[0] for call in client.table.return_value.upsert.call_args_list]

    def test_jobs_to_announce_wait_in_the_queue_the_others_count_as_announced(self):
        upserts = self._upserts(True, [make_job("1"), make_job("2"), make_job("3")], {"2"})
        self.assertEqual([[row["external_id"] for row in rows] for rows in upserts], [["1", "3"], ["2"]])
        self.assertTrue(all("notified_at" not in row for row in upserts[0]))  # column default now() / unchanged
        self.assertIsNone(upserts[1][0]["notified_at"])
        self.assertIn("notified_at", upserts[1][0])

    def test_only_waiting_jobs_need_one_request(self):
        upserts = self._upserts(True, [make_job("1")], {"1"})
        self.assertEqual(len(upserts), 1)
        self.assertIsNone(upserts[0][0]["notified_at"])

    def test_without_the_queue_rows_are_saved_as_before(self):
        upserts = self._upserts(False, [make_job("1"), make_job("2")], {"2"})
        self.assertEqual(len(upserts), 1)
        self.assertTrue(all("notified_at" not in row for row in upserts[0]))


class OpenJobsTests(unittest.TestCase):
    def test_open_jobs_come_with_their_dates(self):
        for claims, columns in ((True, "external_id,posted_at,alert_queued_at"), (False, "external_id,posted_at")):
            client = MagicMock()
            query = client.table.return_value.select.return_value.eq.return_value.eq.return_value.order.return_value
            query.range.return_value.execute.return_value = SimpleNamespace(
                data=[dict({"external_id": "1", "posted_at": None}, **({"alert_queued_at": "q"} if claims else {}))])
            repo = SupabaseRepository(client)
            repo.alert_claims = claims
            self.assertEqual(repo.get_open_jobs("c"),
                             {"1": {"posted_at": None, "alert_queued_at": "q" if claims else None}})
            client.table.return_value.select.assert_called_once_with(columns)


class ClaimTests(unittest.TestCase):
    def test_claimed_rows_become_company_id_name_and_job(self):
        client = MagicMock()
        client.rpc.return_value.execute.return_value = SimpleNamespace(data=[
            {"company_id": "w1", "company_name": "Visa", "external_id": "/job/Pune/A_1", "title": "Analyst",
             "location": None, "apply_url": "https://wd.test/1", "posted_at": "2026-12-07T00:00:00+00:00",
             "details": None, "last_date": None}])
        claimed = SupabaseRepository(client).claim_job_alerts()
        # one JSON array (migration step 18), so no row limit can cut off claimed jobs
        client.rpc.assert_called_once_with("claim_job_alerts_json", {"p_max_age_hours": ALERT_MAX_AGE_HOURS})
        self.assertEqual(claimed, [("w1", "Visa", Job(external_id="/job/Pune/A_1", title="Analyst", location="",
                                                      url="https://wd.test/1", posted_at="2026-12-07T00:00:00+00:00"))])

    def test_nothing_waiting(self):
        client = MagicMock()
        client.rpc.return_value.execute.return_value = SimpleNamespace(data=[])
        self.assertEqual(SupabaseRepository(client).claim_job_alerts(), [])

    def test_falls_back_to_the_old_function_before_migration_18(self):
        client = MagicMock()
        row = {"company_id": "w1", "company_name": "Visa", "external_id": "1", "title": "Analyst"}
        old = MagicMock()
        old.execute.return_value = SimpleNamespace(data=[row])
        new = MagicMock()
        new.execute.side_effect = RuntimeError("PGRST202 Could not find the function claim_job_alerts_json")
        client.rpc.side_effect = lambda name, args: new if name == "claim_job_alerts_json" else old
        with self.assertLogs("watcher", "WARNING") as logs:
            claimed = SupabaseRepository(client).claim_job_alerts()
        self.assertEqual([(c, n, j.external_id) for c, n, j in claimed], [("w1", "Visa", "1")])
        self.assertEqual([call.args[0] for call in client.rpc.call_args_list],
                         ["claim_job_alerts_json", "claim_job_alerts"])
        self.assertIn("migration_step18", logs.output[0])
        # a strange answer (not a list) also uses the old function; nothing claimed is handed out twice
        new.execute.side_effect = None
        new.execute.return_value = SimpleNamespace(data=None)
        old.execute.return_value = SimpleNamespace(data=None)
        with self.assertLogs("watcher", "WARNING"):
            self.assertEqual(SupabaseRepository(client).claim_job_alerts(), [])

    def test_queue_check_finds_the_column_or_falls_back(self):
        client = MagicMock()
        repo = SupabaseRepository(client)
        self.assertFalse(repo.alert_claims)  # off until checked
        self.assertTrue(repo.check_alert_claims())
        client.table.return_value.select.assert_called_with("notified_at")
        client.table.return_value.select.return_value.limit.return_value.execute.side_effect = \
            RuntimeError("column jobs.notified_at does not exist")
        with self.assertLogs("watcher", "WARNING") as logs:
            self.assertFalse(repo.check_alert_claims())
        self.assertIn("migration_step14", logs.output[0])
        self.assertFalse(repo.alert_claims)


class CheckerAlertIdsTests(unittest.TestCase):
    def test_first_check_waits_for_no_alert_then_new_jobs_wait(self):
        company = make_company()
        repo = FakeRepository([company])
        check_company(company, repo, fetch=lambda t, s, f=None, c=None: [make_job("1")])
        self.assertEqual(repo.waiting, set())
        check_company(company, repo, fetch=lambda t, s, f=None, c=None: [make_job("1"), make_job("2")])
        self.assertEqual(repo.waiting, {("c1", "2")})

    def test_unverified_jobs_never_wait(self):
        company = dict(make_company(), ats_type="workday", last_checked_at="2026-12-01")
        repo = FakeRepository([company])
        check_company(company, repo, fetch=lambda t, s, f=None, c=None, k=None: [replace(make_job("9"), unverified=True)])
        self.assertEqual(repo.waiting, set())


class BackupSkipTests(unittest.TestCase):
    def _company(self, cid, ats_type="workday", edge_checked_at=None):
        return dict(make_company(cid, f"Co {cid}"), ats_type=ats_type, edge_checked_at=edge_checked_at)

    def test_rule(self):
        cases = [
            (self._company("w", edge_checked_at=minutes_ago(10)), 45, True),
            (self._company("w", edge_checked_at=minutes_ago(50)), 45, False),  # Edge stopped: the PC takes over
            (self._company("w"), 45, False),  # never checked by the Edge (or migration not applied)
            (self._company("w", edge_checked_at="not a date"), 45, False),
            (self._company("w", edge_checked_at=minutes_ago(10)), 0, False),  # 0 = switched off
            (self._company("g", "greenhouse", edge_checked_at=minutes_ago(1)), 45, False),  # only Workday + PSU
            (self._company("p", "psu", edge_checked_at=minutes_ago(10)), 45, True),  # the PSU Edge checker (step 17)
            (self._company("p", "psu", edge_checked_at=minutes_ago(46)), 45, False),
            (self._company("p", "psu"), 45, False),  # BEL: the Edge never checks it fully
            (self._company("w", edge_checked_at="2026-12-07T11:55:00.12345+00:00"), 45, True),  # Supabase format
        ]
        for company, minutes, expected in cases:
            with self.subTest(company=company, minutes=minutes):
                self.assertEqual(checked_by_edge_recently(company, minutes, NOW), expected)

    def test_run_all_skips_recent_workday_companies_and_counts_them(self):
        fresh = self._company("fresh", edge_checked_at=minutes_ago(5))
        stale = self._company("stale", edge_checked_at=minutes_ago(120))
        other = self._company("g", "greenhouse")
        repo = FakeRepository([fresh, stale, other])
        checked = []

        def fetch(ats_type, slug, fetch_filter=None, cutoff=None, known_ids=None):
            checked.append(slug)
            return [make_job("1")]

        with self.assertLogs("watcher", "INFO"):
            summary = run_all(repo, fetch=fetch, now=NOW, backup_minutes=45)
        self.assertEqual(checked, ["stale", "g"])
        self.assertEqual(summary["skipped_recent"], 1)
        self.assertEqual(summary["skipped_recent_psu"], 0)
        self.assertIsNone(fresh["last_checked_at"])

    def test_skip_is_decided_once_per_company(self):
        # A company right at the 45-minute edge must not be counted as skipped and still be checked: the rule is
        # asked once per company (here it would change its answer on a second question).
        edge = self._company("edge", edge_checked_at=minutes_ago(45))
        repo = FakeRepository([edge])
        checked = []
        answers = iter([True, False])
        with patch("watcher.checker.checked_by_edge_recently", side_effect=lambda *a, **k: next(answers)) as rule, \
                self.assertLogs("watcher", "INFO"):
            summary = run_all(repo, fetch=lambda *a, **k: checked.append(a[1]) or [], backup_minutes=45)
        self.assertEqual(rule.call_count, 1)
        self.assertEqual((summary["skipped_recent"], checked), (1, []))

    def test_run_all_skips_recent_psu_companies_and_counts_them_apart(self):
        fresh_psu = self._company("fresh-psu", "psu", edge_checked_at=minutes_ago(5))
        bel = self._company("bel", "psu")  # the Edge cannot read BEL, so it never gets edge_checked_at
        fresh_wd = self._company("fresh-wd", edge_checked_at=minutes_ago(5))
        repo = FakeRepository([fresh_psu, bel, fresh_wd])
        checked = []

        def fetch(ats_type, slug, fetch_filter=None, cutoff=None, known_ids=None):
            checked.append(slug)
            return []

        # no file writes: psu.mark_tried / _last_tried remember tries in downloads/psu on the PC
        with self.assertLogs("watcher", "INFO") as logs, patch("watcher.psu.mark_tried"), \
                patch("watcher.psu._last_tried", return_value={}):
            summary = run_all(repo, fetch=fetch, now=NOW, backup_minutes=45, psu_backup_minutes=120)
        self.assertEqual(checked, ["bel"])
        self.assertEqual((summary["skipped_recent"], summary["skipped_recent_psu"]), (1, 1))
        self.assertIsNone(fresh_psu["last_checked_at"])
        self.assertTrue(any("1 Workday and 1 government" in line for line in logs.output))

    def test_government_companies_have_their_own_backup_time(self):
        # psu-checker comes round about once an hour, so 90 minutes is no reason for the PC to step in yet
        psu_90 = self._company("psu-90", "psu", edge_checked_at=minutes_ago(90))
        psu_130 = self._company("psu-130", "psu", edge_checked_at=minutes_ago(130))
        workday_90 = self._company("wd-90", edge_checked_at=minutes_ago(90))
        checked = []
        with self.assertLogs("watcher", "INFO"), patch("watcher.psu.mark_tried"), \
                patch("watcher.psu._last_tried", return_value={}):
            summary = run_all(FakeRepository([psu_90, psu_130, workday_90]), now=NOW, backup_minutes=45, psu_backup_minutes=120,
                              fetch=lambda ats, slug, *rest: checked.append(slug) or [])
        self.assertEqual(sorted(checked), ["psu-130", "wd-90"])
        self.assertEqual((summary["skipped_recent"], summary["skipped_recent_psu"]), (0, 1))

    def test_a_site_only_supabase_can_read_is_left_out_without_a_failure(self):
        railtel = dict(self._company("railtel", "psu"), psu_runner="edge")
        pc_only = dict(self._company("pc-only", "psu"), psu_runner="pc")
        checked = []
        with patch("watcher.psu.mark_tried"), patch("watcher.psu._last_tried", return_value={}):
            summary = run_all(FakeRepository([railtel, pc_only]), now=NOW, psu_backup_minutes=0,
                              fetch=lambda ats, slug, *rest: checked.append(slug) or [])
        self.assertEqual(checked, ["pc-only"])
        self.assertEqual((summary["edge_only"], summary["failed"], summary["checked"]), (1, 0, 1))

    def test_default_run_skips_nothing(self):
        repo = FakeRepository([self._company("w", edge_checked_at=minutes_ago(1))])
        summary = run_all(repo, fetch=lambda *a, **k: [make_job("1")], now=NOW)
        self.assertEqual((summary["checked"], summary["skipped_recent"]), (1, 0))


class BackupSettingTests(unittest.TestCase):
    def _load(self, value=None):
        env = {} if value is None else {"WORKDAY_BACKUP_MINUTES": value}
        with patch.object(config, "load_dotenv"), patch.dict(os.environ, env, clear=True):
            return config.load_workday_backup_minutes()

    def test_default_override_off_and_bad_values(self):
        self.assertEqual(self._load(), 45)
        self.assertEqual(self._load(" 60 "), 60)
        self.assertEqual(self._load("0"), 0)
        self.assertEqual(self._load("-5"), 0)
        with self.assertLogs("watcher", "WARNING"):
            self.assertEqual(self._load("soon"), 45)

    def test_government_companies_have_their_own_setting(self):
        for value, expected in ((None, 120), ("90", 90), ("0", 0), ("-1", 0)):
            env = {"WORKDAY_BACKUP_MINUTES": "45", **({} if value is None else {"PSU_BACKUP_MINUTES": value})}
            with patch.object(config, "load_dotenv"), patch.dict(os.environ, env, clear=True):
                self.assertEqual((config.load_psu_backup_minutes(), config.load_workday_backup_minutes()), (expected, 45))


if __name__ == "__main__":
    unittest.main()

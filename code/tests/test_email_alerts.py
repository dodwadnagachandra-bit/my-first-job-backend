# Tests for the per-user alert emails (watcher/email_alerts.py) and their repository calls
# (database/migration_step18_user_emails.sql). Offline: the database, the HTTP post and sleep are faked.
# The database rules themselves (cooldown, daily cap, opt-out) are tested on PGlite in
# supabase/functions/tests/user_emails_sql_test.ts.
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock

from tests.test_notifier import FakePost, FakeResponse
from watcher import email_alerts, notifier
from watcher.models import Job
from watcher.repository import ALERT_MAX_AGE_HOURS, MAX_JOBS_PER_EMAIL, QUEUE_BATCH_SIZE, SupabaseRepository

SETTINGS = {"api_key": "re_SECRET", "from": "My First Job <onboarding@resend.dev>", "cooldown_minutes": 60,
            "daily_limit": 90}
U1 = "11111111-aaaa-4aaa-8aaa-111111111111"
U2 = "22222222-bbbb-4bbb-8bbb-222222222222"


def job(number, title="Engineer"):
    return Job(external_id=str(number), title=title, location="Pune", url=f"https://x.test/{number}")


class FakeEmailRepo:
    """Stands in for SupabaseRepository: who watches what, and the three email-queue calls."""

    def __init__(self, watchers=None, keywords=None, batches=None, keyword_error=None, watcher_error=None,
                 claim_error=None, finish_error=None):
        self.watchers, self.keywords, self.batches = watchers or {}, keywords or {}, batches or []
        self.keyword_error, self.watcher_error = keyword_error, watcher_error
        self.claim_error, self.finish_error = claim_error, finish_error
        self.queued, self.claims, self.finished = [], [], []

    def get_keyword_watchers(self):
        if self.keyword_error:
            raise self.keyword_error
        return self.keywords

    def get_company_watchers(self, company_ids):
        if self.watcher_error:
            raise self.watcher_error
        return {cid: users for cid, users in self.watchers.items() if cid in company_ids}

    def queue_email_alerts(self, items):
        self.queued.append(list(items))
        return len(items)

    def claim_email_batches(self, cooldown_minutes, daily_limit, max_emails):
        self.claims.append((cooldown_minutes, daily_limit, max_emails))
        if self.claim_error:
            raise self.claim_error
        return self.batches

    def finish_email_batch(self, batch_id, outcome):
        self.finished.append((batch_id, outcome))
        if self.finish_error:
            raise self.finish_error
        return True


class QueueTests(unittest.TestCase):
    def test_same_rule_as_push_company_or_role_each_pair_once(self):
        alerts = [("c1", "Acme", job(1, "SDE-1 Backend")), ("c2", "Beta", job(2, "HR Executive")),
                  ("c1", "Acme", job(3, "Sales Lead"))]
        repo = FakeEmailRepo(watchers={"c1": {U1}}, keywords={U1: ["SDE"], U2: ["HR", "SDE"]})
        self.assertEqual(email_alerts.queue_emails(alerts, repo, SETTINGS), 4)
        self.assertEqual(repo.queued, [[
            {"user_id": U1, "company_id": "c1", "external_id": "1"},  # company AND role: once
            {"user_id": U2, "company_id": "c1", "external_id": "1"},  # role SDE
            {"user_id": U2, "company_id": "c2", "external_id": "2"},  # role HR
            {"user_id": U1, "company_id": "c1", "external_id": "3"},  # company only
        ]])

    def test_nobody_wants_the_jobs_no_database_call(self):
        repo = FakeEmailRepo(keywords={U1: ["VLSI"]})
        self.assertEqual(email_alerts.queue_emails([("c1", "Acme", job(1))], repo, SETTINGS), 0)
        self.assertEqual(repo.queued, [])

    def test_off_or_nothing_to_queue(self):
        repo = FakeEmailRepo(watchers={"c1": {U1}})
        self.assertIsNone(email_alerts.queue_emails([("c1", "Acme", job(1))], repo, None))
        self.assertIsNone(email_alerts.queue_emails([], repo, SETTINGS))
        self.assertEqual(repo.queued, [])

    def test_without_keywords_company_watchers_still_get_queued(self):
        repo = FakeEmailRepo(watchers={"c1": {U1}}, keyword_error=RuntimeError("no table user_keywords"))
        with self.assertLogs("watcher", "WARNING"):
            self.assertEqual(email_alerts.queue_emails([("c1", "Acme", job(1))], repo, SETTINGS), 1)

    def test_database_error_is_reported_not_raised(self):
        repo = FakeEmailRepo(watcher_error=RuntimeError("database down"))
        with self.assertLogs("watcher", "ERROR") as logs:
            self.assertIs(email_alerts.queue_emails([("c1", "Acme", job(1))], repo, SETTINGS), False)
        self.assertIn("migration_step18", logs.output[0])


def batch(batch_id, user_id, email, *jobs):
    return {"batch_id": batch_id, "user_id": user_id, "email": email, "jobs": [("Acme", j) for j in jobs]}


class SendTests(unittest.TestCase):
    def setUp(self):
        self.sleeps = []

    def send(self, repo, post, clock=None):
        times = iter(clock or [0] * 100)
        return email_alerts.send_due_emails(repo, SETTINGS, post=post, sleep=self.sleeps.append,
                                            clock=lambda: next(times))

    def test_each_due_user_gets_their_own_email_and_the_outcome_is_recorded(self):
        repo = FakeEmailRepo(batches=[batch("b1", U1, "one@x.test", job(1), job(2)), batch("b2", U2, "two@x.test", job(3))])
        # the second address is refused (test sender onboarding@resend.dev): failed, not retried, run goes on
        post = FakePost(FakeResponse(200), FakeResponse(403, "You can only send testing emails to your own "
                                                             "email address (owner@gmail.com)."))
        with self.assertLogs("watcher", "INFO") as logs:
            result = self.send(repo, post)
        self.assertEqual(result, {"emails": 2, "sent": 1, "failed": 1, "skipped": 0})
        self.assertEqual(repo.claims, [(60, 90, email_alerts.MAX_EMAILS_PER_RUN)])
        self.assertEqual(repo.finished, [("b1", "sent"), ("b2", "failed")])
        self.assertEqual([kwargs["json"]["to"] for _, kwargs in post.calls], [["one@x.test"], ["two@x.test"]])
        self.assertEqual(post.calls[0][1]["json"]["subject"], "2 new jobs for you: Acme")
        self.assertEqual([kwargs["headers"]["Idempotency-Key"] for _, kwargs in post.calls],
                         ["alert-email-b1", "alert-email-b2"])
        self.assertEqual(self.sleeps, [email_alerts.SEND_GAP_SECONDS])  # polite gap between emails only
        text = "\n".join(logs.output)
        self.assertIn("sent to user 1 ", text)
        self.assertIn("for user 2 NOT sent", text)
        for private in ("one@x.test", "two@x.test", "owner@gmail.com", U1[:8], U2[:8]):
            self.assertNotIn(private, text)  # GitHub logs are public

    def test_nothing_due(self):
        repo = FakeEmailRepo()
        self.assertEqual(self.send(repo, FakePost()), {"emails": 0, "sent": 0, "failed": 0, "skipped": 0})
        self.assertEqual(repo.finished, [])

    def test_off(self):
        repo = FakeEmailRepo()
        self.assertIsNone(email_alerts.send_due_emails(repo, None, post=FakePost()))
        self.assertEqual(repo.claims, [])

    def test_claim_error_is_reported_not_raised(self):
        repo = FakeEmailRepo(claim_error=RuntimeError("function claim_user_email_batches does not exist"))
        with self.assertLogs("watcher", "ERROR") as logs:
            self.assertIs(self.send(repo, FakePost()), False)
        self.assertIn("migration_step18", logs.output[0])

    def test_out_of_time_the_rest_go_back_untried(self):
        repo = FakeEmailRepo(batches=[batch("b1", U1, "one@x.test", job(1)), batch("b2", U2, "two@x.test", job(2)),
                                      batch("b3", U2, "three@x.test", job(3))])
        clock = [0, email_alerts.SEND_TIME_BUDGET_SECONDS + 1, email_alerts.SEND_TIME_BUDGET_SECONDS + 2]
        with self.assertLogs("watcher", "INFO"):
            result = self.send(repo, FakePost(FakeResponse(200)), clock=clock)
        self.assertEqual(result, {"emails": 3, "sent": 1, "failed": 0, "skipped": 2})
        self.assertEqual(repo.finished, [("b1", "sent"), ("b2", "skipped"), ("b3", "skipped")])

    def test_missing_address_fails_that_email_only(self):
        repo = FakeEmailRepo(batches=[batch("b1", U1, None, job(1)), batch("b2", U2, "two@x.test", job(2))])
        with self.assertLogs("watcher", "INFO"):
            result = self.send(repo, FakePost(FakeResponse(200)))
        self.assertEqual(repo.finished, [("b1", "failed"), ("b2", "sent")])
        self.assertEqual(result["sent"], 1)

    def test_jobs_held_back_for_the_next_email_are_logged(self):
        repo = FakeEmailRepo(batches=[dict(batch("b1", U1, "one@x.test", job(1)), jobs_left=5)])
        with self.assertLogs("watcher", "INFO") as logs:
            self.send(repo, FakePost(FakeResponse(200)))
        self.assertTrue(any("5 more job(s) wait for the next email" in line for line in logs.output))

    def test_recording_error_is_logged_and_the_others_still_go(self):
        repo = FakeEmailRepo(batches=[batch("b1", U1, "one@x.test", job(1)), batch("b2", U2, "two@x.test", job(2))],
                             finish_error=RuntimeError("timeout"))
        with self.assertLogs("watcher", "INFO") as logs:
            result = self.send(repo, FakePost(FakeResponse(200), FakeResponse(200)))
        self.assertEqual(result["sent"], 2)
        self.assertEqual(sum("Could not record" in line for line in logs.output), 2)


class RepositoryEmailTests(unittest.TestCase):
    def test_queue_sends_the_pairs_in_chunks_and_adds_up(self):
        client = MagicMock()
        client.rpc.return_value.execute.return_value = SimpleNamespace(data=3)
        items = [{"user_id": U1, "company_id": "c", "external_id": str(n)} for n in range(QUEUE_BATCH_SIZE + 1)]
        self.assertEqual(SupabaseRepository(client).queue_email_alerts(items), 6)
        self.assertEqual([c.args[0] for c in client.rpc.call_args_list], ["queue_email_alerts"] * 2)
        self.assertEqual(len(client.rpc.call_args_list[1].args[1]["p_items"]), 1)

    job_row = {"company_id": "c", "company_name": "Acme", "title": "Engineer", "location": None,
               "apply_url": "https://x.test/1", "posted_at": "2026-12-07T00:00:00+00:00", "details": "Posts: 4",
               "last_date": "2026-12-20"}

    def test_claim_reads_one_row_per_email_with_its_jobs(self):
        client = MagicMock()
        client.rpc.return_value.execute.return_value = SimpleNamespace(data=[
            {"batch_id": "b1", "user_id": U1, "email": "one@x.test", "jobs_left": 0,
             "jobs": [dict(self.job_row, external_id="1"), dict(self.job_row, external_id="2", company_name="Beta")]},
            {"batch_id": "b2", "user_id": U2, "email": "two@x.test", "jobs_left": 7,
             "jobs": [dict(self.job_row, external_id="1")]}])
        batches = SupabaseRepository(client).claim_email_batches(60, 90, 30)
        client.rpc.assert_called_once_with("claim_user_email_batches", {
            "p_cooldown_minutes": 60, "p_daily_cap": 90, "p_max_age_hours": ALERT_MAX_AGE_HOURS, "p_max_batches": 30,
            "p_max_jobs": MAX_JOBS_PER_EMAIL})
        self.assertEqual([(b["batch_id"], b["user_id"], b["email"], [(n, j.external_id) for n, j in b["jobs"]],
                           b["jobs_left"]) for b in batches],
                         [("b1", U1, "one@x.test", [("Acme", "1"), ("Beta", "2")], 0),
                          ("b2", U2, "two@x.test", [("Acme", "1")], 7)])
        first = batches[0]["jobs"][0][1]
        self.assertEqual((first.location, first.details, first.last_date, first.posted_at),
                         ("", "Posts: 4", "2026-12-20", "2026-12-07T00:00:00+00:00"))

    def test_each_batch_keeps_all_its_jobs(self):
        # The old one-row-per-job answer could be cut after 1000 rows; now a batch arrives whole.
        client = MagicMock()
        jobs = [dict(self.job_row, external_id=str(n)) for n in range(MAX_JOBS_PER_EMAIL)]
        client.rpc.return_value.execute.return_value = SimpleNamespace(data=[
            {"batch_id": f"b{u}", "user_id": f"u{u}", "email": f"{u}@x.test", "jobs": jobs, "jobs_left": 0}
            for u in range(30)])
        batches = SupabaseRepository(client).claim_email_batches(60, 90, 30)
        self.assertEqual(len(batches), 30)
        self.assertTrue(all(len(b["jobs"]) == MAX_JOBS_PER_EMAIL for b in batches))
        self.assertEqual(MAX_JOBS_PER_EMAIL, notifier.MAX_JOBS)  # one email shows them all, no "and N more"

    def test_claim_with_nothing_due(self):
        client = MagicMock()
        client.rpc.return_value.execute.return_value = SimpleNamespace(data=None)
        self.assertEqual(SupabaseRepository(client).claim_email_batches(60, 90, 30), [])

    def test_finish(self):
        client = MagicMock()
        client.rpc.return_value.execute.return_value = SimpleNamespace(data=True)
        self.assertTrue(SupabaseRepository(client).finish_email_batch("b1", "sent"))
        client.rpc.assert_called_once_with("finish_user_email_batch", {"p_batch_id": "b1", "p_outcome": "sent"})
        client.rpc.return_value.execute.return_value = SimpleNamespace(data=False)
        self.assertFalse(SupabaseRepository(client).finish_email_batch("b1", "failed"))


if __name__ == "__main__":
    unittest.main()

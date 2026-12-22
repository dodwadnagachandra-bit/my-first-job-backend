# Tests for the phone push alerts (watcher/push.py), the push settings and the repository queries.
# Offline: the HTTP post, sleep and database are faked.
import json
import os
import unittest
from unittest.mock import patch

import requests

from watcher import config, push
from watcher.models import Job
from watcher.repository import SupabaseRepository

TOKEN_A = "ExponentPushToken[aaaa]"
TOKEN_A2 = "ExponentPushToken[aaa2]"
TOKEN_B = "ExponentPushToken[bbbb]"


def job(number, title="Engineer", location="Pune", url=None, db_id=None):
    return Job(external_id=str(number), title=title, location=location,
               url=f"https://x.test/{number}" if url is None else url, db_id=db_id)


def uid(number):
    """A database id (UUID) for job number `number`."""
    return f"00000000-0000-4000-8000-{number:012d}"


class FakeResponse:
    def __init__(self, status_code, body=None, text="", headers=None):
        self.status_code = status_code
        self.body = body
        self.text = text
        self.headers = headers or {}

    def json(self):
        if self.body is None:
            raise ValueError("no JSON")
        return self.body


def ok_tickets(count):
    return FakeResponse(200, {"data": [{"status": "ok", "id": str(i)} for i in range(count)]})


class FakePost:
    """Answers each call with the next item (a FakeResponse, an exception, or a function of the batch)."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.calls = []

    def __call__(self, url, **kwargs):
        self.calls.append((url, kwargs))
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer(kwargs["json"]) if callable(answer) else answer


class FakeRepo:
    def __init__(self, watchers=None, tokens=None, fail=None, keywords=None, keyword_fail=None, job_ids=None,
                 ids_fail=None):
        self.watchers = watchers or {}
        self.tokens = tokens or []
        self.fail = fail
        self.keywords = keywords or {}
        self.keyword_fail = keyword_fail
        self.job_ids = job_ids or {}  # (company_id, external_id) -> jobs.id
        self.ids_fail = ids_fail
        self.id_lookups = []
        self.deleted = []

    def get_job_ids(self, pairs):
        pairs = list(pairs)
        self.id_lookups.append(pairs)
        if self.ids_fail:
            raise self.ids_fail
        return {pair: self.job_ids[pair] for pair in pairs if pair in self.job_ids}

    def get_keyword_watchers(self):
        if self.keyword_fail:
            raise self.keyword_fail
        return self.keywords

    def get_company_watchers(self, company_ids):
        if self.fail and "user_companies" in str(self.fail):
            raise self.fail
        return {cid: users for cid, users in self.watchers.items() if cid in company_ids}

    def get_push_tokens(self, user_ids):
        if self.fail:
            raise self.fail
        user_ids = set(user_ids)
        return [row for row in self.tokens if row["user_id"] in user_ids]

    def delete_push_tokens(self, tokens):
        self.deleted.extend(tokens)


class MessageTests(unittest.TestCase):
    def test_one_job_names_company_and_carries_its_id_not_the_link(self):
        message = push.build_message([("Salesforce", job(1, title="Graduate Engineer", db_id=uid(1)))])
        self.assertEqual(message["title"], "New job at Salesforce")
        self.assertEqual(message["body"], "Graduate Engineer (Pune)")
        # Tapping opens the app on this job; the link never goes into the data (old apps opened it at once).
        self.assertEqual(message["data"], {"jobIds": [uid(1)], "total": 1})

    def test_without_id_the_data_is_empty(self):
        # Old apps and new ones open the Jobs tab then; never the browser.
        self.assertEqual(push.build_message([("Acme", job(1))])["data"], {})
        self.assertEqual(push.build_message([("Acme", job(1, db_id="not-a-uuid"))])["data"], {})
        self.assertEqual(push.build_message([("Acme", job(1, db_id=uid(1) + "\n"))])["data"], {})

    def test_several_jobs_of_one_company(self):
        message = push.build_message([("Intel", job(1, title="A", db_id=uid(1))),
                                      ("Intel", job(2, title="B", db_id=uid(2)))])
        self.assertEqual(message["title"], "2 new jobs at Intel")
        self.assertEqual(message["body"], "A\nB")
        self.assertEqual(message["data"], {"jobIds": [uid(1), uid(2)], "total": 2})

    def test_ids_keep_the_order_skip_missing_and_repeated(self):
        jobs = [("A", job(1, db_id=uid(3))), ("B", job(2)), ("C", job(3, db_id=uid(1))), ("D", job(4, db_id=uid(3)))]
        self.assertEqual(push.build_message(jobs)["data"], {"jobIds": [uid(3), uid(1)], "total": 4})

    def test_ids_are_capped_and_the_payload_stays_small(self):
        # 120 jobs with the longest (non-ASCII) texts: at most MAX_JOB_IDS ids, the full count in "total",
        # and the whole notification far below Expo's 4096-byte limit.
        jobs = [("Société " + "é" * 300, job(i, title="Ingénieur " + "ü" * 500, db_id=uid(i))) for i in range(120)]
        message = push.build_message(jobs)
        self.assertEqual(message["data"]["jobIds"], [uid(i) for i in range(push.MAX_JOB_IDS)])
        self.assertEqual(message["data"]["total"], 120)
        self.assertNotIn("url", message["data"])
        size = len(json.dumps(message, ensure_ascii=False).encode("utf-8"))
        self.assertLessEqual(size, push.MAX_PAYLOAD_BYTES)

    def test_ids_are_dropped_from_the_end_if_the_payload_would_be_too_big(self):
        jobs = [("Intel", job(i, db_id=uid(i))) for i in range(10)]
        with patch.object(push, "MAX_PAYLOAD_BYTES", 250):
            message = push.build_message(jobs)
            data = message["data"]
            self.assertLessEqual(len(json.dumps(message, ensure_ascii=False).encode("utf-8")), 250)
        self.assertTrue(0 < len(data["jobIds"]) < 10)
        self.assertEqual(data["jobIds"], [uid(i) for i in range(len(data["jobIds"]))])
        with patch.object(push, "MAX_PAYLOAD_BYTES", 10):
            self.assertEqual(push.build_message(jobs)["data"], {})  # no room at all: plain Jobs-tab alert

    def test_many_jobs_of_several_companies_are_cut_to_a_few_lines(self):
        jobs = [("Intel", job(1, title="A")), ("Acme", job(2, title="B")), ("Acme", job(3, title="C")),
                ("Zeta", job(4, title="D")), ("Zeta", job(5, title="E"))]
        message = push.build_message(jobs)
        self.assertEqual(message["title"], "5 new jobs")
        self.assertEqual(message["body"], "A - Intel\nB - Acme\nC - Acme\n+2 more")

    def test_long_texts_are_shortened(self):
        message = push.build_message([("C" * 300, job(1, title="T" * 1000))])
        self.assertLessEqual(len(message["title"]), push.MAX_TITLE)
        self.assertLessEqual(len(message["body"]), push.MAX_BODY)
        self.assertTrue(message["body"].endswith("..."))

    def test_each_phone_gets_only_its_users_companies(self):
        alerts = [("c1", "Intel", job(1)), ("c2", "Acme", job(2))]
        watchers = {"c1": {"u1", "u2"}, "c2": {"u2"}}
        tokens = [{"token": TOKEN_A, "user_id": "u1"}, {"token": TOKEN_B, "user_id": "u2"},
                  {"token": TOKEN_B, "user_id": "u2"}, {"token": "ExponentPushToken[cccc]", "user_id": "u3"}]
        messages = push.build_messages(push.jobs_for_users(alerts, watchers), tokens)
        self.assertEqual([m["to"] for m in messages], [TOKEN_A, TOKEN_B])  # duplicate and non-watcher left out
        self.assertEqual(messages[0]["title"], "New job at Intel")
        self.assertEqual(messages[1]["title"], "2 new jobs")
        self.assertEqual(messages[0]["channelId"], "job-alerts")


class SendTests(unittest.TestCase):
    def setUp(self):
        self.sleeps = []

    def send(self, alerts, repo, post, settings=None):
        settings = {"access_token": None} if settings is None else settings
        return push.send_push(alerts, repo, settings, post=post, sleep=self.sleeps.append)

    def test_sends_one_batch_and_counts(self):
        repo = FakeRepo({"c1": {"u1"}}, [{"token": TOKEN_A, "user_id": "u1"}, {"token": TOKEN_A2, "user_id": "u1"}])
        post = FakePost(ok_tickets(2))
        result = self.send([("c1", "Intel", job(1))], repo, post)
        self.assertEqual(result, {"phones": 2, "sent": 2, "failed": 0, "removed": 0})
        url, kwargs = post.calls[0]
        self.assertEqual(url, push.EXPO_PUSH_URL)
        self.assertEqual([m["to"] for m in kwargs["json"]], [TOKEN_A, TOKEN_A2])
        self.assertNotIn("Authorization", kwargs["headers"])
        self.assertEqual(kwargs["timeout"], push.TIMEOUT_SECONDS)

    def test_access_token_is_sent_as_bearer(self):
        repo = FakeRepo({"c1": {"u1"}}, [{"token": TOKEN_A, "user_id": "u1"}])
        post = FakePost(ok_tickets(1))
        self.send([("c1", "Intel", job(1))], repo, post, settings={"access_token": "expo_tok"})
        self.assertEqual(post.calls[0][1]["headers"]["Authorization"], "Bearer expo_tok")

    def test_more_than_100_phones_are_split_into_batches(self):
        tokens = [{"token": f"ExponentPushToken[t{i:03d}]", "user_id": f"u{i}"} for i in range(250)]
        repo = FakeRepo({"c1": {row["user_id"] for row in tokens}}, tokens)
        post = FakePost(*[lambda batch: ok_tickets(len(batch))] * 3)
        result = self.send([("c1", "Intel", job(1))], repo, post)
        self.assertEqual([len(call[1]["json"]) for call in post.calls], [100, 100, 50])
        self.assertEqual(result["sent"], 250)

    def test_device_not_registered_token_is_deleted(self):
        repo = FakeRepo({"c1": {"u1", "u2"}}, [{"token": TOKEN_A, "user_id": "u1"}, {"token": TOKEN_B, "user_id": "u2"}])
        post = FakePost(FakeResponse(200, {"data": [
            {"status": "ok", "id": "1"},
            {"status": "error", "message": "not registered", "details": {"error": "DeviceNotRegistered"}},
        ]}))
        result = self.send([("c1", "Intel", job(1))], repo, post)
        self.assertEqual(result, {"phones": 2, "sent": 1, "failed": 1, "removed": 1})
        self.assertEqual(repo.deleted, [TOKEN_B])

    def test_other_ticket_errors_do_not_delete(self):
        repo = FakeRepo({"c1": {"u1"}}, [{"token": TOKEN_A, "user_id": "u1"}])
        post = FakePost(FakeResponse(200, {"data": [{"status": "error", "details": {"error": "MessageRateExceeded"}}]}))
        result = self.send([("c1", "Intel", job(1))], repo, post)
        self.assertEqual(result["failed"], 1)
        self.assertEqual(repo.deleted, [])

    def test_429_is_retried_with_capped_retry_after(self):
        repo = FakeRepo({"c1": {"u1"}}, [{"token": TOKEN_A, "user_id": "u1"}])
        post = FakePost(FakeResponse(429, headers={"Retry-After": "999"}), FakeResponse(503), ok_tickets(1))
        result = self.send([("c1", "Intel", job(1))], repo, post)
        self.assertEqual(result["sent"], 1)
        self.assertEqual(self.sleeps, [push.MAX_RETRY_AFTER, push.RETRY_WAITS[1]])

    def test_gives_up_after_three_tries(self):
        repo = FakeRepo({"c1": {"u1"}}, [{"token": TOKEN_A, "user_id": "u1"}])
        post = FakePost(requests.ConnectionError("down"), FakeResponse(500), FakeResponse(502))
        with self.assertLogs("watcher", level="ERROR"):
            result = self.send([("c1", "Intel", job(1))], repo, post)
        self.assertEqual(result, {"phones": 1, "sent": 0, "failed": 1, "removed": 0})
        self.assertEqual(len(post.calls), 3)

    def test_400_and_read_timeout_are_not_retried(self):
        repo = FakeRepo({"c1": {"u1"}}, [{"token": TOKEN_A, "user_id": "u1"}])
        for answer in (FakeResponse(400, text="bad"), requests.ReadTimeout("slow")):
            post = FakePost(answer)
            result = self.send([("c1", "Intel", job(1))], repo, post)
            self.assertEqual(len(post.calls), 1)
            self.assertEqual(result["failed"], 1)

    def test_secret_is_masked_in_logs(self):
        repo = FakeRepo({"c1": {"u1"}}, [{"token": TOKEN_A, "user_id": "u1"}])
        post = FakePost(FakeResponse(401, text="bad token expo_secret"))
        with self.assertLogs("watcher", level="ERROR") as logs:
            self.send([("c1", "Intel", job(1))], repo, post, settings={"access_token": "expo_secret"})
        self.assertNotIn("expo_secret", "\n".join(logs.output))

    def test_no_watchers_sends_nothing(self):
        post = FakePost()
        result = self.send([("c1", "Intel", job(1))], FakeRepo(), post)
        self.assertEqual(result, {"phones": 0, "sent": 0, "failed": 0, "removed": 0})
        self.assertEqual(post.calls, [])

    def test_off_or_nothing_new_returns_none(self):
        post = FakePost()
        self.assertIsNone(push.send_push([], FakeRepo(), {"access_token": None}, post=post))
        self.assertIsNone(push.send_push([("c1", "Intel", job(1))], FakeRepo(), None, post=post))
        self.assertEqual(post.calls, [])

    def test_missing_table_is_reported_not_raised(self):
        repo = FakeRepo({"c1": {"u1"}}, fail=RuntimeError('relation "public.push_tokens" does not exist'))
        with self.assertLogs("watcher", level="ERROR") as logs:
            self.assertFalse(self.send([("c1", "Intel", job(1))], repo, FakePost()))
        self.assertIn("migration_step11", "\n".join(logs.output))

    def test_watch_list_error_is_reported_not_raised(self):
        repo = FakeRepo(fail=RuntimeError("user_companies: timeout"))
        with self.assertLogs("watcher", level="ERROR"):
            self.assertFalse(self.send([("c1", "Intel", job(1))], repo, FakePost()))

    def test_unexpected_error_never_raises(self):
        class BrokenRepo(FakeRepo):
            def get_push_tokens(self, user_ids):
                return [None]  # not a dict: building the messages fails

        repo = BrokenRepo({"c1": {"u1"}})
        with self.assertLogs("watcher", level="ERROR"):
            self.assertFalse(self.send([("c1", "Intel", job(1))], repo, FakePost()))

    def test_job_ids_are_looked_up_for_phone_users_only_and_sent(self):
        # u1 (phone) watches c1; u2 watches c2 but has no phone: only c1's jobs are looked up.
        repo = FakeRepo({"c1": {"u1"}, "c2": {"u2"}}, [{"token": TOKEN_A, "user_id": "u1"}],
                        job_ids={("c1", "1"): uid(1), ("c1", "2"): uid(2), ("c2", "3"): uid(3)})
        post = FakePost(ok_tickets(1))
        alerts = [("c1", "Intel", job(1)), ("c1", "Intel", job(2)), ("c2", "Acme", job(3))]
        result = self.send(alerts, repo, post)
        self.assertEqual(result["sent"], 1)
        self.assertEqual(repo.id_lookups, [[("c1", "1"), ("c1", "2")]])
        message = post.calls[0][1]["json"][0]
        self.assertEqual(message["data"], {"jobIds": [uid(1), uid(2)], "total": 2})
        self.assertNotIn("x.test", json.dumps(message))  # no job link anywhere in the notification

    def test_no_lookup_without_phones(self):
        repo = FakeRepo({"c1": {"u1"}}, [])
        self.send([("c1", "Intel", job(1))], repo, FakePost())
        self.assertEqual(repo.id_lookups, [])

    def test_failed_id_lookup_still_sends_a_plain_alert(self):
        repo = FakeRepo({"c1": {"u1"}}, [{"token": TOKEN_A, "user_id": "u1"}], ids_fail=RuntimeError("timeout"))
        post = FakePost(ok_tickets(1))
        with self.assertLogs("watcher", level="WARNING") as logs:
            result = self.send([("c1", "Intel", job(1))], repo, post)
        self.assertEqual(result["sent"], 1)
        self.assertEqual(post.calls[0][1]["json"][0]["data"], {})  # tap opens the Jobs tab
        self.assertIn("job ids not read", "\n".join(logs.output))

    def test_bad_json_answer_counts_as_failed(self):
        repo = FakeRepo({"c1": {"u1"}}, [{"token": TOKEN_A, "user_id": "u1"}])
        with self.assertLogs("watcher", level="ERROR"):
            result = self.send([("c1", "Intel", job(1))], repo, FakePost(FakeResponse(200, text="<html>")))
        self.assertEqual(result["failed"], 1)


class KeywordAlertTests(unittest.TestCase):
    """A user is alerted for a job of a chosen company OR a job whose title matches one of their role keywords."""

    def test_keyword_match_at_any_company_and_no_duplicates(self):
        alerts = [("c1", "Intel", job(1, title="RTL Design Engineer")), ("c2", "Acme", job(2, title="HR Executive")),
                  ("c3", "Zeta", job(3, title="Chrome Developer"))]
        watchers = {"c1": {"u1"}}
        keywords = {"u1": ["RTL design"], "u2": ["HR"], "u3": ["SDE"]}
        tokens = [{"token": TOKEN_A, "user_id": "u1"}, {"token": TOKEN_B, "user_id": "u2"},
                  {"token": "ExponentPushToken[cccc]", "user_id": "u3"}]
        jobs_by_user = push.jobs_for_users(alerts, watchers, keywords)
        self.assertEqual(len(jobs_by_user["u1"]), 1)  # chose Intel AND follows "RTL design": listed once
        messages = push.build_messages(jobs_by_user, tokens)
        self.assertEqual([m["to"] for m in messages], [TOKEN_A, TOKEN_B])
        # u1 both watches Intel and follows "RTL design": the job is listed once.
        self.assertEqual(messages[0]["title"], "New job at Intel")
        self.assertEqual(messages[1]["title"], "New job at Acme")  # "HR" does not match "Chrome"

    def test_tokens_are_read_for_keyword_users_too(self):
        repo = FakeRepo({}, [{"token": TOKEN_B, "user_id": "u2"}], keywords={"u2": ["SDE"]})
        post = FakePost(ok_tickets(1))
        result = push.send_push([("c1", "Intel", job(1, title="SDE-1"))], repo, {"access_token": None}, post=post,
                                sleep=lambda s: None)
        self.assertEqual(result["sent"], 1)

    def test_missing_keyword_table_still_alerts_company_watchers(self):
        repo = FakeRepo({"c1": {"u1"}}, [{"token": TOKEN_A, "user_id": "u1"}],
                        keyword_fail=RuntimeError('relation "public.user_keywords" does not exist'))
        with self.assertLogs("watcher", level="WARNING") as logs:
            result = push.send_push([("c1", "Intel", job(1))], repo, {"access_token": None},
                                    post=FakePost(ok_tickets(1)), sleep=lambda s: None)
        self.assertEqual(result["sent"], 1)
        self.assertIn("migration_step12", "\n".join(logs.output))


class PushSettingsTests(unittest.TestCase):
    def load(self, **env):
        with patch.dict(os.environ, env, clear=True), patch.object(config, "load_dotenv"):
            return config.load_push_settings()

    def test_on_by_default(self):
        self.assertEqual(self.load(), {"access_token": None})

    def test_off_words(self):
        for word in ("off", "OFF", " false ", "0", "no"):
            self.assertIsNone(self.load(PUSH_ALERTS=word))

    def test_access_token(self):
        self.assertEqual(self.load(EXPO_ACCESS_TOKEN=" tok "), {"access_token": "tok"})

    def test_bad_access_token_turns_push_off(self):
        with self.assertLogs("watcher", level="ERROR") as logs:
            self.assertIsNone(self.load(EXPO_ACCESS_TOKEN="to k"))
        self.assertNotIn("to k", "\n".join(logs.output))


class FakeQuery:
    """Records a supabase-py style query chain and answers execute() from a list of pages."""

    def __init__(self, client, table):
        self.client, self.table, self.steps = client, table, []

    def __getattr__(self, name):
        def step(*args, **kwargs):
            self.steps.append((name, args))
            return self
        return step

    def execute(self):
        self.client.queries.append((self.table, self.steps))

        class Answer:
            data = self.client.pages.pop(0) if self.client.pages else []
        return Answer()


class FakeClient:
    def __init__(self, *pages):
        self.pages = list(pages)
        self.queries = []

    def table(self, name):
        return FakeQuery(self, name)


class RepositoryPushTests(unittest.TestCase):
    def test_watchers_are_grouped_by_company(self):
        client = FakeClient([{"user_id": "u1", "company_id": "c1"}, {"user_id": "u2", "company_id": "c1"},
                             {"user_id": "u1", "company_id": "c2"}])
        watchers = SupabaseRepository(client).get_company_watchers(["c1", "c2", None])
        self.assertEqual(watchers, {"c1": {"u1", "u2"}, "c2": {"u1"}})
        table, steps = client.queries[0]
        self.assertEqual(table, "user_companies")
        self.assertIn(("in_", ("company_id", ["c1", "c2"])), steps)

    def test_tokens_and_delete_go_in_chunks(self):
        users = [f"u{i:02d}" for i in range(30)]
        client = FakeClient([{"token": TOKEN_A, "user_id": "u00"}], [])
        rows = SupabaseRepository(client).get_push_tokens(users)
        self.assertEqual(rows, [{"token": TOKEN_A, "user_id": "u00"}])
        self.assertEqual(len(client.queries), 2)  # 25 + 5 users

        client = FakeClient()
        SupabaseRepository(client).delete_push_tokens([TOKEN_A, TOKEN_A])
        table, steps = client.queries[0]
        self.assertEqual(table, "push_tokens")
        self.assertIn(("in_", ("token", [TOKEN_A])), steps)

    def test_keyword_watchers_are_grouped_by_user(self):
        client = FakeClient([{"user_id": "u1", "keyword": "HR"}, {"user_id": "u1", "keyword": "SDE"},
                             {"user_id": "u2", "keyword": "VLSI"}])
        self.assertEqual(SupabaseRepository(client).get_keyword_watchers(), {"u1": ["HR", "SDE"], "u2": ["VLSI"]})
        self.assertEqual(client.queries[0][0], "user_keywords")

    def test_no_ids_means_no_query(self):
        client = FakeClient()
        self.assertEqual(SupabaseRepository(client).get_company_watchers([]), {})
        self.assertEqual(SupabaseRepository(client).get_push_tokens(set()), [])
        self.assertEqual(SupabaseRepository(client).get_job_ids([]), {})
        self.assertEqual(client.queries, [])

    def test_job_ids_per_company_in_chunks(self):
        pairs = [("c1", str(i)) for i in range(30)] + [("c2", "x"), ("c2", "x"), (None, "y"), ("c3", "")]
        client = FakeClient([{"id": uid(1), "external_id": "1"}, {"id": uid(9), "external_id": "not-asked"}],
                            [{"id": uid(2), "external_id": "29"}], [{"id": uid(3), "external_id": "x"}])
        found = SupabaseRepository(client).get_job_ids(pairs)
        self.assertEqual(found, {("c1", "1"): uid(1), ("c1", "29"): uid(2), ("c2", "x"): uid(3)})
        self.assertEqual(len(client.queries), 3)  # c1: 25 + 5 external ids, c2: 1
        table, steps = client.queries[0]
        self.assertEqual(table, "jobs")
        self.assertIn(("eq", ("company_id", "c1")), steps)
        self.assertEqual(len(dict(steps)["in_"][1]), 25)


if __name__ == "__main__":
    unittest.main()

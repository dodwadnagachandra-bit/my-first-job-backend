# Runs the shared Workday cases (tests/fixtures/workday_cases.json) on the Python reader and detector.
# The Edge Function port (supabase/functions/workday-checker) runs the SAME file in
# supabase/functions/tests/workday_checker_test.ts, so a case that passes in both proves both give the same result.
import json
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from watcher import fetchers
from watcher.detector import compare
from watcher.models import Job

CASES = json.loads((Path(__file__).parent / "fixtures" / "workday_cases.json").read_text(encoding="utf-8"))


def days_ago(days):
    """The posted_at text the reader makes for 'n days ago' (UTC midnight), or None."""
    if days is None:
        return None
    today = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    return (today - timedelta(days=days)).isoformat()


class SharedWorkdayCases(unittest.TestCase):
    def test_india_places(self):
        for text, expected in CASES["india_places"]:
            with self.subTest(text=text):
                self.assertEqual(fetchers.INDIA_PLACES.search(text) is not None, expected)

    def test_many_places(self):
        for text, expected in CASES["many_places"]:
            with self.subTest(text=text):
                self.assertEqual(fetchers.WORKDAY_MANY_PLACES.match(text) is not None, expected)

    def test_posted_on(self):
        for text, expected in CASES["posted_on"]:
            with self.subTest(text=text):
                self.assertEqual(fetchers._workday_posted_at(text), days_ago(expected))

    def test_city_from_path(self):
        for path, expected in CASES["city_from_path"]:
            with self.subTest(path=path):
                self.assertEqual(fetchers._workday_city_from_path(path), expected)

    def test_window(self):
        window = CASES["window"]
        now = datetime.fromisoformat(window["now"])
        for posted, kept in window["cases"]:
            with self.subTest(posted=posted):
                job = Job(external_id="1", title="T", location="L", url="u", posted_at=posted)
                self.assertEqual(fetchers.filter_recent([job], window["max_age_days"], now) == [job], kept)

    def test_fetch(self):
        for case in CASES["fetch"]:
            with self.subTest(case["name"]):
                self._check_fetch(case)

    def _check_fetch(self, case):
        tenant, server, site = case["slug"].split("/")
        site_api = f"https://{tenant}.{server}.myworkdayjobs.com/wday/cxs/{tenant}/{site}"
        opened = []

        def get_json(url, headers=None):
            path = url[len(site_api):]
            opened.append(path)
            answer = case["details"][path]
            if answer.get("fail"):
                raise fetchers.requests.ConnectionError("down")
            return answer["json"]

        with patch.object(fetchers, "_post_json", side_effect=case["pages"]), \
                patch.object(fetchers, "_get_json", side_effect=get_json), \
                patch.object(fetchers, "PAGE_DELAY_SECONDS", 0), \
                patch.object(fetchers, "WORKDAY_MAX_DETAILS", case.get("max_details", fetchers.WORKDAY_MAX_DETAILS)), \
                patch.object(fetchers.log, "warning"):
            jobs = fetchers.fetch_workday(case["slug"], case["filter"], None, set(case.get("known_ids", [])))
        self.assertEqual(opened, case["expected_detail_paths"])
        if "expected_ids" in case:  # long lists: only the ids are compared
            self.assertEqual([job.external_id for job in jobs], case["expected_ids"])
            return
        expected = [Job(external_id=e["external_id"], title=e["title"], location=e["location"], url=e["url"],
                        posted_at=days_ago(e["posted_days_ago"]), unverified=e["unverified"])
                    for e in case["expected"]]
        self.assertEqual(jobs, expected)

    def test_detector(self):
        for case in CASES["detector"]:
            with self.subTest(case["name"]):
                fetched = [Job(external_id=job_id, title="T", location="L", url="u", unverified=unverified)
                           for job_id, unverified in case["fetched"]]
                result = compare(set(case["previous"]), fetched, case["first"], allow_empty=case["allow_empty"])
                expected = case["expected"]
                self.assertEqual([job.external_id for job in result.to_store], expected["to_store"])
                self.assertEqual([job.external_id for job in result.to_notify], expected["to_notify"])
                self.assertEqual(sorted(result.closed_ids), expected["closed"])
                self.assertEqual(result.is_baseline, expected["baseline"])
                self.assertEqual(result.suspicious_empty, expected["suspicious"])


if __name__ == "__main__":
    unittest.main()

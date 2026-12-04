# Tests for the phenom, jibe, zoho, talentbrew and ripplehire readers, with fake data.
import json
import unittest
from datetime import datetime, timezone
from html import escape
from unittest.mock import MagicMock, patch

from watcher import fetchers

CUTOFF = datetime(2026, 12, 2, tzinfo=timezone.utc)


class NewReaderTests(unittest.TestCase):
    def setUp(self):
        patcher = patch.object(fetchers, "PAGE_DELAY_SECONDS", 0)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _phenom_page(self, posted, total=150):
        jobs = [{"title": " Engineer ", "location": "Pune, India", "postedDate": posted, "jobId": "P-1", "jobSeqNo": "SEQ1"}]
        return {"refineSearch": {"totalHits": total, "data": {"jobs": jobs}}}

    def test_phenom_asks_for_the_country_and_stops_at_old_pages(self):
        pages = [self._phenom_page("2026-12-03T00:00:00.000+0000"), self._phenom_page("2026-11-01T00:00:00.000+0000")]
        with patch.object(fetchers, "_post_json", side_effect=pages) as post:
            jobs = fetchers.fetch_jobs("phenom", "careers.x.test/global/en", "India", CUTOFF)
        self.assertEqual(len(jobs), 1)  # the same job on both pages
        self.assertEqual((jobs[0].external_id, jobs[0].title, jobs[0].url),
                         ("SEQ1", "Engineer", "https://careers.x.test/global/en/job/SEQ1"))
        payload = post.call_args_list[1].args[1]
        self.assertEqual((payload["lang"], payload["from"], payload["selected_fields"]), ("en_global", 100, {"country": ["India"]}))
        self.assertIsNotNone(fetchers.parse_posted(jobs[0].posted_at))

        with patch.object(fetchers, "_post_json", return_value=self._phenom_page("2026-11-01T00:00:00.000+0000", 900)) as post:
            fetchers.fetch_jobs("phenom", "careers.x.test/global/en", "India", CUTOFF)
        self.assertEqual(post.call_count, 1)

    def test_phenom_empty_answer(self):
        with patch.object(fetchers, "_post_json", return_value={}):
            self.assertEqual(fetchers.fetch_jobs("phenom", "careers.x.test/global/en", "India"), [])

    def test_jibe(self):
        page = {"totalCount": 1, "jobs": [{"data": {"slug": "77", "title": "CAD Engineer", "full_location": "Hyderabad, India",
                                                    "posted_date": "2026-12-03T16:17:00+0000"}}]}
        with patch.object(fetchers, "_get_json", return_value=page) as get:
            job = fetchers.fetch_jobs("jibe", "careers.x.test", "India")[0]
        self.assertEqual((job.external_id, job.url), ("77", "https://careers.x.test/careers-home/jobs/77"))
        self.assertIn("location=India", get.call_args.args[0])

    def test_jibe_job_on_two_pages_is_kept_once(self):
        page = {"totalCount": 150, "jobs": [{"data": {"slug": "77"}}]}
        with patch.object(fetchers, "_get_json", return_value=page) as get:
            self.assertEqual(len(fetchers.fetch_jobs("jibe", "careers.x.test", "India")), 1)
        self.assertEqual(get.call_count, 2)

    def _zoho(self, items):
        html = f'<input type="hidden" value="{escape(json.dumps(items))}" id="jobs">'
        with patch.object(fetchers, "_get_text", return_value=html):
            return fetchers.fetch_jobs("zoho", "x.zohorecruit.in", "India")

    def test_zoho_keeps_published_jobs_in_the_country(self):
        base = {"Posting_Title": 'Engineer "SoC"', "City": "Pune", "Country": "India", "Publish": True, "Date_Opened": "2026-12-01"}
        jobs = self._zoho([{**base, "id": "1"}, {**base, "id": "2", "Publish": False}, {**base, "id": "3", "Country": "Japan"}])
        self.assertEqual([(j.title, j.location, j.url, j.posted_at) for j in jobs],
                         [('Engineer "SoC"', "Pune, India", "https://x.zohorecruit.in/jobs/Careers/1", "2026-12-01")])
        self.assertEqual(self._zoho([]), [])

    def test_zoho_page_without_the_list_is_an_error(self):
        with patch.object(fetchers, "_get_text", return_value="<html></html>"), self.assertRaises(ValueError):
            fetchers.fetch_jobs("zoho", "x.zohorecruit.in", "India")

    def test_talentbrew_pages_and_drops_jobs_outside_india(self):
        def card(number, city, place, extra=""):
            return (f'<li><a class="t" href="/job/{city}/some-title/330/{number}" data-job-id="{number}"><h2>R&amp;D Engineer</h2></a>'
                    f'<span class="job-location"><img src="p.png">{place}</span>{extra}</li>')
        posted = '<span><strong>Posted: </strong>12/03/2026</span>'
        pages = [{"results": '<section data-total-pages="2">' + card(1, "bengaluru", "Bengaluru, India", posted)
                             + card(2, "toronto", "Toronto, Canada") + card(3, "cambridge", "Multiple locations")},
                 {"results": '<section data-total-pages="2">' + card(4, "new-delhi", "Multiple locations")}]
        with patch.object(fetchers, "_get_json", side_effect=pages) as get:
            jobs = fetchers.fetch_jobs("talentbrew", "careers.x.test", "India")
        self.assertEqual([(j.external_id, j.title, j.location, j.posted_at) for j in jobs],
                         [("1", "R&D Engineer", "Bengaluru, India", "2026-12-03"), ("4", "R&D Engineer", "New Delhi", None)])
        self.assertEqual(jobs[0].url, "https://careers.x.test/job/bengaluru/some-title/330/1")
        self.assertIn("CurrentPage=2", get.call_args.args[0])

    def test_talentbrew_without_results(self):
        with patch.object(fetchers, "_get_json", return_value={"results": None}):
            self.assertEqual(fetchers.fetch_jobs("talentbrew", "careers.x.test", "India"), [])

    def test_ripplehire_keeps_indian_and_unknown_places(self):
        def item(number, country, city):
            return {"jobSeq": number, "jobTitle": "Engineer", "jobLocation": country, "locations": city}
        data = {"totalJobCount": 4, "jobVoList": [item("1", "IND", "Pune"), item("2", "USA", "Texas"),
                                                  item("3", None, "Select Location"), item("4", None, "CHENNAI")]}
        with patch.object(fetchers.requests, "post", return_value=MagicMock(status_code=200, json=lambda: data)) as post:
            jobs = fetchers.fetch_jobs("ripplehire", "x.ripplehire.com/TOKEN", "India")
        self.assertEqual([(j.external_id, j.location) for j in jobs], [("1", "Pune, IND"), ("3", ""), ("4", "CHENNAI")])
        self.assertEqual(jobs[0].url, "https://x.ripplehire.com/candidate/?token=TOKEN&source=CAREERSITE#detail/job/1")
        self.assertEqual(json.loads(post.call_args.kwargs["data"]["careerSiteUrlParams"])["token"], "TOKEN")

    def test_site_error_is_reported(self):
        failed = MagicMock(status_code=500)
        failed.raise_for_status.side_effect = RuntimeError("500")
        with patch.object(fetchers.requests, "post", return_value=failed), self.assertRaises(RuntimeError):
            fetchers.fetch_jobs("ripplehire", "x.ripplehire.com/TOKEN", "India")


if __name__ == "__main__":
    unittest.main()

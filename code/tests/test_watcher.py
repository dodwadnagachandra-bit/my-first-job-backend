import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

from watcher import fetchers
from watcher.detector import compare
from watcher.models import Job


def make_job(job_id, title="Engineer"):
    return Job(external_id=job_id, title=title, location="Bengaluru", url=f"https://x.test/{job_id}")


class FetcherTests(unittest.TestCase):
    def setUp(self):
        patcher = patch.object(fetchers, "PAGE_DELAY_SECONDS", 0)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_429_is_retried_then_succeeds(self):
        limited = MagicMock(status_code=429, headers={"Retry-After": "1"})
        ok = MagicMock(status_code=200, headers={})
        ok.json.return_value = {"jobs": []}
        with patch.object(fetchers.requests, "get", side_effect=[limited, ok]) as get, \
             patch.object(fetchers.time, "sleep") as sleep:
            data = fetchers._get_json("https://x.test")
        self.assertEqual(data, {"jobs": []})
        self.assertEqual(get.call_count, 2)
        sleep.assert_called_once_with(1)

    def test_429_gives_up_after_max_attempts(self):
        limited = MagicMock(status_code=429, headers={})
        limited.raise_for_status.side_effect = RuntimeError("429 too many requests")
        with patch.object(fetchers.requests, "get", return_value=limited) as get, \
             patch.object(fetchers.time, "sleep"):
            with self.assertRaises(RuntimeError):
                fetchers._get_json("https://x.test")
        self.assertEqual(get.call_count, fetchers.MAX_ATTEMPTS)

    def test_greenhouse_is_normalised(self):
        fake = {"jobs": [{"id": 123, "title": "Graduate Engineer",
                          "location": {"name": "Bengaluru"},
                          "absolute_url": "https://boards.greenhouse.io/a/jobs/123",
                          "updated_at": "2026-11-24T10:00:00Z"}]}
        with patch.object(fetchers, "_get_json", return_value=fake):
            jobs = fetchers.fetch_jobs("greenhouse", "a")
        self.assertEqual(jobs[0].external_id, "123")
        self.assertEqual(jobs[0].location, "Bengaluru")

    def test_lever_is_normalised(self):
        fake = [{"id": "abc-1", "text": "Software Intern",
                 "categories": {"location": "Remote"},
                 "hostedUrl": "https://jobs.lever.co/b/abc-1",
                 "createdAt": 1795500000000}]
        with patch.object(fetchers, "_get_json", return_value=fake):
            jobs = fetchers.fetch_jobs("lever", "b")
        self.assertEqual(jobs[0].title, "Software Intern")
        self.assertTrue(jobs[0].posted_at.startswith("2026"))

    def test_workday_pages_through_results(self):
        def posting(i):
            return {"title": f"Job {i}", "externalPath": f"/job/India/Job-{i}_R{i}", "locationsText": "India"}
        pages = [{"total": 25, "jobPostings": [posting(i) for i in range(20)]},
                 {"jobPostings": [posting(i) for i in range(20, 25)]}]
        with patch.object(fetchers, "_post_json", side_effect=pages) as post:
            jobs = fetchers.fetch_jobs("workday", "qualcomm/wd12/External", "India")
        self.assertEqual(len(jobs), 25)
        self.assertEqual(jobs[0].url, "https://qualcomm.wd12.myworkdayjobs.com/External/job/India/Job-0_R0")
        self.assertEqual(post.call_args_list[0].args[1]["searchText"], "India")
        self.assertEqual(post.call_args_list[1].args[1]["offset"], 20)

    def test_workday_skips_entries_without_a_job_link(self):
        page = {"total": 2, "jobPostings": [{"title": "Header only"},
                                            {"title": "Real job", "externalPath": "/job/India/Real_R1"}]}
        with patch.object(fetchers, "_post_json", side_effect=[page]):
            jobs = fetchers.fetch_jobs("workday", "acme/wd1/External", "India")
        self.assertEqual([j.title for j in jobs], ["Real job"])

    def test_eightfold_pages_and_builds_links(self):
        def pos(i):
            return {"id": 1000 + i, "name": f"Engineer {i}", "locations": ["Hyderabad, India"], "postedTs": 1795737600}
        pages = [{"data": {"count": 3, "positions": [pos(0), pos(1)]}},
                 {"data": {"positions": [pos(2)]}}]
        with patch.object(fetchers, "_get_json", side_effect=pages) as get:
            jobs = fetchers.fetch_jobs("eightfold", "careers.qualcomm.com/qualcomm.com", "India")
        self.assertEqual(len(jobs), 3)
        self.assertEqual(jobs[0].url, "https://careers.qualcomm.com/careers/job/1000")
        self.assertTrue(jobs[0].posted_at.startswith("2026"))
        self.assertIn("domain=qualcomm.com", get.call_args_list[0].args[0])
        self.assertIn("location=India", get.call_args_list[0].args[0])
        self.assertIn("start=2", get.call_args_list[1].args[0])

    def test_webpage_watcher_filters_and_resolves_links(self):
        html = ('<a href="/menu">Home</a><a href="/careers/ad1.pdf">Recruitment of Trainee Engineer</a>'
                '<a href="/careers/ad1.pdf">Recruitment of Trainee Engineer</a>'
                '<a href="#top">Recruitment top</a><a href="/about">About us</a>')
        with patch.object(fetchers, "_get_text", return_value=html):
            jobs = fetchers.fetch_jobs("webpage", "https://site.test/careers/", "recruit")
        self.assertEqual([j.url for j in jobs], ["https://site.test/careers/ad1.pdf"])

    def test_smartrecruiters_pages_and_builds_links(self):
        def item(i):
            return {"id": f"7440000{i}", "name": f"Design Engineer {i}", "releasedDate": "2026-11-28T09:30:00.000Z",
                    "location": {"city": "Bengaluru", "region": "KA", "country": "in"}}
        pages = [{"totalFound": 3, "content": [item(0), item(1)]}, {"totalFound": 3, "content": [item(2)]}]
        with patch.object(fetchers, "_get_json", side_effect=pages) as get:
            jobs = fetchers.fetch_jobs("smartrecruiters", "RenesasElectronics", "IN")
        self.assertEqual(len(jobs), 3)
        self.assertEqual(jobs[0].location, "Bengaluru, KA, IN")
        self.assertEqual(jobs[0].url, "https://jobs.smartrecruiters.com/RenesasElectronics/74400000")
        self.assertIn("country=in", get.call_args_list[0].args[0])
        self.assertIn("offset=2", get.call_args_list[1].args[0])
        self.assertIsNotNone(fetchers.parse_posted(jobs[0].posted_at))

    def _oracle_page(self, ids, total, location="Bengaluru, India", posted="2026-11-28"):
        reqs = [{"Id": str(i), "Title": f"Engineer {i}", "PrimaryLocation": location, "PostedDate": posted}
                for i in ids]
        return {"items": [{"TotalJobsCount": total, "requisitionList": reqs}]}

    def test_oraclecloud_pages_filters_location_and_builds_links(self):
        pages = [self._oracle_page([1, 2], 3), self._oracle_page([3], 3, location="Dallas, United States")]
        with patch.object(fetchers, "_get_json", side_effect=pages) as get:
            jobs = fetchers.fetch_jobs("oraclecloud", "edbz.fa.us2.oraclecloud.com/CX", "India")
        self.assertEqual([j.external_id for j in jobs], ["1", "2"])
        self.assertEqual(jobs[0].url,
                         "https://edbz.fa.us2.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX/job/1")
        self.assertIn("siteNumber%3DCX", get.call_args_list[0].args[0])
        self.assertIn("offset%3D2", get.call_args_list[1].args[0])

    def test_oraclecloud_stops_when_a_whole_page_is_old(self):
        old = self._oracle_page([1, 2], 100, posted="2026-11-01")
        cutoff = datetime(2026, 11, 27, tzinfo=timezone.utc)
        with patch.object(fetchers, "_get_json", side_effect=[old]) as get:
            fetchers.fetch_jobs("oraclecloud", "host.test/CX", None, cutoff)
        self.assertEqual(get.call_count, 1)

    def test_icims_collects_job_links_and_stops_on_repeat(self):
        html = ('<a href="https://c.icims.com/jobs/1234/graduate-rtl/job?in_iframe=1">Graduate RTL Engineer</a>'
                '<a href="https://c.icims.com/jobs/1234/graduate-rtl/job?in_iframe=1">Graduate RTL Engineer</a>'
                '<a href="/jobs/search?pr=1">Next</a>'
                '<a href="https://c.icims.com/jobs/5678/intern/job">Silicon Intern</a>')
        with patch.object(fetchers, "_get_text", return_value=html) as get:
            jobs = fetchers.fetch_jobs("icims", "c.icims.com")
        self.assertEqual([j.external_id for j in jobs], ["1234", "5678"])
        self.assertEqual(jobs[0].url, "https://c.icims.com/jobs/1234/job")
        self.assertEqual(get.call_count, 2)  # page 0 found jobs, page 1 found nothing new

    def test_workday_india_search_drops_places_outside_india(self):
        def posting(i, place):
            return {"title": f"Job {i}", "externalPath": f"/job/{i}", "locationsText": place}
        page = {"total": 6, "jobPostings": [posting(1, "Bangalore,IND"), posting(2, "7551 W Morris St, Indianapolis"),
                                            posting(3, "Fort Wayne, IN"), posting(4, "12 Locations"),
                                            posting(5, "CORK 01"), posting(6, "US-IN-Indiana (Remote Employees)")]}
        detail = {"jobPostingInfo": {"location": "Pune, India", "additionalLocations": []}}
        with patch.object(fetchers, "_post_json", side_effect=[page]), \
             patch.object(fetchers, "_get_json", return_value=detail):
            jobs = fetchers.fetch_jobs("workday", "acme/wd1/External", "India")
        self.assertEqual([j.title for j in jobs], ["Job 1", "Job 4"])

    def _multi_location_page(self, posted_on="Posted Today"):
        item = {"title": "Technical Engineer", "locationsText": "52 Locations", "postedOn": posted_on,
                "externalPath": "/job/US-GA-Georgia-Remote-Employees/Technical-Engineer_R250211-1"}
        return {"total": 1, "jobPostings": [item]}

    def test_workday_multi_location_job_without_india_is_dropped(self):
        detail = {"jobPostingInfo": {"location": "US-GA-Georgia (Remote Employees)",
                                     "additionalLocations": ["US-IN-Indiana (Remote Employees)",
                                                             "US-TX-Texas (Remote Employees)"],
                                     "country": {"descriptor": "United States of America"}}}
        with patch.object(fetchers, "_post_json", side_effect=[self._multi_location_page()]), \
             patch.object(fetchers, "_get_json", return_value=detail) as get:
            jobs = fetchers.fetch_jobs("workday", "arrow/wd1/AC", "India")
        self.assertEqual(jobs, [])
        self.assertEqual(get.call_args.args[0], "https://arrow.wd1.myworkdayjobs.com/wday/cxs/arrow/AC"
                                                "/job/US-GA-Georgia-Remote-Employees/Technical-Engineer_R250211-1")
        self.assertIn("Origin", get.call_args.kwargs["headers"])

    def test_workday_multi_location_job_with_an_indian_place_is_kept(self):
        detail = {"jobPostingInfo": {"location": "San Jose, California, US",
                                     "additionalLocations": ["Bangalore, India", "Austin, Texas, US",
                                                             "Hyderabad, India"]}}
        with patch.object(fetchers, "_post_json", side_effect=[self._multi_location_page()]), \
             patch.object(fetchers, "_get_json", return_value=detail):
            jobs = fetchers.fetch_jobs("workday", "cisco/wd5/Cisco_Careers", "India")
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0].location, "Bangalore, India; Hyderabad, India")
        self.assertFalse(jobs[0].unverified)

    def test_workday_multi_location_job_in_india_by_country_is_kept(self):
        detail = {"jobPostingInfo": {"location": "Remote", "country": {"descriptor": "India"}}}
        with patch.object(fetchers, "_post_json", side_effect=[self._multi_location_page()]), \
             patch.object(fetchers, "_get_json", return_value=detail):
            jobs = fetchers.fetch_jobs("workday", "acme/wd1/External", "India")
        self.assertEqual([j.location for j in jobs], ["India"])

    def test_workday_multi_location_job_is_kept_when_its_page_fails(self):
        with patch.object(fetchers, "_post_json", side_effect=[self._multi_location_page()]), \
             patch.object(fetchers, "_get_json", side_effect=fetchers.requests.ConnectionError("down")), \
             self.assertLogs("watcher", level="WARNING") as logs:
            jobs = fetchers.fetch_jobs("workday", "acme/wd1/External", "India")
        self.assertEqual([j.location for j in jobs], ["52 Locations"])
        self.assertTrue(jobs[0].unverified)
        self.assertIn("unreadable", logs.output[0])

    def test_workday_stops_opening_job_pages_after_one_fails(self):
        item = {"title": "T", "locationsText": "3 Locations", "postedOn": "Posted Today"}
        page = {"total": 3, "jobPostings": [dict(item, externalPath=f"/job/x/T_{i}") for i in range(3)]}
        with patch.object(fetchers, "_post_json", side_effect=[page]), \
             patch.object(fetchers, "_get_json", side_effect=fetchers.requests.Timeout("slow")) as get, \
             self.assertLogs("watcher", level="WARNING") as logs:
            jobs = fetchers.fetch_jobs("workday", "acme/wd1/External", "India")
        self.assertEqual(get.call_count, 1)
        self.assertEqual(len(jobs), 3)
        self.assertTrue(all(j.unverified for j in jobs))
        self.assertEqual(len(logs.output), 1)

    def test_workday_does_not_reopen_pages_of_stored_jobs(self):
        item = {"title": "T", "locationsText": "3 Locations", "postedOn": "Posted Today"}
        page = {"total": 2, "jobPostings": [dict(item, externalPath=f"/job/x/T_{i}") for i in range(2)]}
        detail = {"jobPostingInfo": {"location": "Pune, India"}}
        with patch.object(fetchers, "_post_json", side_effect=[page]), \
             patch.object(fetchers, "_get_json", return_value=detail) as get:
            jobs = fetchers.fetch_jobs("workday", "acme/wd1/External", "India", None, {"/job/x/T_0"})
        self.assertEqual(get.call_count, 1)  # only the job that is not stored yet
        self.assertIn("T_1", get.call_args.args[0])
        self.assertEqual([(j.location, j.unverified) for j in jobs], [("3 Locations", False), ("Pune, India", False)])

    def test_workday_job_page_with_odd_country_and_repeated_places(self):
        detail = {"jobPostingInfo": {"location": "Pune, India",
                                     "additionalLocations": ["Pune, India", "Chennai, India", "Pune, India"],
                                     "country": "India"}}  # a plain string instead of {'descriptor': ...}
        with patch.object(fetchers, "_post_json", side_effect=[self._multi_location_page()]), \
             patch.object(fetchers, "_get_json", return_value=detail):
            jobs = fetchers.fetch_jobs("workday", "acme/wd1/External", "India")
        self.assertEqual([j.location for j in jobs], ["Pune, India; Chennai, India"])

    def test_workday_job_page_is_retried_after_429(self):
        limited = MagicMock(status_code=429, headers={"Retry-After": "2"})
        ok = MagicMock(status_code=200, headers={})
        ok.json.return_value = {"jobPostingInfo": {"location": "IN-KA-Mangalore"}}
        with patch.object(fetchers, "_post_json", side_effect=[self._multi_location_page()]), \
             patch.object(fetchers.requests, "get", side_effect=[limited, ok]) as get, \
             patch.object(fetchers.time, "sleep") as sleep:
            jobs = fetchers.fetch_jobs("workday", "acme/wd1/External", "India")
        self.assertEqual(get.call_count, 2)
        sleep.assert_any_call(2)
        self.assertEqual([j.location for j in jobs], ["IN-KA-Mangalore"])

    def test_india_places_reads_country_state_codes(self):
        self.assertTrue(fetchers.INDIA_PLACES.search("IN-KA-Mangalore"))
        self.assertTrue(fetchers.INDIA_PLACES.search("IN-MP-Indore, India-Vijaynagar"))
        self.assertFalse(fetchers.INDIA_PLACES.search("US-IN-Indiana (Remote Employees)"))
        self.assertFalse(fetchers.INDIA_PLACES.search("US-IN-Indianapolis"))
        self.assertFalse(fetchers.INDIA_PLACES.search("join-us-today"))
        self.assertFalse(fetchers.INDIA_PLACES.search("US-IN-FW-Fort Wayne"))
        self.assertFalse(fetchers.INDIA_PLACES.search("Fort Wayne, IN-US-46801"))

    def test_india_places_reads_factory_towns_without_country(self):
        # Real Workday locations from P&G and Unilever (Dec 2026) that do not say 'India'
        for place in ["GOA CONSUMER HEALTH  PLANT", "Hosur Beverages Factory", "Kandla Exports Factory",
                      "Pondicherry Detergents Factory"]:
            self.assertTrue(fetchers.INDIA_PLACES.search(place), place)
        # whole words only, and foreign plants stay out
        for place in ["Goal City", "Santiago", "CASABLANCA PLANT", "BOX ELDER PLANT", "Hammond, IN"]:
            self.assertFalse(fetchers.INDIA_PLACES.search(place), place)

    def test_india_places_does_not_take_indian_named_us_towns(self):
        for place in ["India", "India-Vijaynagar", "Bangalore, India", "INDIA", "South India", "Remote - india"]:
            self.assertTrue(fetchers.INDIA_PLACES.search(place), place)
        for place in ["Indiana", "INDIANA", "Indianapolis", "Indian Harbour Beach, FL 2351", "Indian Trail, NC",
                      "Indian Wells", "INDIAN WELLS"]:
            self.assertFalse(fetchers.INDIA_PLACES.search(place), place)

    def test_workday_old_multi_location_job_is_not_opened(self):
        cutoff = datetime.now(timezone.utc) - timedelta(days=2)
        with patch.object(fetchers, "_post_json", side_effect=[self._multi_location_page("Posted 30+ Days Ago")]), \
             patch.object(fetchers, "_get_json") as get:
            jobs = fetchers.fetch_jobs("workday", "acme/wd1/External", "India", cutoff)
        get.assert_not_called()
        self.assertTrue(jobs[0].unverified)
        self.assertEqual(fetchers.filter_recent(jobs, 2), [])  # it is too old to be kept anyway

    def test_workday_multi_location_pages_are_not_opened_without_india_filter(self):
        with patch.object(fetchers, "_post_json", side_effect=[self._multi_location_page()]), \
             patch.object(fetchers, "_get_json") as get:
            jobs = fetchers.fetch_jobs("workday", "acme/wd1/External", None)
        get.assert_not_called()
        self.assertEqual(len(jobs), 1)
        self.assertFalse(jobs[0].unverified)  # without the India filter there is nothing to verify

    def test_workday_detail_pages_are_capped_per_run(self):
        item = {"title": "T", "locationsText": "3 Locations", "postedOn": "Posted Today"}
        page = {"total": 3, "jobPostings": [dict(item, externalPath=f"/job/x/T_{i}") for i in range(3)]}
        detail = {"jobPostingInfo": {"location": "Austin, Texas, US"}}
        with patch.object(fetchers, "_post_json", side_effect=[page]), \
             patch.object(fetchers, "_get_json", return_value=detail) as get, \
             patch.object(fetchers, "WORKDAY_MAX_DETAILS", 2), \
             self.assertLogs("watcher", level="WARNING"):
            jobs = fetchers.fetch_jobs("workday", "acme/wd1/External", "India")
        self.assertEqual(get.call_count, 2)
        self.assertEqual([j.external_id for j in jobs], ["/job/x/T_2"])  # the unchecked one is kept
        self.assertTrue(jobs[0].unverified)

    def test_workday_blank_location_uses_city_from_link(self):
        def posting(i, path):
            return {"title": f"Job {i}", "externalPath": path, "locationsText": ""}
        page = {"total": 4, "jobPostings": [posting(1, "/job/Bengaluru-BDC7C/Analyst_1"),
                                            posting(2, "/job/Chicago-Accenture-Tower-Corp/Manager_2"),
                                            posting(3, "/job/New-Delhi/Engineer_3"),
                                            posting(4, "/job/Santiago/Consultant_4")]}
        with patch.object(fetchers, "_post_json", side_effect=[page]):
            jobs = fetchers.fetch_jobs("workday", "accenture/wd103/AccentureCareers", "India")
        self.assertEqual([j.title for j in jobs], ["Job 1", "Job 3"])

    def test_greenhouse_keeps_only_matching_locations(self):
        fake = {"jobs": [{"id": 1, "title": "A", "location": {"name": "Bengaluru, India"}, "absolute_url": "u1"},
                         {"id": 2, "title": "B", "location": {"name": "Dublin, Ireland"}, "absolute_url": "u2"}]}
        with patch.object(fetchers, "_get_json", return_value=fake):
            jobs = fetchers.fetch_jobs("greenhouse", "a", "India|Bengaluru")
        self.assertEqual([j.external_id for j in jobs], ["1"])

    def test_ashby_filters_location_and_skips_unlisted(self):
        fake = {"jobs": [
            {"id": "a1", "title": "SDE", "location": "Remote", "secondaryLocations": [{"location": "Bengaluru"}],
             "jobUrl": "https://jobs.ashbyhq.com/x/a1", "publishedAt": "2026-11-30T10:00:00+00:00", "isListed": True},
            {"id": "a2", "title": "Hidden", "location": "Bengaluru", "isListed": False},
            {"id": "a3", "title": "US only", "location": "New York", "isListed": True}]}
        with patch.object(fetchers, "_get_json", return_value=fake):
            jobs = fetchers.fetch_jobs("ashby", "x", "India|Bengaluru")
        self.assertEqual([j.external_id for j in jobs], ["a1"])
        self.assertEqual(jobs[0].location, "Remote; Bengaluru")

    def test_amazon_reads_dates_and_stops_on_old_page(self):
        def item(i, date):
            return {"id_icims": str(i), "title": f"SDE {i}", "normalized_location": "Hyderabad, Telangana, IND",
                    "job_path": f"/en/jobs/{i}/sde", "posted_date": date}
        old = {"hits": 500, "jobs": [item(1, "November  1, 2026"), item(2, "October 30, 2026")]}
        cutoff = datetime(2026, 11, 27, tzinfo=timezone.utc)
        with patch.object(fetchers, "_get_json", side_effect=[old]) as get:
            jobs = fetchers.fetch_jobs("amazon", "IND", None, cutoff)
        self.assertEqual(get.call_count, 1)
        self.assertEqual(jobs[0].url, "https://www.amazon.jobs/en/jobs/1/sde")
        self.assertTrue(jobs[0].posted_at.startswith("2026-11-01"))

    def test_google_reads_ids_and_titles_from_links(self):
        page = ('<a href="jobs/results/111-silicon-engineer?location=India">x</a>'
                '<a href="jobs/results/111-silicon-engineer?location=India">x</a>'
                '<a href="jobs/results/222-software-engineer-early-career?location=India">x</a>')
        with patch.object(fetchers, "_get_text", side_effect=[page, page]) as get:
            jobs = fetchers.fetch_jobs("google", "India")
        self.assertEqual([j.external_id for j in jobs], ["111", "222"])
        self.assertEqual(jobs[1].title, "Software engineer early career")
        self.assertEqual(get.call_count, 2)  # page 2 had nothing new, so it stopped

    def test_successfactors_reads_rss(self):
        rss = (b'<?xml version="1.0"?><rss><channel><item>'
               b'<title><![CDATA[Project Engineer (Pune, IND-27, IN, 411005)]]></title>'
               b'<link>https://careers.wipro.com/job/Pune-Project-Engineer/3456789/</link>'
               b'<pubDate>Tue, 01 Dec 2026 2:00:00 GMT</pubDate></item></channel></rss>')
        response = MagicMock(status_code=200, content=rss)
        with patch.object(fetchers.requests, "get", return_value=response) as get:
            jobs = fetchers.fetch_jobs("successfactors", "careers.wipro.com", "India")
        self.assertEqual(jobs[0].external_id, "3456789")
        self.assertEqual(jobs[0].title, "Project Engineer")
        self.assertEqual(jobs[0].location, "Pune, IND-27, IN, 411005")
        self.assertTrue(jobs[0].posted_at.startswith("2026-12-01"))
        self.assertIn("keywords=India", get.call_args.args[0])

    def test_unknown_ats_is_rejected(self):
        with self.assertRaises(ValueError):
            fetchers.fetch_jobs("workday", "c")


class RecentFilterTests(unittest.TestCase):
    NOW = datetime(2026, 11, 29, 12, 0, tzinfo=timezone.utc)

    def job(self, job_id, posted_at):
        return Job(external_id=job_id, title="T", location="L", url="u", posted_at=posted_at)

    def test_keeps_recent_and_undated_and_drops_old(self):
        jobs = [self.job("new", "2026-11-29T01:00:00+00:00"),
                self.job("yesterday", "2026-11-28T00:00:00Z"),
                self.job("old", "2026-11-20T00:00:00+00:00"),
                self.job("undated", None),
                self.job("garbled", "not a date")]
        kept = [j.external_id for j in fetchers.filter_recent(jobs, 2, self.NOW)]
        self.assertEqual(kept, ["new", "yesterday", "undated", "garbled"])

    def test_eightfold_stops_when_a_whole_page_is_old(self):
        old = {"id": 1, "name": "Old", "locations": ["India"], "postedTs": 1700000000}
        page = {"data": {"count": 400, "positions": [old, dict(old, id=2)]}}
        cutoff = datetime(2026, 11, 27, tzinfo=timezone.utc)
        with patch.object(fetchers, "_get_json", return_value=page) as get, \
             patch.object(fetchers, "PAGE_DELAY_SECONDS", 0):
            fetchers.fetch_jobs("eightfold", "careers.x.com/x.com", "India", cutoff)
        self.assertEqual(get.call_count, 1)

    def test_workday_posted_on_text_becomes_a_date(self):
        self.assertTrue(fetchers._workday_posted_at("Posted Today"))
        self.assertIsNone(fetchers._workday_posted_at("Something else"))
        old = fetchers.parse_posted(fetchers._workday_posted_at("Posted 30+ Days Ago"))
        self.assertGreater((datetime.now(timezone.utc) - old).days, 28)


class DetectorTests(unittest.TestCase):
    def test_first_check_stores_but_does_not_notify(self):
        result = compare(set(), [make_job("1"), make_job("2")], is_first_check=True)
        self.assertEqual(len(result.to_store), 2)
        self.assertEqual(result.to_notify, [])
        self.assertTrue(result.is_baseline)

    def test_new_job_is_detected(self):
        result = compare({"1"}, [make_job("1"), make_job("2")], is_first_check=False)
        self.assertEqual([j.external_id for j in result.to_notify], ["2"])

    def test_closed_job_is_detected(self):
        result = compare({"1", "2"}, [make_job("1")], is_first_check=False)
        self.assertEqual(result.closed_ids, {"2"})

    def test_empty_response_is_not_treated_as_everything_closing(self):
        result = compare({"1", "2"}, [], is_first_check=False)
        self.assertTrue(result.suspicious_empty)
        self.assertEqual(result.closed_ids, set())

    def test_unverified_new_job_is_neither_stored_nor_notified(self):
        unchecked = replace(make_job("2"), unverified=True)
        result = compare({"1"}, [make_job("1"), unchecked, make_job("3")], is_first_check=False)
        self.assertEqual([j.external_id for j in result.to_notify], ["3"])
        self.assertEqual([j.external_id for j in result.to_store], ["3"])
        self.assertEqual(result.closed_ids, set())

    def test_unverified_stored_job_stays_open(self):
        result = compare({"1", "2"}, [replace(make_job("1"), unverified=True)], is_first_check=False)
        self.assertEqual(result.closed_ids, {"2"})  # job 1 is still in the feed
        self.assertEqual(result.to_store, [])
        self.assertFalse(result.suspicious_empty)

    def test_first_check_does_not_store_unverified_jobs(self):
        result = compare(set(), [make_job("1"), replace(make_job("2"), unverified=True)], is_first_check=True)
        self.assertEqual([j.external_id for j in result.to_store], ["1"])
        self.assertEqual(result.to_notify, [])


if __name__ == "__main__":
    unittest.main()

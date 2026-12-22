# Tests for step 22: the webpage reader's "heading:" option, and the keka and workable readers. Offline: they use
# real responses saved (trimmed) in tests/fixtures on 22 Dec 2026 (VyomIC careers page, Sarla Aviation + SatSure
# Keka jobs, Astrome's Workable account).
import json
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

from watcher import fetchers

FIXTURES = Path(__file__).resolve().parent / "fixtures"


def fixture_text(name):
    return (FIXTURES / name).read_text(encoding="utf-8")


def fixture_json(name):
    return json.loads(fixture_text(name))


class WebpageHeadingTests(unittest.TestCase):
    def read(self, html, fetch_filter, url="https://site.test/careers"):
        with patch.object(fetchers, "_get_text", return_value=html):
            return fetchers.fetch_jobs("webpage", url, fetch_filter)

    def test_vyomic_titles_come_from_the_card_headings(self):
        jobs = self.read(fixture_text("webpage_vyomic_careers.html"), "heading:^Apply Now$",
                         "https://www.vyomic.space/careers")
        self.assertEqual(len(jobs), 19)
        self.assertEqual(jobs[0].title, "GNSS Signal Design / Waveform Engineer")
        self.assertEqual(jobs[0].url, "https://www.vyomic.space/job-listings/gnss-signal-design-waveform-engineer")
        self.assertEqual(jobs[0].external_id, jobs[0].url)
        self.assertEqual(jobs[1].title, "Navigation Lead / Engineer")
        self.assertNotIn("Apply Now", [j.title for j in jobs])
        self.assertEqual(len({j.title for j in jobs}), 19, "every job has its own title")
        self.assertTrue(all("/job-listings/" in j.url for j in jobs), "menu and footer links are left out")

    def test_without_the_option_the_old_behaviour_stays(self):
        jobs = self.read(fixture_text("webpage_vyomic_careers.html"), "^Apply Now$",
                         "https://www.vyomic.space/careers")
        self.assertEqual(len(jobs), 19)
        self.assertEqual({j.title for j in jobs}, {"Apply Now"})
        # a Cognizant-style filter: titles are the link texts, as before
        html = '<h2>GenC</h2><a href="/apply">Apply now for GenC 2027</a><a href="/about">About</a>'
        jobs = self.read(html, "apply|register|drive|batch")
        self.assertEqual([(j.title, j.url) for j in jobs], [("Apply now for GenC 2027", "https://site.test/apply")])

    def test_a_job_without_its_own_heading_gets_a_title_from_its_address(self):
        html = ('<h3>Flight Software Engineer</h3><a href="/jobs/flight-software-engineer">Apply Now</a>'
                '<a href="/jobs/rf_engineer-2.html">Apply Now</a>'  # no heading of its own
                '<a href="/jobs/flight-software-engineer">Apply Now</a>')  # same job twice
        jobs = self.read(html, "heading:Apply")
        self.assertEqual([j.title for j in jobs], ["Flight Software Engineer", "Rf Engineer"])

    def test_heading_inside_the_link_is_used(self):
        # WordPress "WP Job Openings" cards (Aequs): the whole card is the link, its <h2> holds the job name
        html = ('<h2>Open positions</h2>'
                '<a href="https://www.aequs.com/jobs/engineer-lead/" class="awsm-job-item"><h2 class="awsm-job-post-title">'
                '\n Engineer / Lead Engineer \u2013 Project Management </h2><span>Full Time</span>'
                '<span>Belagavi (Belgaum)</span><span>More Details</span></a>')
        jobs = self.read(html, "heading:More Details$", "https://www.aequs.com/careers/")
        self.assertEqual([(j.title, j.url) for j in jobs],
                         [("Engineer / Lead Engineer \u2013 Project Management", "https://www.aequs.com/jobs/engineer-lead/")])

    def test_heading_option_without_a_regex_takes_every_link(self):
        html = '<h4>Mechanical Lead</h4><a href="/j/1">Details</a><a href="mailto:hr@x.test">Mail</a>'
        jobs = self.read(html, "heading:")
        self.assertEqual([j.title for j in jobs], ["Mechanical Lead"])

    def test_title_from_address_edge_cases(self):
        self.assertEqual(fetchers._title_from_address("https://x.test/a/space%20regulatory-engineer/"),
                         "Space Regulatory Engineer")
        self.assertEqual(fetchers._title_from_address("https://x.test/"), "")
        self.assertEqual(fetchers._title_from_address("https://x.test/2026"), "2026")


class KekaTests(unittest.TestCase):
    def read(self, data, fetch_filter=None):
        with patch.object(fetchers, "_get_json", return_value=data) as get:
            jobs = fetchers.fetch_jobs("keka", "sarlaaviation.keka.com", fetch_filter)
        return jobs, get

    def test_real_jobs_are_normalised(self):
        jobs, get = self.read(fixture_json("keka_active_jobs.json"))
        self.assertEqual(get.call_args.args[0], "https://sarlaaviation.keka.com/careers/api/jobs/default/active")
        self.assertEqual(len(jobs), 4)
        first = jobs[0]
        self.assertEqual(first.external_id, "60001")
        self.assertEqual(first.title, "Graduate Engineering Trainee - Guidance and Navigation Controls")
        self.assertEqual(first.location, "Bangalore, KA, India")
        self.assertEqual(first.url, "https://sarlaaviation.keka.com/careers/jobdetails/60001")
        self.assertEqual(fetchers.parse_posted(first.posted_at),
                         datetime(2026, 9, 21, 9, 34, 11, 697000, tzinfo=timezone.utc))
        # two-digit fractions of a second are read too
        self.assertIsNotNone(fetchers.parse_posted(jobs[1].posted_at))
        self.assertEqual(jobs[3].location, "")

    def test_india_filter_keeps_indian_places_and_drops_jobs_without_a_place(self):
        data = fixture_json("keka_active_jobs.json") + [
            {"id": 7, "title": "Sales Lead", "jobLocations": [{"city": "Dubai", "countryName": "UAE"}]},
            {"id": 8, "title": "Analyst", "jobLocations": [{"name": "Pune", "city": "", "countryName": ""}]},
        ]
        jobs, _ = self.read(data, "India")
        self.assertEqual([j.external_id for j in jobs], ["60001", "59602", "54587", "8"])
        self.assertEqual(jobs[-1].location, "Pune")

    def test_empty_list_and_server_error(self):
        self.assertEqual(self.read([])[0], [])
        self.assertEqual(self.read(None)[0], [])
        failing = MagicMock(status_code=500, headers={})
        failing.raise_for_status.side_effect = RuntimeError("500 server error")
        with patch.object(fetchers.requests, "get", return_value=failing):
            with self.assertRaises(RuntimeError):
                fetchers.fetch_jobs("keka", "x.keka.com")


class WorkableTests(unittest.TestCase):
    def read(self, data, fetch_filter=None, slug="570068"):
        with patch.object(fetchers, "_get_json", return_value=data) as get:
            jobs = fetchers.fetch_jobs("workable", slug, fetch_filter)
        return jobs, get

    def test_real_account_is_normalised(self):
        data = fixture_json("workable_widget_account.json")
        jobs, get = self.read(data, "India")
        self.assertEqual(get.call_args.args[0], "https://apply.workable.com/api/v1/widget/accounts/570068")
        self.assertEqual(len(jobs), len(data["jobs"]))
        first = jobs[0]
        self.assertEqual(first.external_id, "763A530542")
        self.assertEqual(first.title, "C++ Software Developer")
        self.assertEqual(first.location, "Bengaluru, Karnataka, India")
        self.assertEqual(first.url, "https://apply.workable.com/j/763A530542")
        self.assertEqual(fetchers.parse_posted(first.posted_at), datetime(2026, 9, 7, tzinfo=timezone.utc))

    def test_filter_old_style_location_remote_and_missing_code(self):
        data = {"jobs": [
            {"title": "Antenna Engineer", "shortcode": "A1", "city": "Hyderabad", "state": "Telangana",
             "country": "India", "published_on": "2026-12-20"},
            {"title": "Field Engineer", "shortcode": "B2", "locations": [
                {"city": "Austin", "region": "Texas", "country": "United States", "hidden": False}]},
            {"title": "Writer", "shortcode": "C3", "telecommuting": True, "locations": []},
            {"title": "No code", "locations": [{"city": "Pune", "country": "India"}]},
        ]}
        jobs, _ = self.read(data)
        self.assertEqual([(j.external_id, j.location) for j in jobs],
                         [("A1", "Hyderabad, Telangana, India"), ("B2", "Austin, Texas, United States"),
                          ("C3", "Remote")])
        jobs, _ = self.read(data, "India")
        self.assertEqual([j.external_id for j in jobs], ["A1"])

    def test_account_without_jobs(self):
        self.assertEqual(self.read({"name": "X", "jobs": []})[0], [])
        self.assertEqual(self.read({})[0], [])


if __name__ == "__main__":
    unittest.main()

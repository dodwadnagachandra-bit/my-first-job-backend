import logging
from datetime import datetime, timezone

from .models import Job

log = logging.getLogger("watcher")

PAGE_SIZE = 1000
CHUNK_SIZE = 25  # ids travel inside the web address of the request, and PSU ids are long links
ALERT_MAX_AGE_HOURS = 48  # a waiting alert older than this is dropped instead of sent (e.g. after a long outage)
QUEUE_BATCH_SIZE = 500  # (user, job) pairs per queue_email_alerts call
LOGO_BUCKET = "company-logos"  # public Storage bucket of the company logos (migration step 20)
MAX_JOBS_PER_EMAIL = 100  # jobs in one alert email (= notifier.MAX_JOBS); the rest wait for the user's next email


class SupabaseRepository:
    def __init__(self, client):
        self.client = client
        # True once check_alert_claims() found the alert queue (database/migration_step14_workday_edge.sql).
        # False = the old way: this run alerts the jobs it found itself, and saves rows without notified_at.
        self.alert_claims = False

    def check_alert_claims(self):
        """Is the alert queue (jobs.notified_at) there? Sets and returns self.alert_claims."""
        try:
            self.client.table("jobs").select("notified_at").limit(1).execute()
            self.alert_claims = True
        except Exception as error:
            log.warning("Alert queue not available (%s: %s). Is database/migration_step14_workday_edge.sql "
                        "applied? This run alerts only the jobs it finds itself.", type(error).__name__, error)
            self.alert_claims = False
        return self.alert_claims

    def claim_job_alerts(self, max_age_hours=ALERT_MAX_AGE_HOURS):
        """Takes every waiting alert (jobs with notified_at NULL, found by any checker: this run, another run or the
        Supabase Edge checker) and marks it sent, in one database step, so two runs never send the same job.
        Returns [(company_id, company_name, Job)] of the open ones, oldest company name first."""
        args = {"p_max_age_hours": max_age_hours}
        try:
            # One JSON array (migration step 18): PostgREST's row limit (1000) cannot cut off claimed jobs.
            rows = self.client.rpc("claim_job_alerts_json", args).execute().data
            if not isinstance(rows, list):
                raise ValueError(f"unexpected answer {type(rows).__name__}")
        except Exception as error:
            # Safe: whatever the JSON call already claimed is marked, so the old call cannot hand it out again.
            log.warning("claim_job_alerts_json not usable (%s: %s); using claim_job_alerts. Is "
                        "database/migration_step18_user_emails.sql applied?", type(error).__name__, error)
            rows = self.client.rpc("claim_job_alerts", args).execute().data or []
        return [(row["company_id"], row["company_name"], _job_from_row(row)) for row in rows]

    def get_active_companies(self):
        response = self.client.table("companies").select("*").eq("active", True).execute()
        return response.data

    def get_open_job_ids(self, company_id):
        return {row["external_id"] for row in self._all_rows(
            lambda: self.client.table("jobs").select("external_id").eq("company_id", company_id).eq("is_open", True))}

    def get_open_jobs(self, company_id):
        """The company's open jobs: external_id -> {posted_at, alert_queued_at} (alert_queued_at = when its alert
        started waiting; None for jobs of a first check, and for all jobs without the alert queue)."""
        columns = "external_id,posted_at" + (",alert_queued_at" if self.alert_claims else "")
        rows = self._all_rows(lambda: self.client.table("jobs").select(columns).eq("company_id", company_id)
                              .eq("is_open", True).order("external_id"))
        return {row["external_id"]: {"posted_at": row["posted_at"], "alert_queued_at": row.get("alert_queued_at")}
                for row in rows}

    def get_notices(self, company_id):
        """Every stored notice of a government company, also closed ones: external_id -> row."""
        return {row["external_id"]: row for row in self._all_rows(
            lambda: self.client.table("jobs").select("external_id,is_open,details,last_date").eq("company_id", company_id)
            .order("external_id"))}

    def _all_rows(self, query):
        """The database gives at most PAGE_SIZE rows at a time, so ask until there are no more."""
        rows = []
        while True:
            page = query().range(len(rows), len(rows) + PAGE_SIZE - 1).execute().data
            rows.extend(page)
            if len(page) < PAGE_SIZE:
                return rows

    def save_jobs(self, company_id, jobs, with_details=False, alert_ids=()):
        """with_details (government notices) also saves details and last_date, for every row, even when empty.

        alert_ids: external ids whose alert is still to be sent. With the alert queue on, those rows get
        notified_at = NULL (claim_job_alerts hands them out). The other rows are saved WITHOUT notified_at: a new
        row then gets the column default now() (= already announced, e.g. a first check) and an existing row keeps
        its value. The two kinds go in separate requests, because one request must have the same columns per row.
        """
        if not jobs:
            return
        waiting = set(alert_ids) if self.alert_claims else set()
        groups = {True: [], False: []}
        for job in jobs:
            row = {
                "company_id": company_id,
                "external_id": job.external_id,
                "title": job.title,
                "location": job.location,
                "apply_url": job.url,
                "posted_at": job.posted_at,
                "is_open": True,
            }
            if with_details:
                row.update(details=job.details or None, last_date=job.last_date or None)
            alert = job.external_id in waiting
            if alert:
                row["notified_at"] = None
            groups[alert].append(row)
        for rows in (groups[False], groups[True]):
            if rows:
                self.client.table("jobs").upsert(rows, on_conflict="company_id,external_id").execute()

    def mark_closed(self, company_id, external_ids):
        ids = list(external_ids)
        for i in range(0, len(ids), CHUNK_SIZE):
            chunk = ids[i : i + CHUNK_SIZE]
            (
                self.client.table("jobs")
                .update({"is_open": False})
                .eq("company_id", company_id)
                .in_("external_id", chunk)
                .execute()
            )

    def mark_checked(self, company_id):
        now = datetime.now(timezone.utc).isoformat()
        self.client.table("companies").update({"last_checked_at": now}).eq("id", company_id).execute()

    # Push alerts (database/migration_step11_push_tokens.sql). The secret key bypasses row-level security.
    def get_company_watchers(self, company_ids):
        """company_id -> set of user_ids who ticked that company in the app (table user_companies)."""
        ids = sorted({str(company_id) for company_id in company_ids if company_id})
        watchers = {}
        for i in range(0, len(ids), CHUNK_SIZE):
            chunk = ids[i : i + CHUNK_SIZE]
            rows = self._all_rows(
                lambda: self.client.table("user_companies").select("user_id,company_id").in_("company_id", chunk)
                .order("company_id").order("user_id"))
            for row in rows:
                watchers.setdefault(row["company_id"], set()).add(row["user_id"])
        return watchers

    def get_keyword_watchers(self):
        """user_id -> list of role keywords the user follows at any company (table user_keywords, max 20 each)."""
        rows = self._all_rows(
            lambda: self.client.table("user_keywords").select("user_id,keyword").order("user_id").order("keyword"))
        keywords = {}
        for row in rows:
            keywords.setdefault(row["user_id"], []).append(row["keyword"])
        return keywords

    def get_push_tokens(self, user_ids):
        """Rows {token, user_id} of these users' phones (table push_tokens)."""
        ids = sorted({str(user_id) for user_id in user_ids if user_id})
        tokens = []
        for i in range(0, len(ids), CHUNK_SIZE):
            chunk = ids[i : i + CHUNK_SIZE]
            tokens.extend(self._all_rows(
                lambda: self.client.table("push_tokens").select("token,user_id").in_("user_id", chunk).order("token")))
        return tokens

    def get_job_ids(self, pairs):
        """Primary keys of stored jobs: {(company_id, external_id): jobs.id} for the given pairs (push alerts put
        them into the notification). Pairs not found are simply missing from the answer."""
        by_company = {}
        for company_id, external_id in pairs:
            if company_id and external_id:
                by_company.setdefault(str(company_id), set()).add(str(external_id))
        found = {}
        for company_id in sorted(by_company):
            external_ids = sorted(by_company[company_id])
            for i in range(0, len(external_ids), CHUNK_SIZE):  # ids travel in the web address; PSU ids are links
                chunk = external_ids[i : i + CHUNK_SIZE]
                rows = (self.client.table("jobs").select("id,external_id").eq("company_id", company_id)
                        .in_("external_id", chunk).execute().data or [])
                for row in rows:
                    if row.get("id") and row.get("external_id") in by_company[company_id]:
                        found[(company_id, row["external_id"])] = str(row["id"])
        return found

    def delete_push_tokens(self, tokens):
        """Removes phones that Expo says no longer exist (app uninstalled)."""
        tokens = sorted(set(tokens))
        for i in range(0, len(tokens), CHUNK_SIZE):
            self.client.table("push_tokens").delete().in_("token", tokens[i : i + CHUNK_SIZE]).execute()

    # Per-user alert emails (database/migration_step18_user_emails.sql). Only through the database functions.
    def queue_email_alerts(self, items):
        """Adds (user, job) pairs to the email queue. items: [{user_id, company_id, external_id}].
        The database keeps only users with email alerts on and open jobs. Returns how many were added."""
        items = list(items)
        added = 0
        for i in range(0, len(items), QUEUE_BATCH_SIZE):  # the pairs travel in the request body
            chunk = items[i : i + QUEUE_BATCH_SIZE]
            added += self.client.rpc("queue_email_alerts", {"p_items": chunk}).execute().data or 0
        return added

    def claim_email_batches(self, cooldown_minutes, daily_limit, max_emails, max_age_hours=ALERT_MAX_AGE_HOURS,
                            max_jobs=MAX_JOBS_PER_EMAIL):
        """Takes the alert emails due now, in one database step shared by every run (one email per user per
        cooldown_minutes, at most daily_limit in 24 hours, at most max_emails now, at most max_jobs jobs each).
        The database answers one row per email with its jobs as a JSON array (no row limit can cut it).
        Returns [{batch_id, user_id, email, jobs: [(company_name, Job)], jobs_left}], one per email, jobs grouped
        by company; jobs_left = the user's jobs still waiting for their next email."""
        rows = self.client.rpc("claim_user_email_batches", {
            "p_cooldown_minutes": cooldown_minutes, "p_daily_cap": daily_limit, "p_max_age_hours": max_age_hours,
            "p_max_batches": max_emails, "p_max_jobs": max_jobs}).execute().data or []
        return [
            {"batch_id": row["batch_id"], "user_id": row["user_id"], "email": row.get("email"),
             "jobs": [(job["company_name"], _job_from_row(job)) for job in row.get("jobs") or []],
             "jobs_left": row.get("jobs_left") or 0}
            for row in rows
        ]

    def finish_email_batch(self, batch_id, outcome):
        """outcome 'sent' (jobs leave the queue), 'failed' (they wait for the user's next turn) or 'skipped'
        (not tried; they go back at once). Returns False when the batch was already finished."""
        answer = self.client.rpc("finish_user_email_batch", {"p_batch_id": batch_id, "p_outcome": outcome}).execute()
        return answer.data is True

    # Company logos (database/migration_step20_company_logos.sql, code/fetch_logos.py).
    def get_logo_companies(self, redo=False):
        """Active companies with a website: [{id, name, website, logo_url}], by name. Without redo only those that
        have no logo yet."""
        def query():
            q = (self.client.table("companies").select("id,name,website,logo_url").eq("active", True)
                 .not_.is_("website", "null"))
            if not redo:
                q = q.is_("logo_url", "null")
            return q.order("name").order("id")
        return self._all_rows(query)

    def upload_logo(self, path, data, content_type):
        """Stores (or replaces) one file in the public Storage bucket "company-logos"."""
        self.client.storage.from_(LOGO_BUCKET).upload(
            path, data, {"content-type": content_type, "cache-control": "86400", "upsert": "true"})

    def remove_logos(self, paths):
        """Deletes files from the logo bucket (names that do not exist are simply skipped by Storage)."""
        if paths:
            self.client.storage.from_(LOGO_BUCKET).remove(list(paths))

    def set_logo_url(self, company_id, logo_url):
        self.client.table("companies").update({"logo_url": logo_url}).eq("id", company_id).execute()


def _job_from_row(row):
    """A Job from a claim row (columns of the jobs table under the names the claim functions give them)."""
    return Job(external_id=row["external_id"], title=row.get("title") or "", location=row.get("location") or "",
               url=row.get("apply_url") or "", posted_at=row.get("posted_at"), details=row.get("details"),
               last_date=row.get("last_date"))


def create_repository(url, key):
    from supabase import create_client

    return SupabaseRepository(create_client(url, key))

import logging
from datetime import datetime, timezone

from .models import Job

log = logging.getLogger("watcher")

PAGE_SIZE = 1000
CHUNK_SIZE = 25  # ids travel inside the web address of the request, and PSU ids are long links
ALERT_MAX_AGE_HOURS = 48  # a waiting alert older than this is dropped instead of sent (e.g. after a long outage)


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
        rows = self.client.rpc("claim_job_alerts", {"p_max_age_hours": max_age_hours}).execute().data or []
        return [
            (row["company_id"], row["company_name"],
             Job(external_id=row["external_id"], title=row.get("title") or "", location=row.get("location") or "",
                 url=row.get("apply_url") or "", posted_at=row.get("posted_at"), details=row.get("details"),
                 last_date=row.get("last_date")))
            for row in rows
        ]

    def get_active_companies(self):
        response = self.client.table("companies").select("*").eq("active", True).execute()
        return response.data

    def get_open_job_ids(self, company_id):
        return {row["external_id"] for row in self._all_rows(
            lambda: self.client.table("jobs").select("external_id").eq("company_id", company_id).eq("is_open", True))}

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

    def delete_push_tokens(self, tokens):
        """Removes phones that Expo says no longer exist (app uninstalled)."""
        tokens = sorted(set(tokens))
        for i in range(0, len(tokens), CHUNK_SIZE):
            self.client.table("push_tokens").delete().in_("token", tokens[i : i + CHUNK_SIZE]).execute()


def create_repository(url, key):
    from supabase import create_client

    return SupabaseRepository(create_client(url, key))

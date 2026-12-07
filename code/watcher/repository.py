from datetime import datetime, timezone

PAGE_SIZE = 1000
CHUNK_SIZE = 25  # ids travel inside the web address of the request, and PSU ids are long links


class SupabaseRepository:
    def __init__(self, client):
        self.client = client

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

    def save_jobs(self, company_id, jobs, with_details=False):
        """with_details (government notices) also saves details and last_date, for every row, even when empty."""
        if not jobs:
            return
        rows = []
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
            rows.append(row)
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

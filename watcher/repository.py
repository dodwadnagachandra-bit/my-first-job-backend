from datetime import datetime, timezone

PAGE_SIZE = 1000
CHUNK_SIZE = 100


class SupabaseRepository:
    def __init__(self, client):
        self.client = client

    def get_active_companies(self):
        response = self.client.table("companies").select("*").eq("active", True).execute()
        return response.data

    def get_open_job_ids(self, company_id):
        ids = set()
        start = 0
        while True:
            response = (
                self.client.table("jobs")
                .select("external_id")
                .eq("company_id", company_id)
                .eq("is_open", True)
                .range(start, start + PAGE_SIZE - 1)
                .execute()
            )
            rows = response.data
            ids.update(row["external_id"] for row in rows)
            if len(rows) < PAGE_SIZE:
                break
            start += PAGE_SIZE
        return ids

    def save_jobs(self, company_id, jobs):
        if not jobs:
            return
        rows = [
            {
                "company_id": company_id,
                "external_id": job.external_id,
                "title": job.title,
                "location": job.location,
                "apply_url": job.url,
                "posted_at": job.posted_at,
                "is_open": True,
            }
            for job in jobs
        ]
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


def create_repository(url, key):
    from supabase import create_client

    return SupabaseRepository(create_client(url, key))

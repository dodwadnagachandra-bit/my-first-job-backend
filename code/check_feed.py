import sys

from datetime import datetime, timedelta, timezone

from watcher.fetchers import DEFAULT_MAX_AGE_DAYS, fetch_jobs, filter_recent


def main():
    if len(sys.argv) < 3:
        print("Usage: python code/check_feed.py <ats_type> <slug> [filter] [days]")
        print("Example: python code/check_feed.py eightfold careers.qualcomm.com/qualcomm.com India")
        return
    ats_type = sys.argv[1]
    slug = sys.argv[2]
    fetch_filter = sys.argv[3] if len(sys.argv) > 3 else None

    max_age_days = int(sys.argv[4]) if len(sys.argv) > 4 else DEFAULT_MAX_AGE_DAYS
    now = datetime.now(timezone.utc)
    raw = fetch_jobs(ats_type, slug, fetch_filter, now - timedelta(days=max_age_days))
    jobs = filter_recent(raw, max_age_days, now)
    print(f"Read {len(raw)} jobs; {len(jobs)} were posted in the last {max_age_days} days")
    for job in jobs[:5]:
        print(f"- {job.title} | {job.location} | {job.url}")


if __name__ == "__main__":
    main()

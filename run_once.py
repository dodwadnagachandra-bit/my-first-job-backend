import logging

from watcher.checker import run_all
from watcher.config import load_settings
from watcher.repository import create_repository


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    url, key, max_age_days = load_settings()
    repo = create_repository(url, key)
    summary = run_all(repo, max_age_days=max_age_days)
    print(f"Looking at jobs posted in the last {max_age_days} days")
    print(
        f"Checked {summary['checked']} companies, "
        f"{summary['failed']} failed, {len(summary['new_jobs'])} new jobs"
    )
    for company_name, job in summary["new_jobs"]:
        print(f"  NEW: {company_name} - {job.title} ({job.location}) {job.url}")


if __name__ == "__main__":
    main()

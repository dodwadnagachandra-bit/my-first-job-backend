from dataclasses import dataclass, field
from typing import Optional


@dataclass(frozen=True)
class Job:
    external_id: str
    title: str
    location: str
    url: str
    posted_at: Optional[str] = None
    details: Optional[str] = None  # short summary of a government notice (psu only)
    last_date: Optional[str] = None  # last date to apply, 'YYYY-MM-DD' (psu only)
    dated: Optional[str] = None  # the newest date the list shows for a notice, 'YYYY-MM-DD' (psu only). Not saved.
    # True when the reader could not confirm the job passes its filter (Workday 'N Locations' job whose page was not
    # read). The detector never adds or announces such a job; it only keeps an already stored one open. Not saved.
    unverified: bool = False
    # The stored row's primary key (jobs.id), only known after saving: push alerts put it into the notification so
    # the app can show exactly these jobs (watcher/push.py). Not saved, not compared.
    db_id: Optional[str] = field(default=None, compare=False)

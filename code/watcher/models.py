from dataclasses import dataclass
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

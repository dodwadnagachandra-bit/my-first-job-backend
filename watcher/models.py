from dataclasses import dataclass
from typing import Optional


@dataclass(frozen=True)
class Job:
    external_id: str
    title: str
    location: str
    url: str
    posted_at: Optional[str] = None

from dataclasses import dataclass, field


@dataclass
class CheckResult:
    to_store: list = field(default_factory=list)
    to_notify: list = field(default_factory=list)
    closed_ids: set = field(default_factory=set)
    is_baseline: bool = False
    suspicious_empty: bool = False


def compare(previous_ids, fetched, is_first_check, allow_empty=False):
    fetched_ids = {job.external_id for job in fetched}

    if is_first_check:
        return CheckResult(to_store=list(fetched), is_baseline=True)

    if not fetched and previous_ids and not allow_empty:
        return CheckResult(suspicious_empty=True)

    new_jobs = [job for job in fetched if job.external_id not in previous_ids]
    closed_ids = previous_ids - fetched_ids
    return CheckResult(to_store=new_jobs, to_notify=new_jobs, closed_ids=closed_ids)

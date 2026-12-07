// New / closed rules: a port of compare() in code/watcher/detector.py.
// First check: store the jobs WITHOUT alerting. A completely empty feed is not "everything closed".
// Unverified jobs (Workday "N Locations" job whose page was not read) are never stored or alerted; they only
// keep a stored one open.
import type { Job } from "./workday.ts";

export interface CheckResult {
  toStore: Job[];
  toNotify: Job[];
  closedIds: Set<string>;
  isBaseline: boolean;
  suspiciousEmpty: boolean;
}

export function compare(
  previousIds: Set<string>,
  fetched: Job[],
  isFirstCheck: boolean,
  allowEmpty = false,
): CheckResult {
  const fetchedIds = new Set(fetched.map((job) => job.external_id));
  const verified = fetched.filter((job) => !job.unverified);
  const empty = { toStore: [], toNotify: [], closedIds: new Set<string>(), isBaseline: false, suspiciousEmpty: false };

  if (isFirstCheck) return { ...empty, toStore: verified, isBaseline: true };

  if (fetched.length === 0 && previousIds.size > 0 && !allowEmpty) return { ...empty, suspiciousEmpty: true };

  const newJobs = verified.filter((job) => !previousIds.has(job.external_id));
  const closedIds = new Set([...previousIds].filter((id) => !fetchedIds.has(id)));
  return { ...empty, toStore: newJobs, toNotify: newJobs, closedIds };
}

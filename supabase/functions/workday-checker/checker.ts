// The Edge checker's run: takes the most overdue Workday companies one at a time and checks each like
// check_company in code/watcher/checker.py, within a time budget, then answers with a small JSON summary.
//
// Full check (the job list read from the top to the end): exactly the Python rules (detector.ts), then
// last_checked_at + edge_checked_at are set, so the PC skips this company for a while.
// A scan that did not cover the whole list from the top never closes jobs and never sets last_checked_at
// (closing needs the whole list); it only saves the new verified jobs it saw, for alerting (not on a first check).
// * Too big: started from the top with (nearly) the whole call's time and still cut short. The company gets
//   edge_too_big = true and edge_resume_offset, so later calls go on from there (a big company is covered in
//   2-3 calls). Only such companies wait PC_WAIT_MINUTES after a PC check (migration step 14).
// * Cut short because it started late in a call: no offset is saved and edge_tried_at is cleared, so the next
//   call takes it again soon, from the top, with the whole budget.
// * Resumed scan (from edge_resume_offset): the offset moves on; at the end of the list it goes back to the top.
// A full check clears edge_too_big and the offset.
import { compare } from "./detector.ts";
import type { CheckerDb, Company } from "./db.ts";
import { type Clock, makeWorkdayDeps, type RunState } from "./http.ts";
import {
  DEFAULT_MAX_AGE_DAYS,
  errorText,
  fetchWorkday,
  filterRecent,
  RateLimitedError,
  type WorkdayDeps,
} from "./workday.ts";

export const START_LIMIT_MS = 70_000; // no new company after this
export const FETCH_DEADLINE_MS = 90_000; // no Workday request after this (saving takes a few more seconds)
// A company started this soon after the call began has (nearly) the whole budget (80+ s of the 90 s); if such a
// scan from the top is cut short, the company is really too big for one call.
export const FULL_BUDGET_START_MS = 10_000;
export const MIN_AGE_MINUTES = 25; // a company is due again this long after its last check or try
// ...but a TOO BIG company the PC checked last waits this long (the PC checks every 30 min, so while it is on
// the two never read the same big company at once; see migration step 14)
export const PC_WAIT_MINUTES = 40;
export const MAX_COMPANIES = 25; // safety limit per call

export interface CompanyReport {
  name: string;
  status: "checked" | "partial" | "cut_short" | "skipped_first_check" | "suspicious_empty" | "failed";
  new_jobs: number;
  closed: number;
  seconds: number;
  next_offset?: number | null;
  error?: string;
}

export interface Summary {
  checked: number;
  partial: number;
  failed: number;
  new_jobs: number;
  rate_limited: boolean;
  seconds: number;
  companies: CompanyReport[];
}

export interface RunOptions {
  maxAgeDays?: number;
  startLimitMs?: number;
  fetchDeadlineMs?: number;
  minAgeMinutes?: number;
  maxCompanies?: number;
  fullBudgetStartMs?: number;
}

/**
 * Checks one company. Throws when its list could not be read (the run counts it as failed).
 * fullBudget: the company was started early in the call, so a cut-short scan from the top means "too big".
 */
export async function checkCompany(
  company: Company,
  db: CheckerDb,
  deps: WorkdayDeps,
  maxAgeDays = DEFAULT_MAX_AGE_DAYS,
  fullBudget = true,
): Promise<Omit<CompanyReport, "name" | "seconds">> {
  const now = deps.now();
  const cutoff = new Date(now.getTime() - maxAgeDays * 86_400_000);
  const previousIds = await db.openJobIds(company.id);
  const startOffset = Math.max(0, company.edge_resume_offset ?? 0);
  const scan = await fetchWorkday(
    company.ats_slug, company.fetch_filter, cutoff, previousIds, deps, startOffset);
  const fetched = filterRecent(scan.jobs, maxAgeDays, now);
  const isFirstCheck = company.last_checked_at === null || company.last_checked_at === undefined;

  if (scan.complete && startOffset === 0) {
    // An empty list of RECENT jobs is normal (old jobs age out). Only a completely empty feed is suspicious.
    const result = compare(previousIds, fetched, isFirstCheck, scan.jobs.length > 0);
    if (result.suspiciousEmpty) {
      deps.log(`${company.name} returned no jobs but had some before; skipping`);
      return { status: "suspicious_empty", new_jobs: 0, closed: 0 };
    }
    await db.saveJobs(company.id, result.toStore, !result.isBaseline);
    await db.markClosed(company.id, result.closedIds);
    await db.markChecked(company.id);
    return { status: "checked", new_jobs: result.toNotify.length, closed: result.closedIds.size };
  }

  // Not the whole list from the top: save only new verified jobs (not on a first check), close nothing.
  const newJobs = isFirstCheck
    ? []
    : fetched.filter((job) => !job.unverified && !previousIds.has(job.external_id));
  await db.saveJobs(company.id, newJobs, true);

  if (startOffset === 0 && !fullBudget) {
    // Started late in the call: not a sign of a big company. Free it for the next call, from the top.
    deps.log(`${company.name}: started late and cut short; next call tries it again from the top`);
    await db.updateCompany(company.id, { edge_tried_at: null });
    return { status: "cut_short", new_jobs: newJobs.length, closed: 0 };
  }
  if (startOffset === 0) {
    // Had (nearly) the whole call and still did not finish: too big for one call.
    if (isFirstCheck) {
      deps.log(`${company.name}: first check did not fit in one run; left for the PC`);
      await db.updateCompany(company.id, { edge_too_big: true });
      return { status: "skipped_first_check", new_jobs: 0, closed: 0 };
    }
    await db.updateCompany(company.id, { edge_too_big: true, edge_resume_offset: scan.nextOffset });
    return { status: "partial", new_jobs: newJobs.length, closed: 0, next_offset: scan.nextOffset };
  }
  // A resumed scan: go on next time, or from the top after the end of the list.
  const nextOffset = scan.complete ? null : scan.nextOffset;
  await db.updateCompany(company.id, { edge_resume_offset: nextOffset });
  return { status: "partial", new_jobs: newJobs.length, closed: 0, next_offset: nextOffset };
}

/** One call of the Edge Function: overdue companies one after another until the time budget is used. */
export async function runChecker(
  db: CheckerDb,
  clock: Clock,
  makeDeps: (state: RunState) => WorkdayDeps,
  options: RunOptions = {},
): Promise<Summary> {
  const started = clock.now();
  const startLimit = started + (options.startLimitMs ?? START_LIMIT_MS);
  const state: RunState = { deadline: started + (options.fetchDeadlineMs ?? FETCH_DEADLINE_MS), rateLimited: false };
  const deps = makeDeps(state);
  const summary: Summary = {
    checked: 0, partial: 0, failed: 0, new_jobs: 0, rate_limited: false, seconds: 0, companies: [],
  };
  const maxCompanies = options.maxCompanies ?? MAX_COMPANIES;

  while (clock.now() < startLimit && !state.rateLimited && summary.companies.length < maxCompanies) {
    const company = await db.nextCompany(options.minAgeMinutes ?? MIN_AGE_MINUTES, PC_WAIT_MINUTES);
    if (!company) break; // nothing is due
    const began = clock.now();
    const fullBudget = began - started <= (options.fullBudgetStartMs ?? FULL_BUDGET_START_MS);
    let report: CompanyReport;
    try {
      const result = await checkCompany(company, db, deps, options.maxAgeDays ?? DEFAULT_MAX_AGE_DAYS, fullBudget);
      report = { name: company.name, ...result, seconds: 0 };
      if (result.status === "checked") summary.checked += 1;
      if (result.status === "partial") summary.partial += 1;
      summary.new_jobs += result.new_jobs;
    } catch (error) {
      // Like the PC: one failing company does not stop the others (except a 429, see below).
      deps.log(`Failed to check ${company.name}: ${errorText(error)}`);
      report = { name: company.name, status: "failed", new_jobs: 0, closed: 0, seconds: 0, error: errorText(error) };
      summary.failed += 1;
      if (error instanceof RateLimitedError) state.rateLimited = true;
    }
    report.seconds = Math.round((clock.now() - began) / 100) / 10;
    deps.log(`${report.name}: ${report.status}, ${report.new_jobs} new, ${report.closed} closed, ${report.seconds} s`);
    summary.companies.push(report);
  }
  if (state.rateLimited) deps.log("Workday is limiting us (429); no more companies in this run");
  summary.rate_limited = state.rateLimited;
  summary.seconds = Math.round((clock.now() - started) / 100) / 10;
  return summary;
}

function json(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

export interface HandlerEnv {
  get(name: string): string | undefined;
}

/**
 * The HTTP entry point. Only POST with header x-checker-secret = the Vault secret (only the pg_cron timer
 * has it) starts a run; everything else gets 401/405 without touching Workday.
 */
export async function handleRequest(
  request: Request,
  env: HandlerEnv,
  makeDb: (url: string, key: string) => CheckerDb,
  clock: Clock,
  makeDeps: (state: RunState) => WorkdayDeps = (state) => makeWorkdayDeps(state, fetch, clock),
): Promise<Response> {
  if (request.method !== "POST") return json(405, { error: "use POST" });
  const secret = request.headers.get("x-checker-secret") ?? "";
  if (secret.length < 32 || secret.length > 200) return json(401, { error: "not allowed" });
  const url = env.get("SUPABASE_URL");
  const key = env.get("SUPABASE_SERVICE_ROLE_KEY");
  if (!url || !key) return json(500, { error: "SUPABASE_URL or SUPABASE_SERVICE_ROLE_KEY missing" });
  const db = makeDb(url, key);
  try {
    if (!(await db.secretOk(secret))) return json(401, { error: "not allowed" });
  } catch (error) {
    console.error(`Could not check the secret: ${errorText(error)}`);
    return json(500, { error: "could not check the secret" });
  }
  try {
    const summary = await runChecker(db, clock, makeDeps);
    console.log(`Summary: ${JSON.stringify({ ...summary, companies: summary.companies.length })}`);
    return json(200, summary);
  } catch (error) {
    // e.g. the database could not give the next company
    console.error(`Run failed: ${errorText(error)}`);
    return json(500, { error: "run failed" });
  }
}

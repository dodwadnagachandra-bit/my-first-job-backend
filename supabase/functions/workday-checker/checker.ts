// The Edge checker's run: takes the most overdue Workday companies one at a time and checks each like
// check_company in code/watcher/checker.py, within a time budget, then answers with a small JSON summary.
//
// One-call full check (the job list read from the top to the end in this call): exactly the Python rules
// (detector.ts), then last_checked_at + edge_checked_at are set, so the PC skips this company for a while.
// * Cut short because it started late in a call (and not "too big"): only the new verified jobs it saw are saved
//   (for alerting; not on a first check), edge_tried_at is cleared, so the next call takes it again from the top.
// * Too big (started early in a call and still cut short, or already marked edge_too_big): the company is read
//   in a PASS over several calls (migration step 16). Each call saves the new verified jobs it saw at once (for
//   alerting; on a first check without alerts, as a baseline) and adds the ids it saw to the pass in the database
//   (workday_edge_pass_save). The next call goes on one page BEFORE where the last one stopped (a job pulled up
//   across the page boundary in between is still seen). When a call reaches the end of the list the database ends
//   the pass (workday_edge_pass_finish): like a full check, but a stored job is closed only when it was missing
//   in two passes in a row, because jobs move between pages while a pass runs (see the migration). Then
//   last_checked_at + edge_checked_at are set, so the PC skips big companies too.
// A live pass goes on in the very next call; a pass older than PASS_MAX_MINUTES starts again from the top.
import { compare } from "./detector.ts";
import type { CheckerDb, Company } from "./db.ts";
import { type Clock, makeWorkdayDeps, type RunState } from "./http.ts";
import {
  DEFAULT_MAX_AGE_DAYS,
  errorText,
  fetchWorkday,
  filterRecent,
  RateLimitedError,
  WORKDAY_PAGE_SIZE,
  type WorkdayDeps,
} from "./workday.ts";

export const START_LIMIT_MS = 70_000; // no new company after this
export const FETCH_DEADLINE_MS = 90_000; // no Workday request after this (saving takes a few more seconds)
// A company started this soon after the call began has (nearly) the whole budget (80+ s of the 90 s); if such a
// scan from the top is cut short, the company is really too big for one call.
export const FULL_BUDGET_START_MS = 10_000;
export const MIN_AGE_MINUTES = 25; // a company is due again this long after its last check or try
// A live pass is due again this long after its last try: the next call (2 min later) when it was taken first in
// a call, one call later when it was taken late, so two calls never read it at once (migration step 16).
export const PASS_GAP_SECONDS = 100;
export const PASS_MAX_MINUTES = 60; // an older pass is dropped and starts again from the top
export const PASS_OVERLAP = WORKDAY_PAGE_SIZE; // a pass goes on this many jobs before where it stopped
export const MAX_COMPANIES = 25; // safety limit per call

export interface CompanyReport {
  name: string;
  status: "checked" | "partial" | "cut_short" | "suspicious_empty" | "failed";
  new_jobs: number;
  closed: number;
  seconds: number;
  next_offset?: number | null;
  missing_once?: number; // end of a pass: open jobs missing for the first time (closed if the next pass agrees)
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
  passGapSeconds?: number;
  passMaxMinutes?: number;
}

/**
 * Checks one company. Throws when its list could not be read (the run counts it as failed; a pass then goes on
 * from the same place in a later call).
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
  // The picker gives a position only with a live pass (it drops old passes and offsets of no pass).
  const passLive = Boolean(company.edge_pass_started_at);
  const startOffset = passLive ? Math.max(0, (company.edge_resume_offset ?? 0) - PASS_OVERLAP) : 0;
  const scan = await fetchWorkday(
    company.ats_slug, company.fetch_filter, cutoff, previousIds, deps, startOffset);
  const fetched = filterRecent(scan.jobs, maxAgeDays, now);
  const isFirstCheck = company.last_checked_at === null || company.last_checked_at === undefined;

  if (scan.complete && startOffset === 0) {
    // The whole list from the top in this call: a full check with the Python rules (a running pass is dropped).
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

  const verifiedNew = fetched.filter((job) => !job.unverified && !previousIds.has(job.external_id));
  if (!passLive && !company.edge_too_big && !fullBudget) {
    // Started late in the call: not a sign of a big company. Save new jobs for alerting (not on a first check;
    // the next call does that from the top) and free it for the next call.
    const newJobs = isFirstCheck ? [] : verifiedNew;
    await db.saveJobs(company.id, newJobs, true);
    deps.log(`${company.name}: started late and cut short; next call tries it again from the top`);
    await db.updateCompany(company.id, { edge_tried_at: null });
    return { status: "cut_short", new_jobs: newJobs.length, closed: 0 };
  }

  // Part of a pass. New verified jobs are saved now: alerted, or on a first check stored as the baseline
  // (detector.py stores first-check jobs without alerts); nothing closes before the end of the pass.
  await db.saveJobs(company.id, verifiedNew, !isFirstCheck);
  const newJobs = isFirstCheck ? 0 : verifiedNew.length;
  // Seen = every job the Python full check would compare (after the 2-day window), unverified ones included.
  const seenIds = fetched.map((job) => job.external_id);
  const triedAt = company.edge_tried_at ?? null;

  if (scan.complete) {
    // A live pass reached the end of the list (a scan without a pass starts at 0, handled above).
    const result = await db.finishPass(company.id, triedAt, seenIds, scan.jobs.length);
    if (!result.ok) {
      deps.log(`${company.name}: another call took this company meanwhile; this part of the pass is not used`);
      return { status: "partial", new_jobs: newJobs, closed: 0, next_offset: null, error: "taken by another call" };
    }
    if (result.status === "suspicious_empty") {
      deps.log(`${company.name}: the whole pass saw no jobs but some are stored; nothing closed, starting again`);
      return { status: "suspicious_empty", new_jobs: newJobs, closed: 0 };
    }
    return {
      status: "checked", new_jobs: newJobs, closed: result.closed ?? 0, missing_once: result.missing_once ?? 0,
    };
  }

  // A call that ran out of time before reading past the overlap page keeps the old position (never moves back).
  const nextOffset = Math.max(scan.nextOffset, passLive ? company.edge_resume_offset ?? 0 : 0);
  const saved = await db.savePass(company.id, triedAt, !passLive, seenIds, scan.jobs.length, nextOffset);
  if (!saved) {
    deps.log(`${company.name}: another call took this company meanwhile; this part of the pass is not used`);
    return { status: "partial", new_jobs: newJobs, closed: 0, next_offset: null, error: "taken by another call" };
  }
  if (!passLive) deps.log(`${company.name}: too big for one call; a pass over several calls started`);
  return { status: "partial", new_jobs: newJobs, closed: 0, next_offset: nextOffset };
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
    const company = await db.nextCompany(options.minAgeMinutes ?? MIN_AGE_MINUTES,
      options.passGapSeconds ?? PASS_GAP_SECONDS, options.passMaxMinutes ?? PASS_MAX_MINUTES);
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

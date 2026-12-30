// The PSU Edge checker's run: takes the most overdue government companies (ats_type 'psu') one at a time and checks
// each like check_company in code/watcher/checker.py (with psu.complete), within a time and computing budget, then
// answers with a small JSON summary. It never sends emails or push alerts: notices to announce are stored with
// notified_at = NULL and the next Python run sends one digest for them.
//
// Budgets. Supabase stops a call that uses about 2 s of CPU (computing time; waiting for sites does not count) or
// 150 s in total. Reading pages and PDFs is the only heavy computing here, so it is measured (CpuMeter):
// * a new company is started only while less than COMPANY_START_CPU_MS is used and START_LIMIT_MS has not passed;
// * a notice is opened only while NOTICE_RESERVE_MS of the CPU_BUDGET_MS is left and there is time before
//   FETCH_DEADLINE_MS. The first notice of a call may go up to CPU_CEILING_MS; when the pages of the companies before
//   already used too much for that, it is put off and its company comes first in the next call. The first company of a
//   call can always open one notice, so a big backlog still moves on (a PDF that does not fit even then is "heavy");
// * a PDF bigger than HEAVY_PDF_BYTES (8 MiB) is not opened at all (pdf.js reads the whole file before any time
//   check, so a 15 MB notice could use up the call's CPU and Supabase would stop the call): HeavyPdfError;
// * one PDF may use PDF_LIMIT_MS (checked after each page); more = HeavyPdfError, left for the PC (psu.ts). A PDF
//   stopped by what is left of the call's budget is put off to the next call (OutOfTimeError), not called heavy.
// A call that Supabase stops anyway (HTTP 546) loses and repeats nothing. Per company the order is: save the quiet
// notices, save the ones to announce (one request = all or none), close, mark as checked. Whatever was not saved is
// still new in the next check; whatever was saved is known, so it is not announced again; and a company whose first
// check was cut off still has last_checked_at NULL, so the rest of it stays quiet too.
// After a check:
// * full check: last_checked_at + edge_checked_at = now (the PC then skips the company for 2 hours);
// * "heavy" (a PDF too heavy here): last_checked_at only, so the PC also checks it and reads that PDF;
// * "partial" (new notices left unopened for lack of time; they are NOT stored, see psu.ts): nothing marked and
//   edge_tried_at cleared, so the next call (2 min later) goes on with this company;
// * failed (site down, ...): nothing marked; due again after 55 min and the PC checks it as usual, because it has
//   no recent edge_checked_at. Sites this runtime cannot read (BEL: its certificate chain) have psu_runner = 'pc' in
//   the companies table and are never handed out here (psu_edge_next_company, migration step 25); the PC checks them.
import type { CheckerDb, Company } from "./db.ts";
import { download, type Clock, realClock } from "./download.ts";
import { HeavyPdfError, OutOfTimeError } from "./errors.ts";
import { HEAVY_PDF_BYTES, pdfText } from "./pdf_text.ts";
import { compare, complete, DELAY_MS, errorText, fetchPsu, type Job, newProgress, type PsuDeps } from "./psu.ts";

export const START_LIMIT_MS = 60_000; // no new company after this
export const FETCH_DEADLINE_MS = 90_000; // no request after this (saving takes a few more seconds)
// About 135 government companies, one call every 2 min (migration step 25), 5 to 10 per call: each about once an hour.
export const MIN_AGE_MINUTES = 55; // a company is due again this long after its last check or try
export const MAX_COMPANIES = 10; // per call
// Measured on King's PC, 28 Dec 2026, in fresh processes with the saved pages of 123 government sites: the first page
// takes 0.1-0.45 s, five pages 0.2-1.3 s (about 0.45 s); a PDF takes 0.2-1.4 s when it is the first (median 0.65 s),
// median 0.2 s after that. The process's real CPU time was 1.2x that wall time for pages and 1.6x for PDFs (garbage
// collection and compiling run on other threads, and Supabase may count them), so the meter counts CPU_FACTOR x the
// measured time. All the limits below are in these ESTIMATED CPU milliseconds.
export const CPU_FACTOR = 1.5;
export const CPU_BUDGET_MS = 1700; // of Supabase's ~2000 ms; the rest is for code we do not measure
export const CPU_CEILING_MS = 1900; // for the first notice of a call
export const COMPANY_START_CPU_MS = 1000;
export const NOTICE_RESERVE_MS = 500;
export const PDF_LIMIT_MS = 900; // one PDF (= 600 ms wall); more = HeavyPdfError and the PC reads that PDF
export const MIN_PDF_MS = 50; // do not start a PDF with less computing time than this

export type Status = "checked" | "heavy" | "partial" | "suspicious_empty" | "out_of_time" | "failed";

export interface CompanyReport {
  name: string;
  status: Status;
  new_jobs: number; // notices to announce (waiting in the alert queue)
  closed: number;
  opened: number; // notices opened
  deferred: number; // new notices left for the next call
  old_news?: number; // new notices stored without an alert because they are old (only when there are any)
  seconds: number;
  cpu_ms: number;
  error?: string;
}

export interface Summary {
  checked: number;
  partial: number;
  failed: number;
  new_jobs: number;
  seconds: number;
  cpu_ms: number;
  companies: CompanyReport[];
}

/** Computing time used in this call (only the parts we measure). */
export interface CpuMeter {
  used: number;
  opened: number; // notices opened in this call
  now(): number; // performance.now() normally; tests give a fake
}

export interface RunState {
  deadline: number; // clock time after which no request starts
  cpu: CpuMeter;
  companies?: number; // how many companies this call has started, this one included
}

export interface RunOptions {
  startLimitMs?: number;
  fetchDeadlineMs?: number;
  minAgeMinutes?: number;
  maxCompanies?: number;
  companyStartCpuMs?: number;
}

/** The real downloads, PDF reader and budget rules for one call. */
export function makePsuDeps(
  state: RunState,
  fetchFn: typeof fetch = fetch,
  clock: Clock = realClock,
  log: (message: string) => void = console.log,
  readPdf: typeof pdfText = pdfText,
): PsuDeps {
  const cpu = state.cpu;
  const firstCompany = () => (state.companies ?? 1) <= 1;
  // Computing time the first notice of a call may use: the PDF limit, but never past the ceiling.
  const firstNoticeMs = () => Math.min(PDF_LIMIT_MS, CPU_CEILING_MS - cpu.used);
  // 1 second between two requests to the same site, also when two companies in a row share it.
  const lastRequest = new Map<string, number>();
  const politely = async (url: string) => {
    const host = URL.canParse(url) ? new URL(url).hostname : url;
    const wait = (lastRequest.get(host) ?? -Infinity) + DELAY_MS - clock.now();
    if (wait > 0) await clock.sleep(wait);
    lastRequest.set(host, clock.now());
  };
  return {
    download: async (url) => {
      await politely(url);
      return await download(url, { fetchFn, clock, deadline: state.deadline, log });
    },
    pdfText: async (bytes) => {
      // Too big to open here at all: heavy (the PC reads it), never put off (it would be too big next time too).
      if (bytes.length > HEAVY_PDF_BYTES) {
        throw new HeavyPdfError(`the PDF is ${(bytes.length / 1048576).toFixed(1)} MiB, more than the Edge opens`);
      }
      const limit = cpu.opened <= 1 ? firstNoticeMs() : Math.min(PDF_LIMIT_MS, CPU_BUDGET_MS - cpu.used);
      // Nothing came before the first notice of the call's first company, so the next call would have no more time for
      // it: it goes to the PC (heavy) instead of being put off for ever. All the others are put off.
      const putOff = !(firstCompany() && cpu.opened <= 1);
      if (limit < MIN_PDF_MS) {
        throw putOff ? new OutOfTimeError("no computing time left in this run") : new HeavyPdfError("the page used the time");
      }
      const started = cpu.now();
      try {
        return await readPdf(bytes, limit / CPU_FACTOR, () => cpu.now()); // pdfText counts wall time
      } catch (error) {
        // stopped by what is left of this call's budget, not by the PDF's own limit: try again in the next call
        if (error instanceof HeavyPdfError && limit < PDF_LIMIT_MS && putOff) throw new OutOfTimeError(error.message);
        throw error;
      } finally {
        cpu.used += (cpu.now() - started) * CPU_FACTOR;
      }
    },
    sleep: (ms) => clock.sleep(ms),
    log,
    mayOpen: () => {
      if (clock.now() >= state.deadline - 3_000) return false;
      if (cpu.opened > 0 ? cpu.used + NOTICE_RESERVE_MS > CPU_BUDGET_MS : !firstCompany() && firstNoticeMs() < NOTICE_RESERVE_MS) {
        return false;
      }
      cpu.opened += 1;
      return true;
    },
    work: <T>(task: () => T): T => {
      const started = cpu.now();
      try {
        return task();
      } finally {
        cpu.used += (cpu.now() - started) * CPU_FACTOR;
      }
    },
  };
}

type Fetch = (slug: string, fetchFilter: string | null, deps: PsuDeps) => Promise<Job[]>;

/**
 * Checks one company like checker.check_company for ats_type 'psu'. Throws when the notice page could not be read.
 * fetch: tests give made-up notices (Python's tests patch the same place).
 */
export async function checkCompany(
  company: Company,
  db: CheckerDb,
  deps: PsuDeps,
  now: Date = new Date(),
  fetch: Fetch = fetchPsu,
): Promise<Omit<CompanyReport, "name" | "seconds" | "cpu_ms">> {
  const stored = await db.getNotices(company.id);
  const previousIds = new Set([...stored].filter(([, row]) => row.is_open).map(([id]) => id));
  // Government notices have no posting date, so the 2-day window (filter_recent) keeps them all.
  const fetched = await fetch(company.ats_slug, company.fetch_filter, deps);
  const isFirstCheck = company.last_checked_at === null || company.last_checked_at === undefined;
  const progress = newProgress();
  const report = { new_jobs: 0, closed: 0, opened: 0, deferred: 0 };

  // An empty list of notices is only suspicious when the page gave nothing at all (same as Python: allow_empty).
  const result = compare(previousIds, fetched, isFirstCheck, fetched.length > 0);
  if (result.suspiciousEmpty) {
    deps.log(`${company.name} returned no jobs but had some before; skipping`);
    return { status: "suspicious_empty", ...report };
  }
  await complete(result, fetched, stored, company.ats_slug, now, deps, progress, company.fetch_filter);
  // Only the notices to announce wait in the alert queue; first-check and closed ones count as announced.
  // Two requests (one request must have the same columns in every row), the others first, as in repository.py.
  const alertIds = new Set(result.toNotify.map((job) => job.external_id));
  await db.saveNotices(company.id, result.toStore.filter((job) => !alertIds.has(job.external_id)), false);
  await db.saveNotices(company.id, result.toStore.filter((job) => alertIds.has(job.external_id)), true);
  await db.markClosed(company.id, result.closedIds);
  Object.assign(report, {
    new_jobs: result.toNotify.length, closed: result.closedIds.size, opened: progress.opened,
    deferred: progress.deferred.size,
  });
  if (result.oldNews) {
    Object.assign(report, { old_news: result.oldNews });
    deps.log(`${result.oldNews} notices stored quietly as old news (${company.name})`);
  }
  if (progress.deferred.size > 0) {
    deps.log(`${company.name}: ${progress.deferred.size} new notices left for the next call (no time left)`);
    await db.freeCompany(company.id);
    return { status: "partial", ...report };
  }
  await db.markChecked(company.id, !progress.heavy);
  return { status: progress.heavy ? "heavy" : "checked", ...report };
}

const round1 = (ms: number) => Math.round(ms / 100) / 10;

/** One call of the Edge Function: overdue companies one after another until a budget is used. */
export async function runChecker(
  db: CheckerDb,
  clock: Clock,
  makeDeps: (state: RunState) => PsuDeps,
  options: RunOptions = {},
  cpuNow: () => number = () => performance.now(),
): Promise<Summary> {
  const started = clock.now();
  const startLimit = started + (options.startLimitMs ?? START_LIMIT_MS);
  const state: RunState = {
    deadline: started + (options.fetchDeadlineMs ?? FETCH_DEADLINE_MS),
    cpu: { used: 0, opened: 0, now: cpuNow },
  };
  const deps = makeDeps(state);
  const summary: Summary = { checked: 0, partial: 0, failed: 0, new_jobs: 0, seconds: 0, cpu_ms: 0, companies: [] };
  const maxCompanies = options.maxCompanies ?? MAX_COMPANIES;
  const startCpu = options.companyStartCpuMs ?? COMPANY_START_CPU_MS;

  while (clock.now() < startLimit && state.cpu.used < startCpu && summary.companies.length < maxCompanies) {
    const company = await db.nextCompany(options.minAgeMinutes ?? MIN_AGE_MINUTES);
    if (!company) break; // nothing is due
    state.companies = summary.companies.length + 1;
    const began = clock.now();
    const cpuBefore = state.cpu.used;
    let report: CompanyReport;
    try {
      const result = await checkCompany(company, db, deps);
      report = { name: company.name, ...result, seconds: 0, cpu_ms: 0 };
      if (result.status === "checked" || result.status === "heavy") summary.checked += 1;
      if (result.status === "partial") summary.partial += 1;
      summary.new_jobs += result.new_jobs;
    } catch (error) {
      if (error instanceof OutOfTimeError) {
        // the notice page itself did not fit in this call: free the company for the next one
        report = { name: company.name, status: "out_of_time", new_jobs: 0, closed: 0, opened: 0, deferred: 0,
          seconds: 0, cpu_ms: 0 };
        try {
          await db.freeCompany(company.id);
        } catch (freeError) {
          deps.log(`Could not free ${company.name}: ${errorText(freeError)}`);
        }
      } else {
        // Like the PC: one failing company does not stop the others.
        deps.log(`Failed to check ${company.name}: ${errorText(error)}`);
        report = { name: company.name, status: "failed", new_jobs: 0, closed: 0, opened: 0, deferred: 0, seconds: 0,
          cpu_ms: 0, error: errorText(error).slice(0, 300) };
        summary.failed += 1;
      }
    }
    report.seconds = round1(clock.now() - began);
    report.cpu_ms = Math.round(state.cpu.used - cpuBefore);
    deps.log(`${report.name}: ${report.status}, ${report.new_jobs} new, ${report.closed} closed, ` +
      `${report.opened} opened, ${report.seconds} s, ${report.cpu_ms} ms CPU`);
    summary.companies.push(report);
  }
  summary.seconds = round1(clock.now() - started);
  summary.cpu_ms = Math.round(state.cpu.used);
  return summary;
}

function json(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

export interface HandlerEnv {
  get(name: string): string | undefined;
}

/**
 * The HTTP entry point. Only POST with header x-checker-secret = the Vault secret psu_checker_secret (only the
 * pg_cron timer has it) starts a run; everything else gets 401/405 without touching any site.
 */
export async function handleRequest(
  request: Request,
  env: HandlerEnv,
  makeDb: (url: string, key: string) => CheckerDb,
  clock: Clock = realClock,
  makeDeps: (state: RunState) => PsuDeps = (state) => makePsuDeps(state, fetch, clock),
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

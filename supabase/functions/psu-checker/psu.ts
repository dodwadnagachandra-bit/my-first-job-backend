// Port of code/watcher/psu.py: reads a government company's notice page (fetchPsu) and opens each NEW notice to
// read the last date, posts, qualification and age limit (addDetails); complete() finishes a check exactly like
// psu.complete() (closed notices are stored but not alerted, a closed notice that is extended alerts again, ...).
// Edge-only additions (both leave the work for later instead of storing a worse result):
// * a notice that cannot be opened because this call's time or computing budget is used up is "deferred": a NEW
//   one is not stored now, so the next call finds it again (the PC would open it within its own budget);
// * a PDF too heavy for the Edge (HeavyPdfError): the notice is stored (and alerted) without details, and the check
//   is reported as "heavy", so the company is not marked as checked by the Edge; the PC's next run then opens the
//   notice again (stored notices without details) and stores the details pypdf reads.
import { HeavyPdfError, OutOfTimeError } from "./errors.ts";
import { readHint, readPage } from "./psu_lists.ts";
import { daysBefore, findAdvertPdf, OPEN_DAYS_AHEAD, pageText, SESSION_LINK } from "./psu_page.ts";
import { hasPassed, indiaToday, readLastDate, summarise, withLastDate } from "./psu_rules.ts";
import { pyHead } from "./pyre.ts";

export const MAX_DOCUMENTS = 10; // new notices opened per company per run
export const MAX_RETRIES = 3; // stored notices without details, opened per company per run
export const MAX_LETTERS = 200_000; // of a page
export const DELAY_MS = 1000;
const NEWS_DAYS = 30; // a notice the site itself dates longer ago than this is no news when we find it (oldFinds)
const MANY_AT_ONCE = 3; // so many undated notices at once, where none was open before: a list that could not be read until now
export const SCANNED = "The notice is a scanned PDF without readable text: open it to see the details";
export const NOTHING_FOUND = "Open the notice to see the details";
export const NO_NOTICES = "no-open-notices";

export interface Job {
  external_id: string;
  title: string;
  location: string;
  url: string;
  posted_at: string | null;
  details: string | null;
  last_date: string | null; // 'YYYY-MM-DD', '' = the page is unclear about it, null = not known
  dated?: string | null; // the newest date the list shows for it; not saved
  unverified?: boolean;
}

/** A stored notice (repository.get_notices): external_id -> row. */
export interface StoredNotice {
  is_open: boolean;
  details: string | null;
  last_date: string | null;
}

export interface CheckResult {
  toStore: Job[];
  toNotify: Job[];
  closedIds: Set<string>;
  isBaseline: boolean;
  suspiciousEmpty: boolean;
  oldNews?: number; // new notices stored without an alert because they are old
}

export interface PsuDeps {
  /** [final address, content]; throws like psu_download.download (OutOfTimeError when the run's time is up). */
  download(url: string): Promise<[string, Uint8Array]>;
  /** The text of a PDF ('' when scanned); throws when unreadable, HeavyPdfError when too heavy. */
  pdfText(bytes: Uint8Array): Promise<string>;
  sleep(ms: number): Promise<void>;
  log(message: string): void;
  /** May one more notice be opened now? (Python: time.monotonic() < stop_at) */
  mayOpen(): boolean;
  /** Runs parsing work and counts its time against the call's computing budget. */
  work<T>(task: () => T): T;
  /** The current time for readPage; tests give a fixed one. */
  now?: Date;
  /** Tests only: replaces readNotice (like patching psu.read_notice in Python). */
  readNotice?: (url: string, deps: PsuDeps) => Promise<NoticeText>;
}

/** What happened to the notices of one company in this call. */
export interface Progress {
  deferred: Set<string>; // new notices left for the next call (not stored now)
  heavy: boolean; // a PDF was too heavy for the Edge
  opened: number;
}

export function newProgress(): Progress {
  return { deferred: new Set(), heavy: false, opened: 0 };
}

export function errorText(error: unknown): string {
  return error instanceof Error ? `${error.name}: ${error.message}` : String(error);
}

const DECODER = () => new TextDecoder("utf-8", { ignoreBOM: true }); // Python: content.decode("utf-8", "replace")

/** slug = full address of the notice page; fetchFilter = pattern the title must match, or a hint (psu_lists.ts). */
export async function fetchPsu(slug: string, fetchFilter: string | null, deps: PsuDeps): Promise<Job[]> {
  const [url, content] = await deps.download(slug);
  const html = DECODER().decode(content);
  const [notices, readable] = deps.work(() => readPage(html, url, fetchFilter, deps.now));
  if (notices.length === 0 && readable) {
    // Never stored: only tells the checker that the empty list is real, so notices that left it can be closed.
    return [{ external_id: NO_NOTICES, title: "", location: "", url: slug, posted_at: null, details: null, last_date: null,
      unverified: true }];
  }
  // A notice without its own link has nothing to open: only the page can be shown.
  return notices.map((n) => ({
    external_id: n.external_id, title: n.title, location: "", url: n.url, posted_at: null,
    details: n.has_document ? null : NOTHING_FOUND, last_date: n.last_date, dated: n.dated,
  }));
}

const PDF_MARK = [0x25, 0x50, 0x44, 0x46]; // %PDF

function isPdf(content: Uint8Array): boolean {
  const end = Math.min(content.length, 1024) - PDF_MARK.length;
  for (let i = 0; i <= end; i++) {
    if (PDF_MARK.every((b, k) => content[i + k] === b)) return true;
  }
  return false;
}

export type NoticeText = [string | null, string | null, boolean]; // text or null, last date or null, the PDF was scanned

async function readPdfNotice(content: Uint8Array, deps: PsuDeps): Promise<NoticeText> {
  const text = await deps.pdfText(content);
  return [text || null, deps.work(() => readLastDate(text)), text === ""];
}

/** Open one notice (a PDF, or a page). */
export async function readNotice(url: string, deps: PsuDeps): Promise<NoticeText> {
  const [finalUrl, content] = await deps.download(url);
  if (isPdf(content)) return await readPdfNotice(content, deps);
  const html = DECODER().decode(content);
  const head = pyHead(html, 2000);
  if (!head.includes("<") || head.includes("\0")) return [null, null, false]; // an image or a Word file
  const text = deps.work(() => pyHead(pageText(html), MAX_LETTERS));
  const lastDate = deps.work(() => readLastDate(text));
  const pdfUrl = deps.work(() => findAdvertPdf(html, finalUrl)); // many sites put the advertisement one click further
  if (pdfUrl) {
    try {
      await deps.sleep(DELAY_MS);
      const [, pdfContent] = await deps.download(pdfUrl);
      if (isPdf(pdfContent)) {
        const [pdfText, pdfDate, scanned] = await readPdfNotice(pdfContent, deps);
        return [pdfText || text, lastDate === null ? pdfDate : lastDate, scanned];
      }
    } catch (error) {
      // Out of time: try the whole notice again in the next call. Too heavy: Python would read this PDF, so do not
      // store a summary of the page alone; the PC fills in the details (see addDetails).
      if (error instanceof OutOfTimeError || error instanceof HeavyPdfError) throw error;
      deps.log(`Could not read ${pdfUrl}: ${errorText(error)}`); // the page itself was read, so keep that
    }
  }
  return [text, lastDate, false];
}

function readyToSave(job: Job, pageUrl: string): Job {
  let url = job.url;
  if (SESSION_LINK.test(url)) url = pageUrl; // such a link stops working after a while
  // the id is 'page#title' because the site has no lasting link for this notice
  else if (job.external_id.includes("#")) url = job.external_id.split("#")[0];
  return { ...job, url, details: withLastDate(job.details, job.last_date) || null, last_date: job.last_date || null };
}

interface DetailOptions {
  lastTry: boolean; // give up on a notice that cannot be opened (NOTHING_FOUND)
  deferrable: boolean; // a notice that is not opened for lack of time is left for the next call
}

/** The same jobs with details and last_date filled in where they could be read. Never loses a job. */
export async function addDetails(
  jobs: Job[],
  pageUrl: string,
  now: Date,
  deps: PsuDeps,
  progress: Progress,
  options: DetailOptions = { lastTry: false, deferrable: false },
): Promise<Job[]> {
  let opened = 0;
  const result: Job[] = [];
  for (const job of jobs) {
    let details = job.details;
    let lastDate = job.last_date;
    // A notice the page itself shows as closed is not worth opening; one without a link has its details already.
    if (!withLastDate(details, null) && !hasPassed(lastDate, now) && opened < MAX_DOCUMENTS) {
      if (!deps.mayOpen()) {
        if (options.deferrable) progress.deferred.add(job.external_id);
      } else {
        if (opened) await deps.sleep(DELAY_MS);
        opened += 1;
        progress.opened += 1;
        try {
          const [text, documentDate, scanned] = await (deps.readNotice ?? readNotice)(job.url, deps);
          if (lastDate === null) lastDate = documentDate; // the page is updated when the date is extended, the PDF is not
          details = deps.work(() => [summarise(text ?? ""), scanned ? SCANNED : ""].filter(Boolean).join(" | ")) ||
            NOTHING_FOUND;
        } catch (error) {
          if (error instanceof OutOfTimeError) {
            if (options.deferrable) progress.deferred.add(job.external_id);
          } else if (error instanceof HeavyPdfError) {
            // pypdf on the PC can read it: keep the details empty (never NOTHING_FOUND), so the PC's next run
            // tries it again (stored notices without details) and stores what Python reads
            progress.heavy = true;
            deps.log(`Left for the PC, too heavy here: ${job.url}: ${errorText(error)}`);
          } else { // one bad document must never lose the notice
            deps.log(`Could not read the notice ${job.url}: ${errorText(error)}`);
            details = options.lastTry ? NOTHING_FOUND : details;
          }
        }
      }
    }
    result.push(readyToSave({ ...job, details, last_date: lastDate }, pageUrl));
  }
  return result;
}

function latest(dates: (string | null)[]): string | null {
  const real = dates.filter((d): d is string => !!d);
  return real.length === 0 ? null : real.reduce((a, b) => (b > a ? b : a));
}

/** Notices we already have: take over a later last date, and open a few that have no details yet. */
async function lookAgain(
  fetched: Job[],
  stored: Map<string, StoredNotice>,
  pageUrl: string,
  now: Date,
  deps: PsuDeps,
  progress: Progress,
): Promise<[Job[], Set<string>]> {
  const changed: Job[] = [];
  const withoutDetails: Job[] = [];
  const reopened = new Set<string>();
  for (const found of fetched) {
    const row = stored.get(found.external_id);
    if (!row || !row.is_open) continue;
    const old = row.last_date;
    let next: string | null;
    if (found.last_date === "") { // the page is unclear ('extended by two weeks'): a date that passed is wrong now
      next = hasPassed(old, now) ? "" : old || "";
    } else {
      next = latest([old, found.last_date]);
    }
    const job = { ...found, details: row.details, last_date: next };
    if (hasPassed(old, now) && !hasPassed(next, now)) reopened.add(job.external_id);
    const neverRead = !withLastDate(row.details, null);
    if (neverRead && !hasPassed(next, now) && withoutDetails.length < MAX_RETRIES) withoutDetails.push(job);
    else if ((next || null) !== old) changed.push(readyToSave(job, pageUrl));
  }
  const retried = await addDetails(withoutDetails, pageUrl, now, deps, progress, { lastTry: true, deferrable: false });
  return [changed.concat(retried), reopened];
}

/** Ids that moved up at the end of a list with only its first notices, below every one we know (Python: _moved_up). */
function movedUp(fetched: Job[], stored: Map<string, StoredNotice>): string[] {
  const known = fetched.findLastIndex((job) => stored.get(job.external_id)?.is_open);
  return known < 0 ? [] : fetched.slice(known + 1).map((job) => job.external_id);
}

/**
 * Ids of new notices that are old news: stored, never announced (Python: _old_finds, with the reasons). A last date that
 * has not passed: always news. A JSON list: not when published longer ago than NEWS_DAYS. Any other page, only when none
 * of its notices was open until now: the date beside the notice counts the same way, and MANY_AT_ONCE undated are old.
 */
function oldFinds(fresh: Job[], stored: Map<string, StoredNotice>, isJson: boolean, now: Date): Set<string> {
  const today = indiaToday(now);
  const ahead = daysBefore(today, -OPEN_DAYS_AHEAD);
  const longAgo = daysBefore(today, NEWS_DAYS);
  const nothingOpen = ![...stored.values()].some((row) => row.is_open);
  const unsure = fresh.filter((job) => !(job.last_date && today <= job.last_date && job.last_date <= ahead));
  const many = unsure.filter((job) => !job.dated).length >= MANY_AT_ONCE;
  return new Set(unsure.filter((job) => job.dated ? job.dated < longAgo && (nothingOpen || isJson) : nothingOpen && many)
    .map((job) => job.external_id));
}

/**
 * Finish the result of a check: open new notices, look again at known ones, and do not alert for closed ones.
 * stored = the notices in the database. Deferred new notices are left out of result.toStore (see top).
 */
export async function complete(
  result: CheckResult,
  fetched: Job[],
  stored: Map<string, StoredNotice>,
  pageUrl: string,
  now: Date,
  deps: PsuDeps,
  progress: Progress = newProgress(),
  fetchFilter: string | null = null,
): Promise<CheckResult> {
  const hint = readHint(fetchFilter);
  if (hint.keep !== undefined) { // the list shows only its newest entries: not on it does not mean closed
    result.closedIds = new Set([...result.closedIds].filter((id) => {
      const lastDate = stored.get(id)?.last_date;
      return !lastDate || hasPassed(lastDate, now);
    }));
  }
  const alertIds = new Set(result.toNotify.map((job) => job.external_id));
  if (hint.first !== undefined) for (const id of movedUp(fetched, stored)) alertIds.delete(id);
  let fresh = result.toStore.filter((job) => !stored.get(job.external_id)?.is_open);
  const isJson = hint.json !== undefined;
  const quiet = oldFinds(fresh, stored, isJson, now);
  fresh = await addDetails(fresh, pageUrl, now, deps, progress, { lastTry: false, deferrable: true });
  // Old news waits for no call: stored now without details (lookAgain fills them in). Left for the next call, it would
  // stand beside open notices of the same list and look new.
  for (const id of quiet) progress.deferred.delete(id);
  const old = [...oldFinds(fresh, stored, isJson, now)];
  result.oldNews = old.filter((id) => alertIds.has(id) && !stored.has(id)).length;
  for (const id of old) alertIds.delete(id);
  fresh = fresh.map((job) => {
    const row = stored.get(job.external_id); // a notice that had left the page and is back: keep what we knew
    if (!row) return job;
    if (!(job.last_date && row.last_date && job.last_date > row.last_date)) {
      alertIds.delete(job.external_id); // it was only away for a while (a half-loaded page): open again, quietly
    }
    const oldDate = hasPassed(row.last_date, now) ? null : row.last_date;
    return readyToSave({ ...job, details: job.details || row.details, last_date: job.last_date || oldDate }, pageUrl);
  }).filter((job) => !progress.deferred.has(job.external_id));
  const [known, reopened] = await lookAgain(fetched, stored, pageUrl, now, deps, progress);
  if (!result.isBaseline) for (const id of reopened) alertIds.add(id);
  result.toStore = fresh.concat(known);
  result.toNotify = result.toStore.filter((job) => alertIds.has(job.external_id) && !hasPassed(job.last_date, now));
  return result;
}

/** New / closed rules: a port of compare() in code/watcher/detector.py (same as workday-checker/detector.ts). */
export function compare(previousIds: Set<string>, fetched: Job[], isFirstCheck: boolean, allowEmpty = false): CheckResult {
  const fetchedIds = new Set(fetched.map((job) => job.external_id));
  const verified = fetched.filter((job) => !job.unverified);
  const empty = { toStore: [], toNotify: [], closedIds: new Set<string>(), isBaseline: false, suspiciousEmpty: false };
  if (isFirstCheck) return { ...empty, toStore: verified, isBaseline: true };
  if (fetched.length === 0 && previousIds.size > 0 && !allowEmpty) return { ...empty, suspiciousEmpty: true };
  const newJobs = verified.filter((job) => !previousIds.has(job.external_id));
  const closedIds = new Set([...previousIds].filter((id) => !fetchedIds.has(id)));
  return { ...empty, toStore: newJobs, toNotify: newJobs, closedIds };
}

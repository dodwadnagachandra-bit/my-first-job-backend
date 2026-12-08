// Workday reader: a faithful TypeScript port of fetch_workday and its helpers in code/watcher/fetchers.py
// (India filter with factory towns, "N Locations" job pages, unverified jobs, the 2-day window).
// The same cases run on both versions: code/tests/fixtures/workday_cases.json.
// Network, waiting and the clock come in through WorkdayDeps, so tests run offline.
// One addition the Python reader does not need: a scan can start at a later page (startOffset) and can stop
// early when the Edge Function runs out of time (OutOfTimeError); it then says where to go on next time
// (checker.ts joins such parts into one "pass" over the whole list).

export interface Job {
  external_id: string;
  title: string;
  location: string;
  url: string;
  posted_at: string | null;
  // true when an "N Locations" job is kept without reading its page (see models.py)
  unverified: boolean;
}

export const DEFAULT_MAX_AGE_DAYS = 2;
export const PAGE_DELAY_MS = 1000;
export const WORKDAY_PAGE_SIZE = 20;
export const WORKDAY_MAX_PAGES = 50;
export const WORKDAY_MAX_DETAILS = 50;

// Same browser-like headers as BROWSER_HEADERS in fetchers.py (test_workday_access.py showed they work).
export const BROWSER_HEADERS: Record<string, string> = {
  "User-Agent":
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
  "Accept": "application/json",
  "Accept-Language": "en-US,en;q=0.9",
};

/** Thrown when there is no time left in this Edge call to start or finish a request. */
export class OutOfTimeError extends Error {
  constructor(message = "no time left in this run") {
    super(message);
    this.name = "OutOfTimeError";
  }
}

/** Thrown when Workday still answers 429 after the short retries (the caller stops the company and the run). */
export class RateLimitedError extends Error {
  constructor(message: string) {
    super(message);
    this.name = "RateLimitedError";
  }
}

export interface WorkdayDeps {
  postJson(url: string, payload: unknown, headers: Record<string, string>): Promise<unknown>;
  getJson(url: string, headers: Record<string, string>): Promise<unknown>;
  sleep(ms: number): Promise<void>;
  now(): Date;
  log(message: string): void;
  // true once Workday kept answering 429 in this call (also on a job page): the company stops at the next page
  stopped?(): boolean;
  maxDetails?: number; // tests only (WORKDAY_MAX_DETAILS)
}

// ---- Python regex compatibility --------------------------------------------------------------------------
// Python's \w, \b, \s and \d (str patterns) are Unicode-aware; JavaScript's are ASCII-only. These classes
// copy Python's meaning so both readers decide the same way: \w = letters, digits and '_';
// \s = str.isspace() characters; \d = Unicode decimal digits.
const PY_WORD = "\\p{L}\\p{N}_";
const PY_SPACE = "[\\t\\n\\x0b\\x0c\\r\\x1c-\\x1f \\x85\\xa0\\u1680\\u2000-\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000]";
const NOT_AFTER_WORD = `(?<![${PY_WORD}])`; // Python \b before a word that starts with a letter
const NOT_BEFORE_WORD = `(?![${PY_WORD}])`; // Python \b after a word that ends with a letter

// INDIA_PLACES of fetchers.py, case-insensitive part. 'india' not followed by a letter, so Indiana,
// Indianapolis, Indian Harbour Beach and Indian Trail do not count.
const INDIA_WORDS = new RegExp(
  "india(?![a-z])|" + `${NOT_AFTER_WORD}ind${NOT_BEFORE_WORD}|` +
    "bengaluru|bangalore|hyderabad|pune|mumbai|chennai|gurugram|gurgaon|noida|delhi|" +
    "kolkata|ahmedabad|kochi|cochin|jaipur|coimbatore|mysuru|mysore|thiruvananthapuram|trivandrum|vadodara|" +
    "nagpur|indore|bhubaneswar|chandigarh|mohali|lucknow|visakhapatnam|vizag|gandhinagar|surat|madurai|" +
    // factory and plant towns written without 'India' (P&G, Unilever); whole words only
    `${NOT_AFTER_WORD}(?:goa|hosur|kandla|pondicherry|puducherry|baddi|haridwar|silvassa|daman|nashik|aurangabad|` +
    "sanand|chakan|manesar|bhiwadi|neemrana|sriperumbudur|guwahati|dehradun|rudrapur|raipur|ranchi|patna|" +
    `khopoli|taloja)${NOT_BEFORE_WORD}`,
  "iu",
);
// The case-sensitive part (Python: (?-i:...)): codes like 'IN-KA-Mangalore', not after a letter, digit, '_'
// or '-' ('US-IN-FW-Fort Wayne'), and not 'IN-US-' (Indiana).
const INDIA_CODE = new RegExp(`(?<![${PY_WORD}-])IN-(?!US-)[A-Z]{2}-`, "u");

/** INDIA_PLACES.search(text) is not None */
export function isIndianPlace(text: string): boolean {
  return INDIA_WORDS.test(text) || INDIA_CODE.test(text);
}

// WORKDAY_MANY_PLACES: 'Cisco: 50 Locations' instead of the places.
const MANY_PLACES = new RegExp(`^${PY_SPACE}*\\p{Nd}+${PY_SPACE}+locations?${PY_SPACE}*$`, "iu");

export function isManyPlaces(text: string): boolean {
  return MANY_PLACES.test(text);
}

function isoMidnight(date: Date): string {
  // Python datetime.isoformat() of a UTC midnight: '2026-12-07T00:00:00+00:00'
  const year = String(date.getUTCFullYear()).padStart(4, "0");
  const month = String(date.getUTCMonth() + 1).padStart(2, "0");
  const day = String(date.getUTCDate()).padStart(2, "0");
  return `${year}-${month}-${day}T00:00:00+00:00`;
}

const DAYS_AGO = new RegExp(`(\\d+)\\+?${PY_SPACE}*days?`, "u");

/** _workday_posted_at: 'Posted Today' / 'Posted Yesterday' / 'Posted 3 Days Ago' / 'Posted 30+ Days Ago'. */
export function workdayPostedAt(text: unknown, now: Date): string | null {
  if (typeof text !== "string" || !text) return null;
  const lowered = text.toLowerCase();
  const today = Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate());
  const dayMs = 24 * 60 * 60 * 1000;
  if (lowered.includes("today")) return isoMidnight(new Date(today));
  if (lowered.includes("yesterday")) return isoMidnight(new Date(today - dayMs));
  const match = DAYS_AGO.exec(lowered);
  if (match) {
    const date = new Date(today - Number(match[1]) * dayMs);
    if (Number.isNaN(date.getTime()) || date.getUTCFullYear() < 1) {
      throw new RangeError(`date out of range: ${text}`); // Python: OverflowError, the company fails
    }
    return isoMidnight(date);
  }
  return null;
}

/** _workday_city_from_path: '/job/New-York-Corp/Title_R1' -> 'New York Corp'; '' when there is no city part. */
export function cityFromPath(path: string): string {
  const parts = path.replace(/^\/+|\/+$/g, "").split("/");
  if (parts.length >= 3 && parts[0] === "job") return parts[1].replaceAll("-", " ");
  return "";
}

/** parse_posted: a date text -> Date, or null when missing or unreadable. A text without a zone counts as UTC. */
export function parsePosted(text: string | null): Date | null {
  if (!text) return null;
  if (!/^\d{4}-\d{2}-\d{2}([T ]\d{2}:\d{2}(:\d{2}(\.\d{1,6})?)?)?(Z|[+-]\d{2}:\d{2})?$/i.test(text)) return null;
  let value = text.replace(" ", "T");
  if (value.length > 10 && !/(Z|[+-]\d{2}:\d{2})$/i.test(value)) value += "Z";
  const time = Date.parse(value);
  return Number.isNaN(time) ? null : new Date(time);
}

/** filter_recent: keep jobs posted within the last maxAgeDays; jobs with no usable date are kept. */
export function filterRecent(jobs: Job[], maxAgeDays: number, now: Date): Job[] {
  const cutoff = now.getTime() - maxAgeDays * 24 * 60 * 60 * 1000;
  return jobs.filter((job) => {
    const posted = parsePosted(job.posted_at);
    return posted === null || posted.getTime() >= cutoff;
  });
}

function isObject(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

/** Python truthiness for JSON values (None, '', 0, [] and {} are false). */
function truthy(value: unknown): boolean {
  if (Array.isArray(value)) return value.length > 0;
  if (isObject(value)) return Object.keys(value).length > 0;
  return Boolean(value);
}

/**
 * _workday_india_places: read one job page and return its Indian places, [] when none is in India,
 * or null when the page could not be read (network, HTTP error, odd answer). OutOfTimeError is passed on.
 */
export async function workdayIndiaPlaces(
  detailUrl: string,
  headers: Record<string, string>,
  deps: WorkdayDeps,
): Promise<string[] | null> {
  await deps.sleep(PAGE_DELAY_MS);
  let places: unknown[];
  let country: unknown;
  try {
    const data = await deps.getJson(detailUrl, headers);
    if (!isObject(data)) throw new TypeError("job page is not an object"); // Python: AttributeError
    const rawInfo = data["jobPostingInfo"];
    const info = truthy(rawInfo) ? rawInfo : {};
    if (!isObject(info)) throw new TypeError("jobPostingInfo is not an object");
    // Python: list(info.get("additionalLocations") or [])
    const extra = info["additionalLocations"];
    let extraList: unknown[];
    if (!truthy(extra)) extraList = [];
    else if (Array.isArray(extra)) extraList = extra;
    else if (typeof extra === "string") extraList = [...extra]; // single letters; never an Indian place
    else if (isObject(extra)) extraList = Object.keys(extra);
    else throw new TypeError("additionalLocations is not a list"); // Python: TypeError
    places = [info["location"], ...extraList];
    country = info["country"];
    if (isObject(country)) country = country["descriptor"];
  } catch (error) {
    if (error instanceof OutOfTimeError) throw error;
    deps.log(
      `Workday job page unreadable: ${detailUrl} (${errorText(error)}). Keeping this and the other unchecked ` +
        "multi-location jobs of this company without opening more job pages",
    );
    return null;
  }
  // keep the first of repeated places, in order (dict.fromkeys)
  const matches = [...new Set(places.filter((p): p is string => typeof p === "string" && isIndianPlace(p)))];
  if (matches.length === 0 && typeof country === "string" && isIndianPlace(country)) return [country];
  return matches;
}

export function errorText(error: unknown): string {
  if (error instanceof Error) return `${error.name}: ${error.message}`.slice(0, 300);
  return String(error).slice(0, 300);
}

export interface WorkdayScan {
  jobs: Job[];
  // true when the list was read to its end (or WORKDAY_MAX_PAGES); false when time ran out
  complete: boolean;
  // where the next scan should start when complete is false (a page boundary)
  nextOffset: number;
}

/**
 * fetch_workday for slug 'tenant/wdN/Site'. With startOffset 0 and complete=true the jobs are exactly what the
 * Python reader returns. When time runs out, the page being read is dropped and nextOffset points at it.
 * A resumed scan (startOffset > 0) does not trust `total` (Workday may give the real total only on the first
 * page and 0 later): it reads until an empty page or a page with fewer than WORKDAY_PAGE_SIZE entries.
 * Once deps.stopped() is true (Workday is limiting us), no further page is asked for: RateLimitedError.
 */
export async function fetchWorkday(
  slug: string,
  fetchFilter: string | null,
  cutoff: Date | null,
  knownIds: Set<string>,
  deps: WorkdayDeps,
  startOffset = 0,
): Promise<WorkdayScan> {
  const indiaOnly = (fetchFilter ?? "").trim().toLowerCase() === "india";
  const maxDetails = deps.maxDetails ?? WORKDAY_MAX_DETAILS;
  const cutoffMs = (cutoff ?? new Date(deps.now().getTime() - DEFAULT_MAX_AGE_DAYS * 86_400_000)).getTime();
  const parts = slug.split("/");
  if (parts.length !== 3) throw new Error(`Workday slug must be tenant/wdN/Site: ${slug}`);
  const [tenant, server, site] = parts;
  const base = `https://${tenant}.${server}.myworkdayjobs.com`;
  const siteApi = `${base}/wday/cxs/${tenant}/${site}`;
  const api = `${siteApi}/jobs`;
  const headers = { ...BROWSER_HEADERS, "Origin": base, "Referer": `${base}/${site}` };

  let detailsRead = 0;
  let detailsStopped = false; // true after a job page fails or the limit is reached
  const jobs: Job[] = [];
  let offset = startOffset;
  let total: unknown = undefined; // Python: None until the first answer
  const resumed = startOffset > 0;
  // The page limit counts from the top of the list, so a scan spread over several calls reads the same
  // WORKDAY_MAX_PAGES pages as the Python reader does in one go (nothing past them).
  for (let page = Math.floor(startOffset / WORKDAY_PAGE_SIZE); page < WORKDAY_MAX_PAGES; page++) {
    if (deps.stopped?.()) throw new RateLimitedError(`Workday ${slug}: limited (429); stopping this company`);
    const pageJobs: Job[] = [];
    let postings: unknown[];
    try {
      const payload = { appliedFacets: {}, limit: WORKDAY_PAGE_SIZE, offset, searchText: fetchFilter || "" };
      const data = await deps.postJson(api, payload, headers);
      if (!isObject(data)) throw new TypeError("Workday answer is not an object");
      if (total === undefined || total === null) total = "total" in data ? data["total"] : 0;
      const rawPostings = "jobPostings" in data ? data["jobPostings"] : [];
      if (!Array.isArray(rawPostings)) throw new TypeError("jobPostings is not a list");
      postings = rawPostings;
      for (const item of postings) {
        if (!isObject(item)) throw new TypeError("job posting is not an object");
        const path = item["externalPath"];
        if (!path || typeof path !== "string") continue; // headers and featured items have no job link
        const location = typeof item["locationsText"] === "string" ? item["locationsText"] as string : "";
        // Some companies (Accenture) leave the location blank, but the link still names the city.
        let place = location || cityFromPath(path);
        const postedAt = workdayPostedAt(item["postedOn"], deps.now());
        let unverified = false;
        if (indiaOnly && place && isManyPlaces(place)) {
          const posted = parsePosted(postedAt);
          if (knownIds.has(path)) {
            // already stored, so it was checked before; its places do not change
          } else if (posted !== null && posted.getTime() < cutoffMs) {
            unverified = true; // too old: filterRecent drops it anyway
          } else if (detailsStopped) {
            unverified = true; // a job page failed or the limit was reached
          } else if (detailsRead >= maxDetails) {
            detailsStopped = unverified = true;
            deps.log(`Workday ${slug}: over ${maxDetails} multi-location jobs; keeping the rest unchecked`);
          } else {
            detailsRead += 1;
            const india = await workdayIndiaPlaces(`${siteApi}${path}`, headers, deps);
            if (india === null) {
              detailsStopped = unverified = true; // the site is failing or limiting us
            } else if (india.length === 0) {
              continue; // none of its places is in India
            } else {
              place = india.join("; ");
            }
          }
        } else if (indiaOnly && place && !isIndianPlace(place)) {
          continue;
        }
        const title = item["title"];
        pageJobs.push({
          external_id: path,
          title: typeof title === "string" ? title : "",
          location: place,
          url: `${base}/${site}${path}`,
          posted_at: postedAt,
          unverified,
        });
      }
    } catch (error) {
      if (error instanceof OutOfTimeError) return { jobs, complete: false, nextOffset: offset };
      throw error;
    }
    jobs.push(...pageJobs);
    offset += WORKDAY_PAGE_SIZE;
    if (postings.length === 0) break;
    if (resumed) {
      if (postings.length < WORKDAY_PAGE_SIZE) break; // the last page
    } else {
      if (typeof total !== "number") throw new TypeError("Workday answer has no total"); // Python: TypeError
      if (offset >= total) break;
    }
    try {
      await deps.sleep(PAGE_DELAY_MS);
    } catch (error) {
      if (error instanceof OutOfTimeError) return { jobs, complete: false, nextOffset: offset };
      throw error;
    }
  }
  return { jobs, complete: true, nextOffset: 0 };
}

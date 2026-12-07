// Real network access for the Workday reader (WorkdayDeps), with the Edge Function's time limit.
// Like _request_with_retry in fetchers.py: a 429 ("too many requests") is retried after Retry-After (or 5 s,
// 10 s), other errors raise. Unlike the PC we never sleep long: when Workday asks for more than
// MAX_429_WAIT_MS, or a third 429 comes, we give up (RateLimitedError) so the run can stop politely.
// Each request waits at most 15 s (TIMEOUT_SECONDS), and never past the run's deadline (OutOfTimeError).
import { OutOfTimeError, RateLimitedError, type WorkdayDeps } from "./workday.ts";

export const TIMEOUT_MS = 15_000;
export const MAX_ATTEMPTS = 3;
export const MAX_429_WAIT_MS = 10_000;
export const MIN_REQUEST_MS = 2_000; // do not start a request with less time than this left

export interface Clock {
  now(): number; // milliseconds, like Date.now()
  sleep(ms: number): Promise<void>;
}

export const realClock: Clock = {
  now: () => Date.now(),
  sleep: (ms) => new Promise((resolve) => setTimeout(resolve, ms)),
};

export class HttpError extends Error {
  constructor(public status: number, url: string) {
    super(`HTTP ${status} for ${url}`);
    this.name = "HttpError";
  }
}

/** Seconds to wait after a 429, as _retry_after_seconds in fetchers.py: Retry-After (digits, max 60) or 5 x try. */
export function retryAfterMs(response: Response, attempt: number): number {
  const value = (response.headers.get("Retry-After") ?? "").trim();
  if (/^\d+$/.test(value)) return Math.min(Number(value), 60) * 1000;
  return 5000 * attempt;
}

export interface RunState {
  deadline: number; // clock time after which no request may run
  rateLimited: boolean; // set when Workday kept answering 429
}

export function makeWorkdayDeps(
  state: RunState,
  fetchFn: typeof fetch = fetch,
  clock: Clock = realClock,
  log: (message: string) => void = console.log,
): WorkdayDeps {
  async function send(method: string, url: string, headers: Record<string, string>, body?: string) {
    for (let attempt = 1; attempt <= MAX_ATTEMPTS; attempt++) {
      const left = state.deadline - clock.now();
      if (left < MIN_REQUEST_MS) throw new OutOfTimeError();
      const limit = Math.min(TIMEOUT_MS, left);
      const controller = new AbortController();
      const timer = setTimeout(() => controller.abort(), limit);
      try {
        let response: Response;
        let text: string;
        try {
          response = await fetchFn(url, { method, headers, body, signal: controller.signal });
          if (response.status === 429) {
            await response.body?.cancel();
            const wait = retryAfterMs(response, attempt);
            const fits = clock.now() + wait + MIN_REQUEST_MS <= state.deadline;
            if (attempt < MAX_ATTEMPTS && wait <= MAX_429_WAIT_MS && fits) {
              log(`Workday answered 429; trying again in ${wait / 1000} s: ${url}`);
              await clock.sleep(wait);
              continue;
            }
            state.rateLimited = true;
            throw new RateLimitedError(`Workday answered 429 (too many requests) for ${url}`);
          }
          if (!response.ok) {
            await response.body?.cancel();
            throw new HttpError(response.status, url);
          }
          text = await response.text();
        } catch (error) {
          if (controller.signal.aborted) {
            // Our own timer fired. Cut short by the run's deadline = out of time; else a normal timeout.
            if (limit < TIMEOUT_MS) throw new OutOfTimeError();
            throw new Error(`timed out after ${TIMEOUT_MS / 1000} s: ${url}`);
          }
          throw error;
        }
        return JSON.parse(text); // a page that is not JSON raises SyntaxError (Python: ValueError)
      } finally {
        clearTimeout(timer);
      }
    }
    throw new Error("unreachable");
  }

  return {
    postJson: (url, payload, headers) =>
      send("POST", url, { ...headers, "Content-Type": "application/json" }, JSON.stringify(payload)),
    getJson: (url, headers) => send("GET", url, headers),
    sleep: (ms) => clock.sleep(ms),
    now: () => new Date(clock.now()),
    log,
    stopped: () => state.rateLimited,
  };
}

// Safe downloads for government notices, like code/watcher/psu_download.py: only http/https, no links to private or
// local addresses, at most 15 MB, at most 60 s per download (and never past the run's deadline), redirects followed
// by hand (each new address is checked too). Unlike the PC nothing is saved to disk.
// Certificates are always checked. bel-india.in sends an incomplete certificate chain that Deno refuses
// ("invalid peer certificate"); that company simply stays with the PC (see checker.ts).
import { HttpError, OutOfTimeError } from "./errors.ts";
import { hostname, port, urljoin, urlsplit } from "./urls.ts";

export { HttpError, OutOfTimeError };

export const MAX_BYTES = 15 * 1024 * 1024;
export const MAX_DOWNLOAD_MS = 60_000;
export const MAX_REDIRECTS = 5;
export const HEADERS_TIMEOUT_MS = 40_000; // Python: 15 s to connect + 25 s for the first data
export const PIECE_TIMEOUT_MS = 25_000; // between two pieces of data
export const MIN_REQUEST_MS = 3_000; // do not start a request with less time than this left
export const MAX_ATTEMPTS = 3; // only a 429 ("too many requests") is tried again
export const MAX_429_WAIT_MS = 10_000;
export const HEADERS: Record<string, string> = {
  "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36",
  "Accept": "text/html,application/pdf;q=0.9,*/*;q=0.8",
  "Accept-Language": "en-US,en;q=0.9",
};
const REDIRECTS = new Set([301, 302, 303, 307, 308]);

export interface Clock {
  now(): number; // milliseconds, like Date.now()
  sleep(ms: number): Promise<void>;
}

export const realClock: Clock = {
  now: () => Date.now(),
  sleep: (ms) => new Promise((resolve) => setTimeout(resolve, ms)),
};

/** Looks up the addresses of a site name; null when this runtime cannot look names up. */
export type Resolver = (host: string) => Promise<string[] | null>;

let dnsWarned = false;

/** Deno.resolveDns (A and AAAA). Throws when the name does not exist, like Python's getaddrinfo. */
export const denoResolver: Resolver = async (host) => {
  const resolve = (Deno as unknown as { resolveDns?: (h: string, t: string) => Promise<string[]> }).resolveDns;
  if (typeof resolve !== "function") return null;
  const answers = await Promise.allSettled([resolve(host, "A"), resolve(host, "AAAA")]);
  const found = answers.flatMap((a) => (a.status === "fulfilled" ? a.value : []));
  if (found.length > 0) return found;
  const errors = answers.map((a) => (a.status === "rejected" ? a.reason : null));
  if (errors.every((e) => e instanceof Deno.errors.NotFound)) throw new Error(`the site name does not exist: ${host}`);
  if (!dnsWarned) {
    dnsWarned = true;
    console.warn(`Name lookups are not available here (${String(errors[0])}); only literal addresses are checked`);
  }
  return null;
};

function ipv4Parts(text: string): number[] | null {
  const parts = text.split(".");
  if (parts.length !== 4 || !parts.every((p) => /^\d{1,3}$/.test(p) && Number(p) <= 255)) return null;
  return parts.map(Number);
}

function ipv4Global([a, b, c, d]: number[]): boolean {
  // Python's ipaddress.IPv4Address.is_global (3.13)
  if (a === 0 || a === 10 || a === 127 || a >= 240) return false;
  if (a === 100 && b >= 64 && b <= 127) return false; // shared address space
  if (a === 169 && b === 254) return false;
  if (a === 172 && b >= 16 && b <= 31) return false;
  if (a === 192 && b === 168) return false;
  if (a === 192 && b === 0 && c === 0) return d === 9 || d === 10;
  if (a === 192 && b === 0 && c === 2) return false;
  if (a === 198 && (b === 18 || b === 19)) return false;
  if (a === 198 && b === 51 && c === 100) return false;
  if (a === 203 && b === 0 && c === 113) return false;
  return true;
}

function ipv6Groups(text: string): number[] | null {
  let address = text.split("%")[0].toLowerCase();
  const tail = address.match(/:(\d+\.\d+\.\d+\.\d+)$/);
  if (tail) {
    const v4 = ipv4Parts(tail[1]);
    if (!v4) return null;
    address = address.slice(0, -tail[1].length) + ((v4[0] << 8) | v4[1]).toString(16) + ":" +
      ((v4[2] << 8) | v4[3]).toString(16);
  }
  const halves = address.split("::");
  if (halves.length > 2) return null;
  const head = halves[0] ? halves[0].split(":") : [];
  const rest = halves.length === 2 && halves[1] ? halves[1].split(":") : [];
  const missing = 8 - head.length - rest.length;
  if ((halves.length === 1 && missing !== 0) || missing < 0) return null;
  const groups = [...head, ...Array(halves.length === 2 ? missing : 0).fill("0"), ...rest];
  if (groups.length !== 8 || !groups.every((g) => /^[0-9a-f]{1,4}$/.test(g))) return null;
  return groups.map((g) => Number.parseInt(g, 16));
}

function ipv6Global(g: number[]): boolean {
  if (g.every((x) => x === 0)) return false; // ::
  if (g.slice(0, 7).every((x) => x === 0) && g[7] === 1) return false; // ::1
  if (g.slice(0, 5).every((x) => x === 0) && g[5] === 0xffff) {
    return ipv4Global([g[6] >> 8, g[6] & 255, g[7] >> 8, g[7] & 255]); // IPv4 written as IPv6
  }
  if ((g[0] & 0xfe00) === 0xfc00) return false; // unique local
  if ((g[0] & 0xffc0) === 0xfe80) return false; // link local
  if (g[0] === 0x2001 && g[1] === 0x0db8) return false; // documentation
  if (g[0] === 0x2001 && g[1] < 0x200) return false; // IETF protocol assignments
  if (g[0] === 0x2002) return false; // 6to4
  if (g[0] === 0x0064 && g[1] === 0xff9b && g[2] === 1) return false;
  if (g[0] === 0x0100 && g[1] === 0 && g[2] === 0 && g[3] === 0) return false; // discard-only
  if (g[0] === 0x3fff && g[1] < 0x1000) return false;
  if ((g[0] & 0xff00) === 0xff00) return true; // multicast counts as global in Python
  return true;
}

/** True when the address (IPv4 or IPv6 text) is on the public internet. */
export function isPublicAddress(address: string): boolean {
  const v4 = ipv4Parts(address);
  if (v4) return ipv4Global(v4);
  const v6 = ipv6Groups(address);
  return v6 !== null && ipv6Global(v6);
}

/**
 * Throws unless the link is http/https and its site leads to the public internet (Python: check_address).
 * Not a full defence: the connection looks the name up again.
 */
export async function checkAddress(url: string, resolver: Resolver): Promise<void> {
  const parts = urlsplit(url);
  const host = hostname(parts);
  if ((parts.scheme !== "http" && parts.scheme !== "https") || !host) {
    throw new Error(`not a web link: ${url.slice(0, 100)}`);
  }
  port(parts); // a broken port number raises, as in Python
  if (host === "localhost" || host.endsWith(".localhost")) throw new Error(`not a public address: ${host}`);
  if (ipv4Parts(host) || host.includes(":")) {
    if (!isPublicAddress(host)) throw new Error(`not a public address: ${host}`);
    return;
  }
  const addresses = await resolver(host);
  for (const address of addresses ?? []) {
    if (!isPublicAddress(address)) throw new Error(`not a public address: ${host}`);
  }
}

export interface DownloadOptions {
  fetchFn?: typeof fetch;
  clock?: Clock;
  deadline: number; // clock time after which nothing may run (the run's limit)
  resolver?: Resolver;
  log?: (message: string) => void;
}

function retryAfterMs(response: Response, attempt: number): number {
  const value = (response.headers.get("Retry-After") ?? "").trim();
  if (/^\d+$/.test(value)) return Math.min(Number(value), 60) * 1000;
  return 5000 * attempt;
}

/**
 * Returns [final address, content]. Throws when the link is unsafe, broken, too big or too slow;
 * OutOfTimeError when the run's deadline cut it short.
 */
export async function download(url: string, options: DownloadOptions): Promise<[string, Uint8Array]> {
  const fetchFn = options.fetchFn ?? fetch;
  const clock = options.clock ?? realClock;
  const resolver = options.resolver ?? denoResolver;
  const ownLimit = clock.now() + MAX_DOWNLOAD_MS;
  const end = Math.min(ownLimit, options.deadline);
  const cutByDeadline = () => options.deadline <= ownLimit;
  let attempt = 1;
  for (let hop = 0; hop <= MAX_REDIRECTS;) {
    await checkAddress(url, resolver);
    const left = end - clock.now();
    if (left < MIN_REQUEST_MS) {
      if (cutByDeadline()) throw new OutOfTimeError();
      throw new Error(`the download is too slow: ${url.slice(0, 100)}`);
    }
    const controller = new AbortController();
    let timer = setTimeout(() => controller.abort(), Math.min(HEADERS_TIMEOUT_MS, left));
    try {
      const response = await fetchFn(url, { headers: HEADERS, redirect: "manual", signal: controller.signal });
      const location = response.headers.get("Location");
      if (REDIRECTS.has(response.status) && location !== null) {
        await response.body?.cancel();
        url = urljoin(url, location); // checked again at the top of the loop
        hop++;
        continue;
      }
      if (response.status === 429) {
        await response.body?.cancel();
        const wait = retryAfterMs(response, attempt);
        if (attempt < MAX_ATTEMPTS && wait <= MAX_429_WAIT_MS && clock.now() + wait + MIN_REQUEST_MS <= end) {
          options.log?.(`The site answered 429 (too many requests); trying again in ${wait / 1000} s: ${url.slice(0, 100)}`);
          attempt++;
          clearTimeout(timer);
          await clock.sleep(wait);
          continue;
        }
        throw new HttpError(429, url);
      }
      if (response.status >= 400) {
        await response.body?.cancel();
        throw new HttpError(response.status, url);
      }
      const pieces: Uint8Array[] = [];
      let size = 0;
      if (response.body) {
        const reader = response.body.getReader();
        while (true) {
          clearTimeout(timer);
          timer = setTimeout(() => controller.abort(), Math.max(0, Math.min(PIECE_TIMEOUT_MS, end - clock.now())));
          const { done, value } = await reader.read();
          if (done) break;
          size += value.length;
          if (size > MAX_BYTES) {
            await reader.cancel();
            throw new Error("the file is too big");
          }
          pieces.push(value);
        }
      }
      const content = new Uint8Array(size);
      let at = 0;
      for (const piece of pieces) {
        content.set(piece, at);
        at += piece.length;
      }
      return [url, content];
    } catch (error) {
      if (controller.signal.aborted) {
        if (clock.now() >= end - 50 && cutByDeadline()) throw new OutOfTimeError();
        throw new Error(`the download is too slow: ${url.slice(0, 100)}`);
      }
      throw error;
    } finally {
      clearTimeout(timer);
    }
  }
  throw new Error("too many redirects");
}

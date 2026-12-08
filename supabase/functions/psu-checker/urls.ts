// Ports of Python 3.13's urllib.parse.urlsplit / urlunsplit / urljoin / unquote and the hostname/port properties.
// The PSU reader uses a notice's full link as its id (jobs.external_id), so links must be built EXACTLY like the
// Python reader builds them; the browser-style URL class normalises differently (lower-case host, %-encoding...).

export class UrlError extends Error {
  constructor(message: string) {
    super(message);
    this.name = "ValueError";
  }
}

export interface SplitResult {
  scheme: string;
  netloc: string;
  path: string;
  query: string;
  fragment: string;
}

const USES_RELATIVE = new Set([
  "", "ftp", "http", "gopher", "nntp", "imap", "wais", "file", "https", "shttp", "mms", "prospero", "rtsp", "rtsps",
  "rtspu", "sftp", "svn", "svn+ssh", "ws", "wss",
]);
const USES_NETLOC = new Set([
  "", "ftp", "http", "gopher", "nntp", "telnet", "imap", "wais", "file", "mms", "https", "shttp", "snews", "prospero",
  "rtsp", "rtsps", "rtspu", "rsync", "svn", "svn+ssh", "sftp", "nfs", "git", "git+ssh", "ws", "wss", "itms-services",
]);
// deno-lint-ignore no-control-regex -- Python's ASCII / C0 ranges, on purpose
const C0_OR_SPACE_START = /^[\x00-\x20]+/;
// deno-lint-ignore no-control-regex -- Python's ASCII / C0 ranges, on purpose
const C0_OR_SPACE_END = /[\x00-\x20]+$/;
const UNSAFE = /[\t\r\n]/g;
const SCHEME_CHARS = /^[A-Za-z0-9+\-.]*$/;

function splitNetloc(url: string, start: number): [string, string] {
  let delim = url.length;
  for (const c of "/?#") {
    const w = url.indexOf(c, start);
    if (w >= 0) delim = Math.min(delim, w);
  }
  return [url.slice(start, delim), url.slice(delim)];
}

function partition(s: string, sep: string): [string, string, string] {
  const i = s.indexOf(sep);
  return i < 0 ? [s, "", ""] : [s.slice(0, i), sep, s.slice(i + sep.length)];
}

function rpartition(s: string, sep: string): [string, string, string] {
  const i = s.lastIndexOf(sep);
  return i < 0 ? ["", "", s] : [s.slice(0, i), sep, s.slice(i + sep.length)];
}

function isIPv4(text: string): boolean {
  const parts = text.split(".");
  return parts.length === 4 && parts.every((p) => /^\d{1,3}$/.test(p) && Number(p) <= 255 && (p === "0" || p[0] !== "0"));
}

/** Python's ipaddress.IPv6Address check (with an optional %zone), enough for urlsplit's bracket check. */
export function isIPv6(text: string): boolean {
  const [address, percent, zone] = partition(text, "%");
  if (percent && !zone) return false;
  let parts = address.split(":");
  if (parts.length < 3 || parts.length > 9) return false;
  let ipv4Tail = false;
  if (parts[parts.length - 1].includes(".")) {
    if (!isIPv4(parts[parts.length - 1])) return false;
    parts = parts.slice(0, -1).concat(["0", "0"]); // the IPv4 tail counts as two groups
    ipv4Tail = true;
  }
  const empties = parts.map((p, i) => (p === "" ? i : -1)).filter((i) => i >= 0);
  let groups: string[];
  if (empties.length === 0) groups = parts;
  else {
    // one '::' (it shows as one empty part in the middle, or two at the start or end)
    const first = empties[0];
    const last = empties[empties.length - 1];
    const okMiddle = empties.length === 1 && first > 0 && first < parts.length - 1;
    const okStart = first === 0 && parts[1] === "" && empties.length === 2 && last === 1;
    const okEnd = last === parts.length - 1 && parts[parts.length - 2] === "" && empties.length === 2 && !ipv4Tail;
    const okAll = parts.length === 3 && empties.length === 3; // '::'
    if (!(okMiddle || okStart || okEnd || okAll)) return false;
    groups = parts.filter((p) => p !== "");
    if (groups.length >= 8) return false;
  }
  if (empties.length === 0 && groups.length !== 8) return false;
  return groups.every((g) => /^[0-9a-fA-F]{1,4}$/.test(g));
}

function checkBracketedNetloc(netloc: string) {
  const hostAndPort = rpartition(netloc, "@")[2];
  const [before, open, bracketed] = partition(hostAndPort, "[");
  let hostname: string;
  if (open) {
    if (before) throw new UrlError("Invalid IPv6 URL");
    const [host, , port] = partition(bracketed, "]");
    if (port && !port.startsWith(":")) throw new UrlError("Invalid IPv6 URL");
    hostname = host;
  } else {
    hostname = partition(hostAndPort, ":")[0];
  }
  if (hostname.startsWith("v")) {
    if (!/^v[a-fA-F0-9]+\..+$/.test(hostname)) throw new UrlError("IPvFuture address is invalid");
  } else if (isIPv4(hostname)) {
    throw new UrlError("An IPv4 address cannot be in brackets");
  } else if (!isIPv6(hostname)) {
    throw new UrlError(`'${hostname}' does not appear to be an IPv4 or IPv6 address`);
  }
}

function checkNetloc(netloc: string) {
  // deno-lint-ignore no-control-regex -- Python's ASCII / C0 ranges, on purpose
  if (!netloc || /^[\x00-\x7f]*$/.test(netloc)) return;
  const n = netloc.replace(/[@:#?]/g, "");
  const normal = n.normalize("NFKC");
  if (n === normal) return;
  for (const c of "/?#@:") {
    if (normal.includes(c)) throw new UrlError(`netloc '${netloc}' contains invalid characters under NFKC normalization`);
  }
}

/** Python's urllib.parse.urlsplit(url, scheme). Throws UrlError (Python: ValueError) for broken addresses. */
export function urlsplit(url: string, scheme = ""): SplitResult {
  url = url.replace(C0_OR_SPACE_START, "").replace(UNSAFE, "");
  scheme = scheme.replace(C0_OR_SPACE_START, "").replace(C0_OR_SPACE_END, "").replace(UNSAFE, "");
  let netloc = "";
  let query = "";
  let fragment = "";
  const i = url.indexOf(":");
  if (i > 0 && /^[A-Za-z]/.test(url) && SCHEME_CHARS.test(url.slice(0, i))) {
    scheme = url.slice(0, i).toLowerCase();
    url = url.slice(i + 1);
  }
  if (url.startsWith("//")) {
    [netloc, url] = splitNetloc(url, 2);
    if ((netloc.includes("[") && !netloc.includes("]")) || (netloc.includes("]") && !netloc.includes("["))) {
      throw new UrlError("Invalid IPv6 URL");
    }
    if (netloc.includes("[") && netloc.includes("]")) checkBracketedNetloc(netloc);
  }
  if (url.includes("#")) [url, , fragment] = partition(url, "#");
  if (url.includes("?")) [url, , query] = partition(url, "?");
  checkNetloc(netloc);
  return { scheme, netloc, path: url, query, fragment };
}

/** Python's urllib.parse.urlunsplit(). */
export function urlunsplit(parts: SplitResult): string {
  const { scheme, netloc, query, fragment } = parts;
  let url = parts.path;
  if (netloc) {
    if (url && url[0] !== "/") url = "/" + url;
    url = "//" + netloc + url;
  } else if (url.startsWith("//")) {
    url = "//" + url;
  } else if (scheme && USES_NETLOC.has(scheme) && (!url || url[0] === "/")) {
    url = "//" + url;
  }
  if (scheme) url = scheme + ":" + url;
  if (query) url = url + "?" + query;
  if (fragment) url = url + "#" + fragment;
  return url;
}

/** Python's urllib.parse.urljoin(base, url). */
export function urljoin(base: string, url: string): string {
  if (!base) return url;
  if (!url) return base;
  const b = urlsplit(base);
  const u = urlsplit(url, b.scheme);
  let { netloc, path, query, fragment } = u;
  const scheme = u.scheme;
  if (scheme !== b.scheme || !USES_RELATIVE.has(scheme)) return url;
  if (USES_NETLOC.has(scheme)) {
    if (netloc) return urlunsplit({ scheme, netloc, path, query, fragment });
    netloc = b.netloc;
  }
  if (!path) {
    // RFC 3986: the base's path, and its query unless the link has one; the fragment is always the link's
    path = b.path;
    if (!query) query = b.query;
    return urlunsplit({ scheme, netloc, path, query, fragment });
  }
  const baseParts = b.path.split("/");
  if (baseParts[baseParts.length - 1] !== "") baseParts.pop(); // the last part is a file, not a folder
  let segments: string[];
  if (path.startsWith("/")) {
    segments = path.split("/");
  } else {
    segments = baseParts.concat(path.split("/"));
    if (segments.length > 2) {
      // leave out empty middle parts, which would make '//' when joined again
      segments = [segments[0], ...segments.slice(1, -1).filter((s) => s !== ""), segments[segments.length - 1]];
    }
  }
  const resolved: string[] = [];
  for (const seg of segments) {
    if (seg === "..") resolved.pop();
    else if (seg !== ".") resolved.push(seg);
  }
  const lastSeg = segments[segments.length - 1];
  if (lastSeg === "." || lastSeg === "..") resolved.push("");
  return urlunsplit({ scheme, netloc, path: resolved.join("/") || "/", query, fragment });
}

/** Python's SplitResult.hostname: lower-case host without user, port and brackets, or null. */
export function hostname(parts: SplitResult): string | null {
  const host = hostinfo(parts.netloc)[0];
  if (!host) return null;
  const [name, percent, zone] = partition(host, "%");
  return name.toLowerCase() + percent + zone;
}

function hostinfo(netloc: string): [string, string | null] {
  const info = rpartition(netloc, "@")[2];
  const [, open, bracketed] = partition(info, "[");
  let host: string;
  let port: string;
  if (open) {
    let rest: string;
    [host, , rest] = partition(bracketed, "]");
    port = partition(rest, ":")[2];
  } else {
    [host, , port] = partition(info, ":");
  }
  return [host, port || null];
}

/** Python's SplitResult.port: the port number, null when none, UrlError when it is not a valid port. */
export function port(parts: SplitResult): number | null {
  const text = hostinfo(parts.netloc)[1];
  if (text === null) return null;
  if (!/^[0-9]+$/.test(text)) throw new UrlError(`Port could not be cast to integer value as '${text}'`);
  const value = Number.parseInt(text, 10);
  if (value > 65535) throw new UrlError("Port out of range 0-65535");
  return value;
}

const PERCENT = /%([0-9a-fA-F]{2})/;

/** Python's urllib.parse.unquote(text) (UTF-8, broken sequences become U+FFFD). */
export function unquote(text: string): string {
  if (!text.includes("%")) return text;
  // Python decodes each run of ASCII letters separately; other letters are kept as they are.
  // deno-lint-ignore no-control-regex -- Python's ASCII / C0 ranges, on purpose
  return text.replace(/[\x00-\x7f]+/g, (run) => {
    if (!PERCENT.test(run)) return run;
    const bytes: number[] = [];
    for (let i = 0; i < run.length; i++) {
      if (run[i] === "%" && /^[0-9a-fA-F]{2}$/.test(run.slice(i + 1, i + 3))) {
        bytes.push(Number.parseInt(run.slice(i + 1, i + 3), 16));
        i += 2;
      } else bytes.push(run.charCodeAt(i));
    }
    return new TextDecoder("utf-8", { ignoreBOM: true }).decode(new Uint8Array(bytes));
  });
}

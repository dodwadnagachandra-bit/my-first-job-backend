// Python-compatible regular expressions and string helpers, so the PSU rules written for Python's `re` module
// (code/watcher/psu_page.py, psu_rules.py) give the SAME matches here.
// Differences handled: Python's \w, \d, \s and \b know every language (Devanagari letters are word letters, Hindi
// digits are digits), JavaScript's only know ASCII; Python's '.' and '$' treat a final newline differently; Python
// accepts escapes like \- and a literal '{' that JavaScript's 'u' mode refuses.

// Python's \w = letters, digits/numbers and '_' (str.isalnum() or '_'). Vowel signs (category M) are NOT in it.
const WORD = String.raw`\p{L}\p{N}_`;
// Python's \s and str.split() = these characters (str.isspace()). JavaScript's \s differs: it has \ufeff, lacks
// \x1c-\x1f and \x85.
export const PY_SPACE = String.raw`\t\n\v\f\r\x1c-\x20\x85\xa0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000`;
const BOUNDARY = `(?:(?<=[${WORD}])(?![${WORD}])|(?<![${WORD}])(?=[${WORD}]))`;
const NOT_BOUNDARY = `(?:(?<=[${WORD}])(?=[${WORD}])|(?<![${WORD}])(?![${WORD}]))`;
const SYNTAX = new Set([..."^$\\.*+?()[]{}|/"]);
const QUANTIFIER = /^\{\d*(?:,\d*)?\}/;

// Which letters a text has decides which version of a pattern reads it. The matches are the same; the difference is
// computing time, which limits a call of the Edge Function: every \b holds four tables of all the world's letters in
// the "all" version, so compiling the long patterns took about half a second in every call.
//   ascii: no letters or numbers outside ASCII (nearly every title);
//   hindi: ASCII and Devanagari ones only (the bilingual notices);
//   folded: also others (one 'â' in a page is enough). No pattern names such a letter, so each is read as one and the
//           same Devanagari letter, a digit as the Devanagari digit of the same value; the matches are cut out of the
//           real text;
//   all: letters that take two places, or that equal an ASCII letter when the case is ignored.
type Letters = "ascii" | "hindi" | "folded" | "all";
const HINDI_WORD = String.raw`A-Za-z0-9_\u0904-\u0939\u093d\u0950\u0958-\u0961\u0966-\u096f\u0971-\u097f`;
const HINDI_BOUNDARY = `(?:(?<=[${HINDI_WORD}])(?![${HINDI_WORD}])|(?<![${HINDI_WORD}])(?=[${HINDI_WORD}]))`;
// deno-lint-ignore no-control-regex -- everything outside ASCII, on purpose
const BEYOND_ASCII = /(?![\x00-\x7f])[\p{L}\p{N}]/u;
// deno-lint-ignore no-control-regex
const BEYOND_HINDI = /(?![\x00-\x7f\u0900-\u097f])[\p{L}\p{N}]/gu;
const NOT_FOLDED = /[\u0130\u0131\u017f\u212a]|(?=[\u{10000}-\u{10ffff}])[\p{L}\p{N}]/u;
const ANY_LETTER = "\u0904"; // in none of the patterns
let lastText = "";
let lastLetters: Letters = "ascii";
let lastFolded = "";

function fold(text: string): string {
  return text.replace(BEYOND_HINDI, (ch) => DIGIT.test(ch) ? String.fromCharCode(0x966 + digitValue(ch)) : ANY_LETTER);
}

function lettersOf(text: string): Letters {
  if (text !== lastText) { // the same text is mostly read by many patterns in a row
    lastLetters = !BEYOND_ASCII.test(text) ? "ascii" : text.search(BEYOND_HINDI) < 0 ? "hindi" : NOT_FOLDED.test(text) ? "all" : "folded";
    lastFolded = lastLetters === "folded" ? fold(text) : "";
    lastText = text;
  }
  return lastLetters;
}

/** A Python pattern with its versions for the kinds of text above, each made when it is first needed. */
class PyRegExp extends RegExp {
  private versions: Partial<Record<Letters, RegExp>> = {};

  constructor(private pattern: string, private dotAllMode: boolean, jsFlags: string) {
    super(translate(pattern, dotAllMode, "ascii"), jsFlags);
  }

  // test(), replace() and search() all go through exec(); findAll() and matchAt() below too.
  override exec(text: string): RegExpExecArray | null {
    const letters = lettersOf(text);
    const folded = letters === "folded";
    const version = this.versions[letters] ??= new RegExp(
      translate(this.pattern, this.dotAllMode, folded ? "hindi" : letters), this.flags + (folded ? "d" : ""));
    version.lastIndex = this.lastIndex;
    const found = version.exec(folded ? lastFolded : text);
    this.lastIndex = version.lastIndex;
    if (found && folded) {
      found.indices!.forEach((place, i) => {
        if (place) found[i] = text.slice(...place);
      });
      found.input = text;
    }
    return found;
  }
}

/**
 * Translates a Python regular expression into an equivalent JavaScript one ('u' mode).
 * flags: Python flags 'i' (IGNORECASE) and 's' (DOTALL), plus JavaScript's 'g' and 'y' when needed.
 */
export function py(pattern: string, flags = ""): RegExp {
  const jsFlags = "u" + [...flags].filter((f) => "igy".includes(f)).join("");
  return new PyRegExp(pattern, flags.includes("s"), jsFlags);
}

/** The JavaScript source of a Python pattern that knows the letters of every language. */
export function pySource(pattern: string, dotAll = false): string {
  return translate(pattern, dotAll, "all");
}

function translate(p: string, dotAll: boolean, letters: Letters): string {
  let out = "";
  let inClass = false;
  let classFirst = false; // just after '[' or '[^': a ']' here is a literal
  for (let i = 0; i < p.length; i++) {
    const c = p[i];
    if (c === "\\") {
      const n = p[++i];
      if (n === undefined) throw new Error(`bad pattern (ends with \\): ${p}`);
      out += inClass ? classEscape(n, p, letters) : escape(n, letters);
      classFirst = false;
      continue;
    }
    if (inClass) {
      if (c === "]" && !classFirst) inClass = false;
      else if (c === "[" || (c === "]" && classFirst)) {
        out += "\\" + c;
        classFirst = false;
        continue;
      }
      out += c;
      classFirst = false;
      continue;
    }
    if (c === "[") {
      inClass = true;
      classFirst = true;
      out += "[";
      if (p[i + 1] === "^") {
        out += "^";
        i++;
      }
      continue;
    }
    if (c === ".") out += dotAll ? String.raw`[\s\S]` : String.raw`[^\n]`;
    else if (c === "$") out += String.raw`(?=\n?(?![\s\S]))`; // Python: the end, or before a final newline
    else if (c === "{") {
      const q = QUANTIFIER.exec(p.slice(i));
      if (q && /\d/.test(q[0]) && out.length > 0) {
        out += q[0].startsWith("{,") ? "{0," + q[0].slice(2) : q[0]; // Python's {,5} = {0,5}
        i += q[0].length - 1;
      } else out += "\\{"; // Python reads a '{' that is not a repeat count as a letter
    } else if (c === "}") out += "\\}";
    else if (c === "(" && p.startsWith("(?P", i)) throw new Error(`named groups are not supported: ${p}`);
    else out += c;
  }
  if (inClass) throw new Error(`bad pattern (unclosed [): ${p}`);
  return out;
}

function escape(n: string, letters: Letters): string {
  if (letters === "ascii" && "wWdDbB".includes(n)) return "\\" + n;
  if (letters === "hindi") {
    if (n === "w") return `[${HINDI_WORD}]`;
    if (n === "W") return `[^${HINDI_WORD}]`;
    if (n === "d") return String.raw`[0-9\u0966-\u096f]`;
    if (n === "D") return String.raw`[^0-9\u0966-\u096f]`;
    if (n === "b") return HINDI_BOUNDARY;
  }
  switch (n) {
    case "w":
      return `[${WORD}]`;
    case "W":
      return `[^${WORD}]`;
    case "d":
      return String.raw`\p{Nd}`;
    case "D":
      return String.raw`\P{Nd}`;
    case "s":
      return `[${PY_SPACE}]`;
    case "S":
      return `[^${PY_SPACE}]`;
    case "b":
      return BOUNDARY;
    case "B":
      return NOT_BOUNDARY;
    case "A":
      return "^";
    case "Z":
      return String.raw`(?![\s\S])`;
  }
  if ("tnrfv0".includes(n) || n === "x" || n === "u") return "\\" + n; // the same in both
  if (/[0-9]/.test(n)) return "\\" + n; // back reference
  if (SYNTAX.has(n)) return "\\" + n;
  if (/[a-zA-Z]/.test(n)) throw new Error(`unsupported escape \\${n}`);
  return n; // \- \' \" \  ... are plain letters
}

function classEscape(n: string, p: string, letters: Letters): string {
  if (letters === "ascii" && "wd".includes(n)) return "\\" + n;
  if (letters === "hindi" && n === "w") return HINDI_WORD;
  if (letters === "hindi" && n === "d") return String.raw`0-9\u0966-\u096f`;
  switch (n) {
    case "w":
      return WORD;
    case "d":
      return String.raw`\p{Nd}`;
    case "s":
      return PY_SPACE;
    case "W":
    case "D":
    case "S":
      throw new Error(`a negated shorthand inside [...] needs a hand translation: ${p}`);
  }
  if ("tnrfv0".includes(n) || n === "x" || n === "u") return "\\" + n;
  if (SYNTAX.has(n) || n === "-") return "\\" + n;
  if (/[a-zA-Z0-9]/.test(n)) throw new Error(`unsupported escape \\${n} in [...]`);
  return n;
}

const SPACE_RUN = new RegExp(`[${PY_SPACE}]+`, "u");
const SPACE_START = new RegExp(`^[${PY_SPACE}]+`, "u");
const SPACE_END = new RegExp(`[${PY_SPACE}]+$`, "u");

/** Python's text.split() (no argument): the words between whitespace. */
export function pySplit(text: string): string[] {
  return text.split(SPACE_RUN).filter((word) => word !== "");
}

/** Python's text.strip() / text.strip(chars). */
export function pyStrip(text: string, chars?: string): string {
  if (chars === undefined) return text.replace(SPACE_START, "").replace(SPACE_END, "");
  let start = 0;
  let end = text.length;
  while (start < end && chars.includes(text[start])) start++;
  while (end > start && chars.includes(text[end - 1])) end--;
  return text.slice(start, end);
}

/** Python's text.rstrip(). */
export function pyRstrip(text: string): string {
  return text.replace(SPACE_END, "");
}

// deno-lint-ignore no-control-regex -- Python's ASCII / C0 ranges, on purpose
const NON_ASCII_DIGIT = /[^\x00-\x7f]/u;
const DIGIT = /\p{Nd}/u;

/** Python's int(text) for the digits a \d+ match can hold (also Hindi digits like '२०२६'). */
export function pyInt(text: string): number {
  if (!NON_ASCII_DIGIT.test(text)) return Number.parseInt(text, 10);
  let value = 0;
  for (const ch of text) value = value * 10 + digitValue(ch);
  return value;
}

function digitValue(ch: string): number {
  // Unicode decimal digits come in runs of ten that start with zero (a few runs follow each other directly).
  let start = ch.codePointAt(0)!;
  const cp = start;
  while (DIGIT.test(String.fromCodePoint(start - 1))) start--;
  return (cp - start) % 10;
}

/** Python's len(text): letters outside the Basic Multilingual Plane (emoji) count once, as in Python. */
export function pyLen(text: string): number {
  let surrogates = 0;
  for (let i = 0; i < text.length; i++) {
    const c = text.charCodeAt(i);
    if (c >= 0xdc00 && c <= 0xdfff && i > 0) {
      const prev = text.charCodeAt(i - 1);
      if (prev >= 0xd800 && prev <= 0xdbff) surrogates++;
    }
  }
  return text.length - surrogates;
}

/** Python's len(text) > count, fast for long texts (a letter takes at most two places in a JavaScript string). */
export function pyLonger(text: string, count: number): boolean {
  if (text.length <= count) return false;
  if (text.length > count * 2) return true;
  return pyLen(text) > count;
}

/** Python's text[:count] (counted in letters, like Python). */
export function pyHead(text: string, count: number): string {
  if (count <= 0) return "";
  if (text.length <= count) return text;
  if (!/[\ud800-\udfff]/.test(text.slice(0, count * 2))) return text.slice(0, count);
  let letters = 0;
  let i = 0;
  while (i < text.length && letters < count) {
    const c = text.charCodeAt(i);
    i += c >= 0xd800 && c <= 0xdbff && i + 1 < text.length ? 2 : 1;
    letters++;
  }
  return text.slice(0, i);
}

/** Python's pattern.match(text, pos): a match that starts exactly at pos, or null. pattern must have the 'y' flag. */
export function matchAt(pattern: RegExp, text: string, pos: number): RegExpExecArray | null {
  pattern.lastIndex = pos;
  return pattern.exec(text);
}

/** Python's pattern.finditer(text) (pattern must have the 'g' flag). */
export function findAll(pattern: RegExp, text: string): RegExpExecArray[] {
  pattern.lastIndex = 0;
  const found: RegExpExecArray[] = [];
  for (let match = pattern.exec(text); match !== null; match = pattern.exec(text)) {
    found.push(match);
    if (match[0] === "") pattern.lastIndex += 1; // none of the patterns used here matches nothing at all
  }
  return found;
}

// Port of code/watcher/psu_rules.py: simple rules that pick facts out of a recruitment notice (last date, number of
// posts, qualification, age limit). The regular expressions are the Python ones, translated by pyre.ts, so both
// readers find the same facts. Dates travel as 'YYYY-MM-DD' text (sorted like dates).
import { findAll, matchAt, py, pyInt } from "./pyre.ts";

export const INDIA_OFFSET_MS = 330 * 60_000; // India is UTC+5:30

const MONTHS: Record<string, number> = {
  jan: 1, feb: 2, mar: 3, apr: 4, may: 5, jun: 6, jul: 7, aug: 8, sep: 9, oct: 10, nov: 11, dec: 12,
};
const MONTH = String.raw`(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sept?(?:ember)?|` +
  String.raw`oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)`;
const YEAR = String.raw`(?:20\d\d|(?:2[4-9]|3\d)(?!\s?:))(?!\d)`;
export const DATE = String.raw`(?:(?<!\d)\d{4}-\d{1,2}-\d{1,2}(?!\d)` +
  String.raw`|(?<!\d)\d{1,2}\s?[./-]\s?\d{1,2}\s?[./-]\s?${YEAR}` +
  String.raw`|(?<!\d)\d{1,2}\s?(?:st|nd|rd|th)?[\s.,/-]{0,3}(?:of\s+)?${MONTH}[\s.,/'-]{0,3}${YEAR}` +
  String.raw`|\b${MONTH}\.?\s+\d{1,2}(?:st|nd|rd|th)?,?\s+20\d\d(?!\d))`;
const GAP = String.raw`(?:(?!\||[.;]\s+[a-z]|\b(?:start|opening|begin|commenc|interview|exam|test|birth|age\b|crucial|publi|post(?:ed|ing)\b|` +
  String.raw`validity|valid\s+(?:up\s*to|till|until)\b|upload|update|dated?\b|adv(?:ertise|t)|issue|notif|days\b|degree|complet|earlier|previous|original|old\b|` +
  MONTH + String.raw`\b)|` + DATE + String.raw`).){0,140}?`;
const LAST_DATE_WORDS = String.raw`(?:last\s+date(?!\W+(?:and\s+time\W+)?(?:(?:of|for|to)\W+)?(?:\w+\W+){0,2}?(?:payment|pay|fees?|remit\w*|hard|print\w*)\b)|` +
  String.raw`closing\s+of\s+(?:on-?line|submission|application|registration)|closing\s+date|due\s+date|` +
  String.raw`end\s+(?:date|dt)|date\s+of\s+clos(?:ing|ure)|` +
  String.raw`(?:appl(?:y|ications?|ied)|submit(?:ted)?|submission|reach|received)\b` +
  String.raw`(?:(?!issued|certificat|born|acqui|pass|qualif|have\b|degree|complet|obtain|possess|result|experience|years|\bage\b)` +
  String.raw`[^.;|]){0,120}?(?:on\s+or\s+before|latest\s+by|not\s+later\s+than))`;
const LAST_DATE = py(LAST_DATE_WORDS + GAP + `(${DATE})`, "isg");
// 'Applications will be accepted online only from 06 OCT (1100 HRS) to 21 OCT 26'
const ACCEPTED = py(
  String.raw`\bapplications?\b[^.;|]{0,40}?\baccepted\b[^.;|]{0,30}?\bfrom\b(?:` + DATE + String.raw`|[^.;|]){0,60}?\bto\s+` +
    `(${DATE})`,
  "isg",
);
const SECOND_DATE = py(String.raw`[^\w|]*(?:(?:now|new|to|till|until|up|upto|and|or|is)\W+){0,3}` + DATE, "iy");
const CUT_OFF = py(String.raw`cut[\s-]*off|eligibility`, "i");
const ON_OR_BEFORE = py(String.raw`on\s+or\s+before|latest\s+by|not\s+later\s+than`, "i");
const OTHER_DEADLINE = py(String.raw`\bmarks\b|declar|(?<!\band\s)(?<!\bwith\s)\bfees?\b`, "i");
const GATE_EXAM = py(String.raw`GOAPS|late\s+fee`, "i");

const MOVED = py(String.raw`\b(?:extended|extension(?!\W+(?:etc|period|on|may|should|of\W+contract)\b)|` +
  String.raw`revised(?=\W+(?:to|till|until|up|upto|from|by|last|closing|due|date|\d))|` +
  String.raw`changed|postponed|shifted)\b`, "ig");
const NEW_DATE = py(
  String.raw`\W+(?:(?:further|up|upto|to|till|until|by|now|is|of|for|the|last|closing|due|date|submission|receipt|online|` +
    String.raw`applications?|registration|apply)\W+){0,9}(from\W+)?(${DATE})(?:\W+(?:up\s*)?(?:to|till|until)\W+(${DATE}))?`,
  "iy",
);
const APPLYING = py(
  String.raw`last\s+date|clos(?:ing|ure)|due\s+date|end\s+(?:date|dt)|\bapplications?\b|submission|registration`,
  "i",
);
const MOVED_DATE = py(String.raw`\W+(?:(?:of|the|in)\W+)*(?:last|closing|due)?\W*date\b`, "iy");
const NOT_APPLYING = py(
  String.raw`\bfees?\b|remit|contract|tenure|training|engagement|appointment|period|term\b|validity|service|relax|facilit`,
  "i",
);
const SENTENCE_END = py(String.raw`[.;|]\s`, "g");
const NUMBER = py(String.raw`\d+`, "g");
const MONTH_RE = py(MONTH, "i");

const TOTAL_POSTS = py(
  String.raw`total\s+(?:(?:number|no\.?|nos\.?)\s*of\s+)?(?:posts?|vacanc(?:y|ies)|seats?)\s*[:=–-]?\s*(\d{1,5})(?!\d|[./-]\d)` +
    String.raw`|total\s*[:=–-]?\s*(\d{1,5})\s+(?:posts|vacancies|seats)\b` +
    String.raw`|(?:number|no\.?|nos\.?)\s*of\s+(?:posts?|vacanc(?:y|ies))\s*[:=–-]\s*(\d{1,5})(?!\d|[./-]\d)`,
  "ig",
);
const HEAD_LETTERS = 3000; // further down, '2 posts' may be only a part of the total
const PLAIN_POSTS = py(
  String.raw`(?<![\d./-])(\d{1,5})\s*(?:\([a-z\s-]{2,30}\)\s*)?(?:posts|vacancies)\b` +
    String.raw`(?!\s+(?:is|are|reserved|for\s+(?:sc|st|obc|pw)))`,
  "ig",
);

// Names that contain 'Electronics' but say nothing about the qualification.
const COMPANY_NAMES = py(
  String.raw`bharat\s+electronics|electronics\s+corp\w*\.?\s+of|(?:ministry|department|dept\.?)\s+of\s+electronics|` +
    String.raw`electronics?\s+(?:city|niketan|complex|factory)|electronics\s+(?:and|&)\s+radar|` +
    String.raw`(?:professional|strategic|industrial|consumer|power|defence|opto)[\s-]*electronics|electronics?\s+mechanic`,
  "ig",
);
const QUALIFICATIONS: [string, RegExp][] = [
  ["B.E/B.Tech", py(
    String.raw`\bB\.\s?E\b|\bB\.?\s?Tech|\bBE\s*/|bachelor\S*\s+(?:degree\s+)?(?:of|in)\s+(?:engineering|technology)|` +
      String.raw`engineering\s+graduate|degree\s+in\s+engineering`,
    "i",
  )],
  ["Electronics/ECE", py(String.raw`electronics|\bECE\b|\bE\s?&\s?C\b`, "i")],
  ["GATE score", py( // no IGNORECASE, as in Python: 'gate' (a door) is not the exam
    String.raw`\bGATE\b[\s–-]*(?:20\d\d|scores?|exam)|(?:through|valid|thru)\s+GATE\b|Graduate\s+Aptitude\s+Test\s+in\s+Engineering`,
  )],
  ["Diploma", py(String.raw`\bdiploma\b`, "i")],
];

const AGE = py(
  String.raw`(?:(?:upper|maximum)\s+age(?:\s+limit)?|age\s+limit)` +
    String.raw`(?:(?!relax|experience|service|widow|minimum|disab|\bSC\b|\bST\b|\bOBC|PwB?D|\d\d\s*(?:years|yrs)).){0,110}?` +
    String.raw`(?<!\d)(\d\d)\s*(?:years|yrs)`,
  "isg",
);

function daysInMonth(year: number, month: number): number {
  return new Date(Date.UTC(year, month, 0)).getUTCDate();
}

function iso(year: number, month: number, day: number): string {
  return `${String(year).padStart(4, "0")}-${String(month).padStart(2, "0")}-${String(day).padStart(2, "0")}`;
}

/** '10.12.2026', '10.12.26', '10th December, 2026', 'Dec 10, 2026' or '2026-12-10' -> 'YYYY-MM-DD', or null. */
export function parseDate(text: string): string | null {
  const numbers = findAll(NUMBER, text).map((m) => pyInt(m[0]));
  const month = MONTH_RE.exec(text);
  if (month) numbers.splice(1, 0, MONTHS[month[0].slice(0, 3).toLowerCase()]);
  if (numbers.length !== 3) return null;
  const [year, middle, day] = numbers[0] > 31 ? numbers : [...numbers].reverse(); // Indian notices: day.month.year
  const fullYear = year > 99 ? year : 2000 + year;
  if (fullYear < 1 || fullYear > 9999 || middle < 1 || middle > 12 || day < 1 || day > daysInMonth(fullYear, middle)) {
    return null; // Python's date() refuses it, for example 31.02.2026
  }
  return iso(fullYear, middle, day);
}

function lastPiece(text: string): string {
  const end = findAll(SENTENCE_END, text).at(-1);
  return end ? text.slice(end.index + end[0].length) : text;
}

/** (the new last dates after an extension, true when an extension is mentioned without a clear new date) */
function movedDates(text: string): [Set<string>, boolean] {
  const dates = new Set<string>();
  let unclear = false;
  for (const word of findAll(MOVED, text)) {
    const start = word.index;
    const end = start + word[0].length;
    const before = text.slice(Math.max(0, start - 120), start);
    const sentence = lastPiece(before);
    if (!matchAt(MOVED_DATE, text, end) && !APPLYING.test(sentence)) {
      if (NOT_APPLYING.test(sentence) || !APPLYING.test(before)) continue; // 'the training may be extended'
    }
    const found = matchAt(NEW_DATE, text, end);
    const day = found ? parseDate(found[3] || found[2]) : null;
    if (day && (found![3] || !found![1])) dates.add(day);
    else unclear = true; // 'extended by two weeks'
  }
  return [dates, unclear];
}

function maxOf(values: Iterable<string>): string {
  let best = "";
  for (const v of values) if (v > best) best = v;
  return best;
}

/**
 * The last date to apply as 'YYYY-MM-DD', '' when one is mentioned but unclear, or null when there is none.
 * A wrong date in the past would hide a live opening, so every doubt gives ''.
 */
export function readLastDate(text: string): string | null {
  const [moved, movedUnclear] = movedDates(text);
  let unclear = movedUnclear;
  const dates = new Set<string>();
  const doubtful = new Set<string>();
  for (const match of findAll(LAST_DATE, text)) {
    const day = parseDate(match[1]);
    const start = match.index;
    const end = start + match[0].length;
    if (!day || GATE_EXAM.test(text.slice(Math.max(0, start - 80), end))) continue;
    const sentence = lastPiece(text.slice(Math.max(0, start - 80), start)) + match[0];
    if (CUT_OFF.test(sentence) || (ON_OR_BEFORE.test(match[0]) && OTHER_DEADLINE.test(sentence))) {
      doubtful.add(day);
      continue;
    }
    dates.add(day);
    if (moved.size === 0 && matchAt(SECOND_DATE, text, end)) unclear = true; // 'Last date 01.12.2026 / 15.12.2026'
  }
  for (const match of findAll(ACCEPTED, text)) {
    const day = parseDate(match[1]);
    if (day) dates.add(day);
  }
  const all = new Set([...dates, ...moved]);
  if (unclear || (moved.size > 0 && !moved.has(maxOf(all))) || (moved.size === 0 && dates.size > 1)) return "";
  const found = moved.size > 0 ? moved : dates;
  if (found.size > 0 && doubtful.size > 0 && maxOf(doubtful) > maxOf(found)) return ""; // the later date may be the real one
  return found.size > 0 ? maxOf(found) : null;
}

/** True when the last date ('YYYY-MM-DD' or null) is before today in India. */
export function hasPassed(lastDate: string | null | undefined, now: Date): boolean {
  return !!lastDate && lastDate < indiaToday(now);
}

export function indiaToday(now: Date): string {
  return new Date(now.getTime() + INDIA_OFFSET_MS).toISOString().slice(0, 10);
}

/** Total number of posts, only when the notice gives exactly one number. */
export function findPosts(text: string): number | null {
  const pairs: [RegExp, string][] = [[TOTAL_POSTS, text], [PLAIN_POSTS, text.slice(0, HEAD_LETTERS)]];
  for (const [pattern, part] of pairs) {
    const numbers = new Set<number>();
    for (const match of findAll(pattern, part)) {
      const value = pyInt(match.slice(1).find((g) => g) as string);
      if (value && !(value >= 1950 && value <= 2050)) numbers.add(value); // 'Act 2016 posts'
    }
    if (numbers.size > 0) return numbers.size === 1 ? [...numbers][0] : null;
  }
  return null;
}

/** Which qualifications (the ones that matter to an engineering graduate) the notice mentions. */
export function findQualifications(text: string): string[] {
  const cleaned = text.replace(COMPANY_NAMES, " ");
  return QUALIFICATIONS.filter(([, pattern]) => pattern.test(cleaned)).map(([name]) => name);
}

/** Upper age limits in years, for example [28] or [32, 40, 45] when it depends on the post. */
export function findAgeLimits(text: string): number[] {
  const ages = new Set<number>();
  for (const match of findAll(AGE, text)) {
    const before = text.slice(Math.max(0, match.index - 18), match.index).toLowerCase();
    const age = pyInt(match[1]);
    if (!before.includes("relax") && age >= 18 && age <= 70) ages.add(age);
  }
  return [...ages].sort((a, b) => a - b);
}

const MONTH_NAMES = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

/** Put the last date in front of the other facts, replacing an older one. */
export function withLastDate(details: string | null | undefined, lastDate: string | null | undefined): string {
  const facts = (details ?? "").split(" | ").filter((fact) => fact && !fact.startsWith("Last date to apply"));
  if (lastDate) {
    const [y, m, d] = lastDate.split("-");
    facts.unshift(`Last date to apply: ${d} ${MONTH_NAMES[Number(m) - 1]} ${y}`);
  }
  return facts.join(" | ");
}

/** One line with the facts that were clearly found, or '' when there are none. */
export function summarise(text: string, lastDate: string | null = null): string {
  const facts: string[] = [];
  const posts = findPosts(text);
  if (posts) facts.push(`Posts: ${posts}`);
  const qualifications = findQualifications(text);
  if (qualifications.length > 0) facts.push(`Qualification mentioned: ${qualifications.join(", ")}`);
  const ages = findAgeLimits(text);
  if (ages.length === 1) facts.push(`Age limit: ${ages[0]} years`);
  else if (ages.length > 1 && ages.length <= 4) facts.push(`Age limit: ${ages.join(", ")} years (depends on the post)`);
  return withLastDate(facts.join(" | "), lastDate);
}

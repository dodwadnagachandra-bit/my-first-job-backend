// Port of code/watcher/psu_page.py: finds recruitment notices on a government company (PSU) notice page.
// Input: the page's HTML. Output: Notice objects (id, title, link, last date if the page shows one).
// Every rule, limit and quirk is the Python one, so both readers give each notice the same id and title.
import { HtmlParser } from "./html_parser.ts";
import { INDIA_OFFSET_MS, readLastDate } from "./psu_rules.ts";
import { findAll, py, pyHead, pyInt, pyLen, pyLonger, pyRstrip, pySplit, pyStrip } from "./pyre.ts";
import { hostname, type SplitResult, unquote, urljoin, urlsplit } from "./urls.ts";

// Words that make a link or its heading a recruitment notice (the last line is the same words in Hindi).
const NOTICE_WORDS = py(
  String.raw`recruit|\badv[te]|advertisement|vacanc|engag(?:ement|e\b)|apprentic|trainee|walk[-\s]*in|notification|` +
    String.raw`\bposts?\b|application.{0,40}\binvit|invit.{0,40}\bapplication|apply for|fellowship|\bJRF\b|\bintern(?:ship)?s?\b|` +
    String.raw`भर्ती|विज्ञापन|प्रशिक्षु|नियुक्ति`,
  "i",
);
// Notices that are about something other than a new opening.
const NOT_AN_OPENING = py(
  String.raw`\bresults?\b(?![\s-]*oriented)|admit\s*cards?|hall\s*ticket|call\s*letter|answer\s*keys?|response\s*sheet|` +
    String.raw`objection|score\s*card|short\s*-?\s*list|selection\s*(?:panel|list)|select(?:ed)?[-\s]*list|selected\s*candidate|` +
    String.raw`list\s+of\s+(?:\w+\s+){0,4}candidates|` +
    String.raw`candidates?\s+(?:\w+\s+)?(?:selected|recommended)|waiting\s*list|wait\s*-?list|merit\s*list|recommendations?\s+for|` +
    String.raw`cut[-\s]*off|\bmarks\b|corrigend|corringend|addend|postpone|cancel|withdrawn|` +
    String.raw`(?:interview|test|exam\w*|cbt|tentative|verification)[s)]?\s+(?:revised\s+)?schedule|` +
    String.raw`schedules?\s+(?:of|for)\b|will\s+be\s+conducted|` +
    String.raw`(?:is|are|been)\s+scheduled|\bschedules?\s*$|` +
    String.raw`date\s+of\s+conduct|successfully\s+conducted|document\s+verification|information\s+handout|exam\s+date|` +
    String.raw`\btenders?\b|\bRFP\b|\bbids?\b|quotation|expression\s+of\s+interest|empanel|\bretired\b|superannuated|` +
    String.raw`recruitment\s+rules|selection\s+methodology|exam(?:ination)?\s+pattern|syllabus|counselling|allocation\s+of|` +
    String.raw`unscrupulous|fraud|fake|caution|\bRTI\b|conduct\s+of|notice\s+regarding|\bsearch\s+committee|` +
    String.raw`engag\w*\s+(?:of\s+)?(?:[\w().-]+\s+){0,7}?advis[eo]rs?\b(?!.*(?:young\s+prof|engineer|trainee|associate))|` +
    String.raw`-\s*interview\s+(?:\([^)]*\)\s*)?for\s+selection|^interview\s+for|interview\s+list|written\s+test\s+(?:for|against)|` +
    String.raw`re-?\s*schedul|\blink\s+for|about\s*recruit|archiv|closure|\bstatus\b|^\W*notice[-_\s]*(?:no\W*)?\d|\">|` +
    String.raw`noti\w+\s+regarding\s+(?:adv|assess|exam|unfilled)|^online\s+interviews?\s+for|skip\s+to|career\s+service|` +
    String.raw`portal\s+unavailable|pertaining\s+to|jurisdiction|` +
    String.raw`नकली|अधिक\s+देखें|` +
    String.raw`कट\s*ऑफ|साक्षात्कार|परिणाम|प्रवेश\s*पत्र|शुद्धिपत्र`,
  "i",
);
const UPDATE = py(String.raw`exten(?:sion|ded)|revised`, "i");
// Documents that sit beside a notice but are not the notice itself.
const EXTRA_DOCUMENT = py(
  String.raw`annex|certificate|format(?!ion)|(?<![a-z])forms?(?![a-z])|vacancyform|proforma|\bfaqs?\b|frequently\s+asked|instruction|` +
    String.raw`user\s*manual|how\s+to\s+apply|challan|list\s+of\s+documents|break[-\s]*up|equivalence|press[-\s]*note|` +
    String.raw`compassionate|pre-?\s*registration|pay\s*scale|questionnaire|undertaking|check\s*list`,
  "i",
);
const APPLY_LINK = py(String.raw`apply|log\s*in|register|registration`, "i");
const ADVERT_LINK = py(String.raw`adv[te]|advertisement|notification|notice|detail`, "i");
const SHORT_ADVERT = py(String.raw`short|brief|employment\s*news|newspaper`, "i");
const HINDI = py(String.raw`hindi|हिंदी|हिन्दी|[-_]hin?(?=[-_.\d]|$)`, "i");
const DEVANAGARI = py(String.raw`[ऀ-ॿ]`);
const INVISIBLE = py(String.raw`[\0\u200b\u2060\ufeff]`, "g");

// Text that says nothing about the job: file sizes, reference numbers, 'click here', 'English', dates, ...
const FILE_NOTE = py(
  String.raw`[\[(][^\[\]()]*\b(?:[kmg]i?b|pdf|docx?|bytes|content is in hindi|content in hindi)\b[^\[\]()]*[\])]` +
    String.raw`|\bpdf\s*-\s*[\d.]+\s*[km]b`,
  "ig",
);
const EMPTY_WORDS_PY = String.raw`\S*[/:]\S*\d\S*|\b(?:click|here|to|the|for|of|and|in|on|a|view|read|more|download|opens?|new|window|tab|link|` +
  String.raw`pdf|docx?|file|` +
  String.raw`see|this|please|detailed?|details|full|complete|brief|short|web|newspaper|employment|news|english|hindi|bilingual|` +
  String.raw`advertisements?|adver|advt|adv|notifications?|notices?|no|number|dated?|dt|reg|recruitments?|vacanc(?:y|ies)|` +
  String.raw`careers?|jobs?|current|openings?|apply|applications?|registration|now|online|last|latest|check|closing|closed?|start|end|` +
  String.raw`posting|posted|published|updated?|updates|size|language|extended|until|till|hrs|reference|` +
  String.raw`january|february|march|april|may|june|july|august|september|october|november|december|` +
  String.raw`jan|feb|mar|apr|jun|jul|aug|sept?|oct|nov|dec)\b|`;
// Python's last part [\d\W_]+ (digits, non-word letters, '_') = everything except letters and non-decimal numbers.
const EMPTY_WORDS = new RegExp(py(EMPTY_WORDS_PY, "i").source + String.raw`[^\p{L}\p{Nl}\p{No}]+`, "giu");
const TITLE_END = py(
  String.raw`\s*(?:Read More|View More|:?\s*Click here(?: to (?:view|download|apply))?|to download form)[\s.]*$`,
  "ig",
);
const LANGUAGE_END = py(String.raw`[\s(/-]*\b(?:English|Hindi)\b[\s)]*$`, "ig");
const YEAR_PY = String.raw`(?:(?<!\d)|(?<!\d)\d\d|(?<!\d)\d{4})(20[0-4]\d)(?!\d)`;
const YEAR = py(YEAR_PY, "g");
const HAS_YEAR = py(YEAR_PY);
const SHORT_YEAR = py(String.raw`(?<![\d.])\d{1,2}[./-]\d{1,2}[./-](\d\d)(?!\d)`, "g"); // 25.2.22
// A link to a part of the site ('Central Recruitment', 'About Recruitment'), not to one notice.
const SECTION_NAME = py(
  String.raw`^(?:(?!\b(?:of|for)\b)\D)*\b(?:recruitments?|vacanc(?:y|ies)|opportunities|training)$`,
  "i",
);
const PAGE_BUTTON = py(String.raw`(?:^|&)(?:page|order|sort|lang)=`, "i");
const WHOLE_CARD = py(String.raw`closing date|last updated`, "i"); // text of a complete notice, not a title
const OLD_FOLDER = py(String.raw`/[^/]*(?:archive|-old)[^/]*/`, "i");
export const SESSION_LINK = py(String.raw`[?&;](?:token|sid|jsessionid|session\w*)=`, "i");
const ADVT_NUMBER = py(String.raw`\badv(?:ertisemen)?t[.\s]*(?:no[-.:\s]*)?([a-z0-9][\w./()-]*\d)`, "i");
const NOT_WORD_RUN = py(String.raw`\W+`, "g");
const ID_UNSAFE = /[^a-z0-9]+/g;

const MAX_PAGE_LETTERS = 3_000_000;
const MAX_LINKS = 3000;
const MAX_TITLE = 250;
const MAX_SIBLINGS = 30; // how many pieces before a link are searched for its title
const MAX_CLIMB = 9;
const MAX_TEXT_AROUND = 500; // longer text is a whole section of the page, not a title
const VOID_TAGS = new Set(["area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"]);
const HEADINGS = new Set(["h1", "h2", "h3", "h4", "h5", "h6"]);
const INLINE_TAGS = new Set(["span", "b", "strong", "i", "em", "sup", "font", "u"]);
const MENU_NAME = py(
  String.raw`(?:^|[\s_-])(?:nav|navbar|navigation|menu|submenu|footer|breadcrumbs?|modal)(?:$|[\s_-])`,
  "i",
);

export interface Notice {
  external_id: string;
  title: string;
  url: string;
  last_date: string | null; // 'YYYY-MM-DD' when the page shows it, '' when the page is unclear about it
}

let nodeCount = 0;

class Node {
  readonly id = ++nodeCount; // Python's id(row)
  children: (string | Node)[] = []; // text pieces and nodes, in page order
  texts: Partial<Record<"true" | "false", string>> = {}; // answers of text(), asked about the same node many times
  constructor(public tag: string, public attrs: Record<string, string>, public parent: Node | null) {}
}

/** Turns HTML into a simple tree, so we can look at the text AROUND a link (Python: _TreeBuilder). */
class TreeBuilder {
  // A new <li> ends the previous <li> when the page forgot to, and so on: tag -> (tags it ends, where to stop looking)
  static ENDS: Record<string, [Set<string>, Set<string>]> = {
    li: [new Set(["li"]), new Set(["ul", "ol"])],
    tr: [new Set(["tr"]), new Set(["table"])],
    td: [new Set(["td", "th"]), new Set(["tr", "table"])],
    th: [new Set(["td", "th"]), new Set(["tr", "table"])],
    a: [new Set(["a"]), new Set(["td", "li", "div"])],
  };
  root = new Node("root", {}, null);
  here = this.root;
  links: Node[] = [];
  private hidden = 0; // inside <script> or <style>

  starttag(tag: string, attrs: [string, string | null][]) {
    if (tag === "script" || tag === "style") {
      this.hidden += 1;
      return;
    }
    const rule = TreeBuilder.ENDS[tag];
    if (rule) {
      const [ends, stop] = rule;
      let node: Node = this.here;
      while (node !== this.root && !stop.has(node.tag)) {
        if (ends.has(node.tag)) {
          this.here = node.parent!;
          break;
        }
        node = node.parent!;
      }
    }
    const map: Record<string, string> = {};
    for (const [name, value] of attrs) map[name] = value || ""; // a repeated attribute: the last one wins
    const node = new Node(tag, map, this.here);
    this.here.children.push(node);
    if (tag === "a") this.links.push(node);
    if (!VOID_TAGS.has(tag)) this.here = node;
  }

  startendtag(tag: string, attrs: [string, string | null][]) {
    if (tag !== "script" && tag !== "style") this.starttag(tag, attrs); // <script/> must not hide the rest
  }

  endtag(tag: string) {
    if (tag === "script" || tag === "style") {
      this.hidden = Math.max(0, this.hidden - 1);
      return;
    }
    let node = this.here;
    while (node !== this.root && node.tag !== tag) node = node.parent!;
    if (node !== this.root) this.here = node.parent!;
  }

  data(text: string) {
    if (!this.hidden) this.here.children.push(text);
  }
}

function read(html: string): TreeBuilder {
  const builder = new TreeBuilder();
  new HtmlParser(builder).feed(pyHead(html, MAX_PAGE_LETTERS));
  return builder;
}

function isDocumentLink(node: Node): boolean {
  const href = pyStrip(node.attrs["href"] ?? "").toLowerCase();
  return node.tag === "a" && !!href && !href.startsWith("#") && !href.startsWith("javascript:");
}

/** All the text inside a node. skipLinks leaves out the text of links that lead somewhere. */
function text(node: Node, skipLinks = false): string {
  const key = skipLinks ? "true" : "false";
  const known = node.texts[key];
  if (known !== undefined) return known;
  const pieces: string[] = [];
  const todo: (string | Node)[] = [node];
  while (todo.length > 0) { // a loop, not recursion: some pages are nested thousands of levels deep
    const item = todo.pop()!;
    if (typeof item === "string") pieces.push(item);
    else if (!(skipLinks && isDocumentLink(item))) {
      for (let i = item.children.length - 1; i >= 0; i--) todo.push(item.children[i]);
      if (!INLINE_TAGS.has(item.tag)) pieces.push(" ");
    }
  }
  const result = squeeze(pieces.join(""));
  node.texts[key] = result;
  return result;
}

function squeeze(value: string): string {
  return pySplit(value.replace(INVISIBLE, "")).join(" ");
}

function cleanTitle(value: string): string {
  let title = squeeze(value.replace(FILE_NOTE, " "));
  title = title.replace(TITLE_END, "");
  title = title.replace(LANGUAGE_END, ""); // 'ITI Fitter-English'
  title = pyStrip(title, " -–|:*•/,");
  return !pyLonger(title, MAX_TITLE) ? title : pyRstrip(pyHead(title, MAX_TITLE - 3)) + "...";
}

const descriptive = new Map<string, boolean>();

/** False for text like 'Click here', 'Advertisement (2 MB)' or '12/2026' that does not name the job. */
function isDescriptive(value: string): boolean {
  const known = descriptive.get(value);
  if (known !== undefined) return known;
  let answer: boolean;
  if (pyLonger(value, MAX_TEXT_AROUND * 3) ||
    value.endsWith("\u2026") || value.endsWith("...")) {
    answer = false; // a whole section, or a title cut short
  } else {
    answer = pyLen(value.replace(FILE_NOTE, " ").replace(EMPTY_WORDS, "")) >= 5;
  }
  if (descriptive.size > 10_000) descriptive.clear();
  descriptive.set(value, answer);
  return answer;
}

function inMenu(start: Node): boolean {
  let node: Node | null = start;
  while (node !== null) {
    if (node.tag === "nav" || node.tag === "footer") return true;
    if (node.tag === "ul" || node.tag === "li" || node.tag === "div") {
      if (MENU_NAME.test(node.attrs["class"] ?? "") || MENU_NAME.test(node.attrs["id"] ?? "")) return true;
    }
    node = node.parent;
  }
  return false;
}

function cells(row: Node): Node[] {
  return row.children.filter((c): c is Node => typeof c !== "string" && (c.tag === "td" || c.tag === "th"));
}

/** A table row as 'Column name: value' text, so 'Last Date' in the table's first row explains the date below it. */
function rowText(row: Node): string {
  let table = row.parent;
  while (table !== null && table.tag !== "table") table = table.parent;
  let names: string[] = [];
  if (table !== null) {
    const todo: Node[] = [table];
    while (todo.length > 0) {
      const node = todo.shift()!;
      if (node.tag === "tr") {
        names = cells(node).map((cell) => text(cell));
        break;
      }
      for (const child of node.children) if (typeof child !== "string") todo.push(child);
    }
  }
  const rowCells = cells(row);
  if (names.length !== rowCells.length || names.length === 0 || names.some((name) => pyLonger(name, 60))) {
    names = rowCells.map(() => "");
  }
  return rowCells.map((cell, i) => (names[i] ? `${names[i]}: ${text(cell)}` : text(cell))).join(" | ");
}

/** The title of a link that only says 'Advertisement': from its table row, or the nearest text above it. */
function titleAround(link: Node): [string, Node | null] {
  let node = link;
  for (let climb = 0; climb < MAX_CLIMB; climb++) {
    const parent = node.parent;
    if (parent === null || parent.tag === "root" || parent.tag === "html" || parent.tag === "body") return ["", null];
    if (parent.tag === "tr") {
      const found = cells(parent).map((cell) => text(cell, true)).filter((t) => isDescriptive(t));
      if (found.length > 0) return [found[0], parent];
    } else {
      const position = parent.children.indexOf(node);
      const before = parent.children.slice(Math.max(0, position - MAX_SIBLINGS), position).reverse();
      for (const item of before) {
        const heading = typeof item !== "string" && HEADINGS.has(item.tag);
        const value = typeof item === "string" ? squeeze(item) : text(item, !heading);
        if (!heading && WHOLE_CARD.test(value)) continue;
        if (!pyLonger(value, MAX_TEXT_AROUND) && isDescriptive(value)) return [value, null];
      }
    }
    node = parent;
  }
  return ["", null];
}

/** True when a box has two headings of the same size, or two links with the same text ('View More'). */
function holdsOtherNotices(box: Node, linkText: string): boolean {
  const seen = new Set<string>();
  const todo: (string | Node)[] = [box];
  while (todo.length > 0) {
    const node = todo.pop()!;
    if (typeof node === "string") continue;
    if (HEADINGS.has(node.tag) || (isDocumentLink(node) && text(node) === linkText)) {
      if (seen.has(node.tag)) return true;
      seen.add(node.tag);
    }
    for (const child of node.children) todo.push(child);
  }
  return false;
}

/** The text of the biggest box (table row, list item, card) around the link that is about this notice only. */
function surroundings(link: Node): string {
  const linkText = text(link);
  let node: Node | null = link;
  let best = linkText;
  for (let climb = 0; climb < MAX_CLIMB; climb++) {
    node = node!.parent;
    if (node === null || ["root", "html", "body", "table", "tbody"].includes(node.tag)) break;
    if (node.tag === "tr") return rowText(node);
    const value = text(node);
    if (pyLonger(value, 1500) || holdsOtherNotices(node, linkText)) break;
    best = value;
  }
  return best;
}

/** Higher = more likely the full notice in English. Used when one opening has several documents. */
function documentScore(ownText: string, aboutLink: string, isPdf: boolean): number {
  let score = 0;
  if (HINDI.test(aboutLink) || DEVANAGARI.test(ownText)) score -= 4;
  if (APPLY_LINK.test(ownText)) score -= 2;
  if (ADVERT_LINK.test(aboutLink)) score += 2;
  if (SHORT_ADVERT.test(aboutLink)) score -= 1;
  return score + (isPdf ? 1 : 0);
}

/** [full address, its parts, text of the link + file name] or null when it is not a normal web link. */
function linkParts(link: Node, pageUrl: string): [string, SplitResult, string] | null {
  let url: string;
  let parts: SplitResult;
  try {
    url = urljoin(pageUrl, pyStrip(link.attrs["href"])).split("#")[0];
    url = url.replaceAll(" ", "%20"); // BHEL file names contain spaces
    parts = urlsplit(url);
    const page = urlsplit(pageUrl);
    if (parts.scheme === "http" && page.scheme === "https" && parts.netloc === page.netloc) {
      url = "https" + url.slice(4); // DRDO writes http links that no longer open
      parts = urlsplit(url);
    }
    if ((parts.scheme !== "http" && parts.scheme !== "https") || !hostname(parts)) return null;
  } catch (error) {
    if (error instanceof Error && error.name === "ValueError") return null; // a broken address such as 'http://[abc'
    throw error;
  }
  const fileName = unquote(`${parts.path.split("/").pop()} ${parts.query}`).replaceAll("_", " ");
  return [url, parts, `${text(link) || squeeze(link.attrs["title"] ?? "")} ${fileName}`];
}

/** The readable text of a page. */
export function pageText(html: string): string {
  return text(read(html).root);
}

/** On the page of ONE notice, the link of its advertisement PDF, or null. */
export function findAdvertPdf(html: string, pageUrl: string): string | null {
  let best: [number, string] | null = null;
  for (const link of read(html).links.slice(0, MAX_LINKS)) {
    const found = isDocumentLink(link) ? linkParts(link, pageUrl) : null;
    if (!found) continue;
    const [url, parts, aboutLink] = found;
    if (!parts.path.toLowerCase().endsWith(".pdf")) continue;
    if (NOT_AN_OPENING.test(aboutLink) || EXTRA_DOCUMENT.test(aboutLink)) continue;
    if (!(ADVERT_LINK.test(aboutLink) || NOTICE_WORDS.test(aboutLink))) continue;
    const score = documentScore(text(link), aboutLink, true);
    if (best === null || score > best[0]) best = [score, url];
  }
  return best ? best[1] : null;
}

function years(value: string): number[] {
  return [
    ...findAll(YEAR, value).map((m) => pyInt(m[1])),
    ...findAll(SHORT_YEAR, value).map((m) => 2000 + pyInt(m[1])),
  ];
}

/** The link is the id, except when the site makes a new link on every visit (NTPC): then the advert number. */
function noticeId(url: string, title: string, pageUrl: string): string {
  if (!SESSION_LINK.test(url)) return url;
  const number = ADVT_NUMBER.exec(title);
  const name = number ? number[1] : title;
  return `${pageUrl}#${pyHead(pyStrip(name.toLowerCase().replace(ID_UNSAFE, "-"), "-"), 150)}`;
}

/** India's current year (Python: datetime.now(INDIA_TIME).year). */
function indiaYear(now: Date): number {
  return new Date(now.getTime() + INDIA_OFFSET_MS).getUTCFullYear();
}

/**
 * The recruitment notices on a page, one per opening, in page order.
 * year: the current year (Python: the year of `now` when the tests give one, else India's year).
 */
export function findNotices(html: string, pageUrl: string, fetchFilter: string | null = null, year?: number): Notice[] {
  const thisYear = year ?? indiaYear(new Date());
  const wanted = fetchFilter ? py(fetchFilter, "i") : null;
  const pageKey = pageUrl.split("#")[0].replace(/\/+$/, "");
  const pagePath = urlsplit(pageUrl).path;
  const best = new Map<string, [number, Notice]>(); // several documents can belong to one opening

  for (const link of read(html).links.slice(0, MAX_LINKS)) {
    if (!isDocumentLink(link)) continue;
    const found = linkParts(link, pageUrl);
    if (!found) continue;
    const [url, parts, aboutLink] = found;
    if (url.replace(/\/+$/, "") === pageKey) continue;
    if (PAGE_BUTTON.test(parts.query) && parts.path === pagePath) continue; // 'next page' and 'sort by' buttons
    if (parts.query.includes("destination=") || parts.path.startsWith("/hi/")) continue; // colour buttons, Hindi site

    const ownText = text(link) || squeeze(link.attrs["title"] ?? "");
    const isPdf = parts.path.toLowerCase().endsWith(".pdf");
    const isNamed = isDescriptive(ownText);
    if (NOT_AN_OPENING.test(aboutLink) || EXTRA_DOCUMENT.test(aboutLink) || OLD_FOLDER.test(parts.path)) continue;
    if (inMenu(link) && !(isNamed && HAS_YEAR.test(ownText))) continue; // menus hold mostly site links; a notice there names its year
    const [around, row] = isNamed ? ["", null] : titleAround(link);
    const title = cleanTitle(isNamed ? ownText : around);
    if (!title || NOT_AN_OPENING.test(title) || SECTION_NAME.test(title)) continue;
    if (!NOTICE_WORDS.test(`${title} ${isNamed || isPdf ? aboutLink : ownText}`)) continue;
    if (wanted && !wanted.test(title)) continue;
    const nearby = surroundings(link);
    let foundYears = years(title);
    if (foundYears.length === 0) foundYears = years(`${aboutLink} ${nearby}`);
    if (foundYears.length > 0 && Math.max(...foundYears) < thisYear - 1) continue;

    const score = documentScore(ownText, aboutLink, isPdf);
    const notice: Notice = { external_id: noticeId(url, title, pageUrl), title, url, last_date: readLastDate(nearby) };
    // Two table rows with the same words are two notices (BARC); elsewhere the same title is the same notice.
    const key = `${title.toLowerCase().replace(NOT_WORD_RUN, "")}\u0000${row !== null ? row.id : ""}`;
    const known = best.get(key);
    if (!known || score > known[0]) best.set(key, [score, notice]);
  }

  const notices = new Map<string, Notice>();
  for (const [, candidate] of best.values()) {
    let notice = candidate;
    // ISRO lists one notice several times ('Inviting applications...', 'Extension of time...'): keep one,
    // with the latest date.
    const same = notices.get(notice.external_id);
    if (same) {
      const days = [same.last_date, notice.last_date].filter((d): d is string => d !== null);
      const keep = UPDATE.test(same.title) && !UPDATE.test(notice.title) ? notice : same;
      const lastDate = days.includes("") ? "" : days.length > 0 ? days.reduce((a, b) => (b > a ? b : a)) : null;
      notice = { ...keep, last_date: lastDate };
    }
    notices.set(notice.external_id, notice);
  }
  const all = [...notices.values()];
  const english = all.filter((n) => !DEVANAGARI.test(n.title));
  return english.length > 0 ? english : all; // Hindi titles only when the page has no English ones
}

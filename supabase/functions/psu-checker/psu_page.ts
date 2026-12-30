// Port of code/watcher/psu_page.py: finds recruitment notices on a government company (PSU) notice page.
// Input: the page's HTML. Output: Notice objects (id, title, link, last date if the page shows one).
// Every rule, limit and quirk is the Python one, so both readers give each notice the same id and title.
import { HtmlParser } from "./html_parser.ts";
import { DATE, indiaToday, parseDate, readLastDate } from "./psu_rules.ts";
import { findAll, py, pyHead, pyInt, pyLen, pyLonger, pyRstrip, pySource, pySplit, pyStrip } from "./pyre.ts";
import { hostname, type SplitResult, unquote, urljoin, urlsplit } from "./urls.ts";

// Words that make a link or its heading a recruitment notice (the last line is the same words in Hindi).
export const NOTICE_WORDS = py(
  String.raw`recruit|\badv[te]|advertisement|vacanc|engag(?:ement|e\b)|apprentic|trainee|walk[-\s]*in|notification|` +
    String.raw`\bposts?\b|application.{0,40}\binvit|invit.{0,40}\bapplication|apply for|fellowship|\bJRF\b|\bintern(?:ship)?s?\b|` +
    String.raw`भर्ती|विज्ञापन|प्रशिक्षु|नियुक्ति`,
  "i",
);
// Notices that are about something other than a new opening.
export const NOT_AN_OPENING = py(
  String.raw`\bresults?\b(?![\s-]*oriented)|admit\s*cards?|hall\s*ticket|call\s*letter|answer\s*keys?|response\s*sheet|` +
    String.raw`objection|score\s*card|short\s*-?\s*list|selection\s*(?:panel|list)|select(?:ed)?[-\s]*list|selected\s*candidate|` +
    String.raw`list\s+of\s+(?:\w+\s+){0,4}candidates|` +
    String.raw`candidates?\s+(?:\w+\s+)?(?:selected|recommended)|waiting\s*list|wait\s*-?list|merit\s*list|recommendations?\s+for|` +
    String.raw`cut[-\s]*off|\bmarks\b|corrigend|corringend|addend|postpone|cancel|withdrawn|` +
    String.raw`(?:interview|test|exam\w*|cbt|tentative|verification)[s)]?\s+(?:revised\s+)?schedule|` +
    String.raw`schedules?\s+(?:of|for)\b|will\s+be\s+conducted|` +
    String.raw`(?:is|are|been)\s+scheduled|\bschedules?\s*$|` +
    String.raw`date\s+of\s+conduct|successfully\s+conducted|document\s+verification|information\s+handout|exam\s+date|` +
    String.raw`\btenders?\b|\bRFP\b|\bbids?\b|quotation|expression\s+of\s+interest|empanel|\bretired\b(?!\W+(?:\w+\W+){0,4}?also\b)|superannuated|` +
    String.raw`recruitment\s+rules|selection\s+methodology|exam(?:ination)?\s+pattern|syllabus|counselling|allocation\s+of|` +
    String.raw`unscrupulous|fraud|fake|caution|\bRTI\b|conduct\s+of|notice\s+regarding(?!\s+(?:the\s+)?(?:(?:recruitment|engagement)\s+of|filling|walk)\b)|\bsearch\s+committee|` +
    // 'Engagement of Advisor' is for retired officers, unless the same notice also wants other people
    String.raw`engag\w*\s+(?:of\s+)?(?:[\w().-]+\s+){0,7}?advis[eo]rs?\b(?!.*(?:young\s+prof|engineer|trainee|associate))|` +
    String.raw`-\s*interview\s+(?:\([^)]*\)\s*)?for\s+selection|^interview\s+for|interview\s+list|written\s+test\s+(?:for|against)|` +
    String.raw`re-?\s*schedul|\blink\s+for(?!\s+(?:\w+\s+){0,2}appl\w+\b.*\b(?:recruitment|engagement)\s+of\b)|about\s*recruit|archiv|closure(?!\s+date)|` +
    String.raw`\bstatus\b(?!\W{1,3}open\b)|^\W*notice[-_\s]*(?:no\W*)?\d(?!.*\b(?:recruitment|engagement|filling\s+up)\b)|\">|` +
    String.raw`noti\w+\s+regarding\s+(?:adv|assess|exam|unfilled)|^online\s+interviews?\s+for|skip\s+to|career\s+service|` +
    String.raw`portal\s+unavailable|pertaining\s+to(?!\s+(?:the\s+)?(?:(?:recruitment|engagement)\s+of|filling)\b)|jurisdiction|` +
    // exams only for people who already work there, lists of names, exam dates, rules, and other things beside a notice
    String.raw`\b[LG]DCE\b|limited\s+department|departmental\s+exam|final\s+scores?|rank\s*list|provisional\s+(?:\w+\s+)?(?:panel|list)|provisionally|` +
    String.raw`\bamendments?\b|exam\w*\s+date|dates?\s+(?:of|for)\s+(?:\w+\s+){0,4}(?:exam\w*|test|interview)\b|recruitment\s+(?:regulations?|polic)|` +
    String.raw`joining\s+(?:formalit|schedule)|pre-?\s*exam\w*\s+training|roll\s+n(?:o|umber)s?\b|\brefund|reject(?:ed|ion)|` +
    String.raw`sample\s+question|mock\s+test|city\s+intimation|scrib(?:e|al)\b|instagram|shared\s+post|qualified\s+candidate|` +
    String.raw`ineligible|candidates\s+(?:found\s+)?eligible|interview\s+venue|recruitment\s+(?:statistics|calendar)|` +
    String.raw`withdrawal\s+of|withheld|count\s+of\s+applic|reservation\s+register|provisional\s+selection|pre-?\s*recruitment\s+train|` +
    String.raw`online\s+exam\w*\s+notification|agreement\s+for|public\s+comments|^extension\s+letter|selection\s+process\s+scheduled|` +
    String.raw`change\s+(?:of|in)\s+(?:\S+\s+){0,3}cent(?:er|re)|recruitment\s+schemes?$|` +
    String.raw`applications?\b.{0,80}\bare\s+closed|n(?:umber|os?\.?)\s+of\s+applications|details\s+of\s+(?:online\s+)?applications|lapse\s+of|` +
    String.raw`on\s+hold|(?:correction|modification)\s+window|steps\s+to\s+apply|\bbrochure\b(?!.*\b(?:recruitment|engagement)\s+of\b)|admission\s+notif|summer\s+school|` +
    String.raw`\bph\.?\s?d\.?\s+(?:program|admission)|print\s+application|general\s+conditions|eligibility\s+criteria|` +
    String.raw`notice\s+for\s+(?:cbt|written|interview)|social\s+media|interview\s+circular|skill\s+test\s+for\s+the\s+post|` +
    String.raw`सूची|अनंतिम|रद्द|` +
    String.raw`नकली|अधिक\s+देखें|` +
    String.raw`कट\s*ऑफ|साक्षात्कार|परिणाम|प्रवेश\s*पत्र|शुद्धिपत्र`,
  "i",
);
// Openings only for people who already serve the government (deputation, absorption) ...
const SERVING_ONLY = py(
  String.raw`\bdeputation|\bforeign\s+service|composite\s+metho|\b(?:by|on|through|immediate)\s+(?:immediate\s+)?absorption|` +
    String.raw`absorption\s+(?:basis|method)|absorption\s*/|/\s*absorption|प्रतिनियुक्ति`,
  "i",
);
// ... unless the same notice also takes others ('Regular, Contractual & on Deputation')
const ALSO_OPEN = py(
  String.raw`direct\s+recruit|(?<!short[\s-]term[\s-])contract|\bregular\b(?!\s+(?:employee|officer|basis\s+from))`,
  "i",
);
// The board of a company: chosen by the government (PESB), after decades of work.
const BOARD_POST = py(
  String.raw`\bPESB\b|\bschedule\w*\W{0,4}[A-D]\W{0,3}\s*CPSE|` +
    String.raw`\b(?:posts?\s+(?:of|for)|selection\s+(?:of|for|to)|recruitment\s+of|appointment\s+of|advertis\w*\s+for)\s+(?:the\s+)?` +
    String.raw`(?:post\s+of\s+)?(?:chair(?:man|person)|managing\s+director|CMD\b|MD\s*[,&])|` +
    String.raw`(?:^|[-–:|]|\b(?:of|for))\s*(?:the\s+)?director\s*\((?:[^)]*\W)?(?:financ|human|HR\b|personnel|technical|operation|project|` +
    String.raw`market|commercial|production|infrastructure|maintenance|mining|planning|business|corporate|power|technology|engineering|` +
    String.raw`refiner|exploration|onshore|offshore|field|distribution|rolling|systems)`,
  "i",
);
// 'Director (Finance), Manager (HR) and Assistant Officers' has something for others too
const BOARD_AND_MORE = py(
  String.raw`(?:,|/|&|\band\b)\s*(?:\w+\s+){0,3}(?:managers?|officers?|trainees?|assistants?|apprentices?|executives?|` +
    String.raw`engineers?(?!\s*(?:limited|ltd|\(?india)))\b`,
  "i",
);
const UPDATE = py(String.raw`exten(?:sion|ded)|revised`, "i");
// Documents that sit beside a notice but are not the notice itself.
export const EXTRA_DOCUMENT = py(
  String.raw`annex|certificate|format(?!ion)|(?<![a-z])forms?(?![a-z])|vacancyform|proforma|\bfaqs?\b|frequently\s+asked|instruction|` +
    String.raw`user\s*manual|how\s+to\s+apply|challan|list\s+of\s+documents|break[-\s]*up|equivalence|press[-\s]*note|` +
    String.raw`compassionate|pre-?\s*registration|pay\s*scale|questionnaire|undertaking|check\s*list`,
  "i",
);
const APPLY_LINK = py(String.raw`apply|log\s*in|register|registration`, "i");
const ADVERT_LINK = py(String.raw`adv[te]|advertisement|notification|notice|detail`, "i");
const SHORT_ADVERT = py(String.raw`short|brief|employment\s*news|newspaper`, "i");
const HINDI = py(String.raw`hindi|हिंदी|हिन्दी|[-_]hin?(?=[-_.\d]|$)`, "i");
export const DEVANAGARI = py(String.raw`[ऀ-ॿ]`);
const INVISIBLE = py(String.raw`[\0\u200b\u2060\ufeff]`, "g");

// Text that says nothing about the job: file sizes, reference numbers, 'click here', 'English', dates, ...
const FILE_NOTE = py(
  String.raw`[\[(][^\[\]()]*\b(?:[kmg]i?b|pdf|docx?|bytes|content is in hindi|content in hindi)\b[^\[\]()]*[\])]` +
    String.raw`|\bpdf\s*-\s*[\d.]+\s*[km]b`,
  "ig",
);
// What pages say about the link itself: '(opens in a new tab)', names of icons.
const PAGE_NOTE = py(
  String.raw`\(?\b(?:(?:pdf\s+)?file\s+that\s+)?opens?\s+in\s+(?:a\s+)?new\s+(?:tab|window)\)?|\bopen_in_new\b|\bvisibility\s+view\s*:?|-?\s*\bpdf\s+size\W*$`,
  "ig",
);
// '=> ', arrows, pictures, a label or the first line of a table of dates
const LEADING_MARK = py(
  String.raw`^(?:(?:[=>\s]|[\u2190-\u2bff]|[\u{1f000}-\u{1faff}])+|recruitment\s+of\s*:\s*|` +
    String.raw`commencement\s+of\s+on-?line\s+registration\s+(?:of\s+applications?\s+)?(?:by\s+candidates\s+)?for\s+(?:the\s+post\s+of\s+)?|` +
    String.raw`notification\s+pdf\s+for\s+)+|\s*(?:\.pdf|(?<!\d)[\d.]+\s?[km]b)$`,
  "ig",
);
const FILE_NAME = py(String.raw`^\S+\.(?:pdf|docx?)\Z`, "i");
const TABLE_HEAD = py(
  String.raw`^(?:s(?:r|l|erial)?\W*no|notice\s+no)\b(?=.*\b(?:date|name|download|post|title)\b)`,
  "i",
);
const HINDI_HALF = py(
  String.raw`^.*[\u0900-\u097f][^A-Za-z\u0900-\u097f]*(?=[A-Za-z][^\u0900-\u097f]{19,}$)`,
  "",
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
const EMPTY_WORDS = new RegExp(pySource(EMPTY_WORDS_PY) + String.raw`[^\p{L}\p{Nl}\p{No}]+`, "giu");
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
  String.raw`^(?:internships?|recruitment\s+details?|documents?|advertisements?\W+circulars?|short\s+description|sub\s+title|alerts?)$|` +
    String.raw`^(?:(?!\b(?:of|for)\b)\D)*\b(?:recruitments?|vacanc(?:y|ies)|opportunities|training)$`,
  "i",
);
const FINANCIAL_YEAR = py(String.raw`(?<!\d)(20[0-4]\d)\s?[-–/]\s?(?:20)?(\d\d)(?!\d)`, "g"); // 2026-27
// a last date further ahead is probably read wrongly, so it does not prove that a notice is open
export const OPEN_DAYS_AHEAD = 120;
export const FULL_DATE = py(DATE, "ig");
// /2025-11/ or /2025/11/: when the file was put there
const UPLOAD_FOLDER = py(String.raw`/20[0-4]\d[-/](?:0?[1-9]|1[0-2])/`);
const UPLOAD_FOLDERS = py(String.raw`/20[0-4]\d[-/](?:0?[1-9]|1[0-2])/`, "g");
// NTPC's second list of the same adverts: 'Advt No. 20/26 - Open ... Advertisement text: Assistant Officer'
const PANEL_LABEL = py(String.raw`^.*?\badvertisement\s+text\s*:\s*(?=\S)`, "i");
export const OLD_AFTER_DAYS = 240;
const PAGE_BUTTON = py(String.raw`(?:^|&)(?:page|order|sort|lang)=`, "i");
const WHOLE_CARD = py(String.raw`closing date|last updated`, "i"); // text of a complete notice, not a title
const OLD_FOLDER = py(String.raw`/[^/]*(?:archive|-old)[^/]*/`, "i");
// changes, the document does not
const VERSION_PART = py(String.raw`(?<=\.pdf)\?v=[\d.]+$|[?&]t=\d{12,14}(?=&|$)`, "ig");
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
  has_document: boolean; // false: the page has no link for this notice, so there is nothing to open
  dated: string | null; // the newest date (not in the future) the list shows for it, 'YYYY-MM-DD'
}

let nodeCount = 0;

export class Node {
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

export function read(html: string): TreeBuilder {
  const builder = new TreeBuilder();
  new HtmlParser(builder).feed(pyHead(html, MAX_PAGE_LETTERS));
  repairLinks(builder.links);
  return builder;
}

const REAL_ENDINGS = ["pdf", "PDF", "docx", "doc"]; // what a link that stops at the dot ('Advt 02.') may have lost

/** POWERGRID links each file twice, first as 'Advt 02.' (opens nothing), then as 'Advt 02.pdf': use the real one. */
function repairLinks(links: Node[]): void {
  const known = new Set(links.map((link) => pyStrip(link.attrs["href"] ?? "")));
  for (const link of links) {
    const href = pyStrip(link.attrs["href"] ?? "");
    if (!href.endsWith(".")) continue;
    const end = REAL_ENDINGS.find((ending) => known.has(href + ending));
    link.attrs["href"] = href + (end ?? "");
  }
}

export function isDocumentLink(node: Node): boolean {
  const href = pyStrip(node.attrs["href"] ?? "").toLowerCase();
  return node.tag === "a" && !!href && !href.startsWith("#") && !href.startsWith("javascript:");
}

/** All the text inside a node. skipLinks leaves out the text of links that lead somewhere. */
export function text(node: Node, skipLinks = false): string {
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

export function squeeze(value: string): string {
  return pySplit(value.replace(INVISIBLE, "")).join(" ");
}

export function cleanTitle(value: string): string {
  let title = squeeze(value.replace(FILE_NOTE, " ").replace(PAGE_NOTE, " "));
  title = title.replace(TITLE_END, "");
  title = title.replace(LANGUAGE_END, ""); // 'ITI Fitter-English'
  // 'रिक्ति ... / Vacancy for the post of ...': the English half is enough
  if (DEVANAGARI.test(title)) title = title.replace(HINDI_HALF, "");
  title = pyStrip(pyStrip(title, " -–—|:*•/,").replace(LEADING_MARK, ""), " -–—|:*•/,");
  return !pyLonger(title, MAX_TITLE) ? title : pyRstrip(pyHead(title, MAX_TITLE - 3)) + "...";
}

const descriptive = new Map<string, boolean>();

/** False for text like 'Click here', 'Advertisement (2 MB)' or '12/2026' that does not name the job. */
function isDescriptive(value: string): boolean {
  const known = descriptive.get(value);
  if (known !== undefined) return known;
  let answer: boolean;
  if (pyLonger(value, MAX_TEXT_AROUND * 3) ||
    value.endsWith("\u2026") || value.endsWith("...") || FILE_NAME.test(value)) {
    answer = false; // a whole section, a title cut short, or only a file name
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

export function cells(row: Node): Node[] {
  return row.children.filter((c): c is Node => typeof c !== "string" && (c.tag === "td" || c.tag === "th"));
}

/** A table row as 'Column name: value' text, so 'Last Date' in the table's first row explains the date below it. */
export function rowText(row: Node): string {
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
export function documentScore(ownText: string, aboutLink: string, isPdf: boolean): number {
  let score = 0;
  if (HINDI.test(aboutLink) || DEVANAGARI.test(ownText)) score -= 4;
  if (APPLY_LINK.test(ownText)) score -= 2;
  if (ADVERT_LINK.test(aboutLink)) score += 2;
  if (SHORT_ADVERT.test(aboutLink)) score -= 1;
  return score + (isPdf ? 1 : 0);
}

/** [full address, its parts, text of the link + file name] or null when it is not a normal web link. */
export function linkParts(link: Node, pageUrl: string): [string, SplitResult, string] | null {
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

/** 'YYYY-MM-DD' so many days earlier. */
export function daysBefore(day: string, days: number): string {
  return new Date(Date.parse(day) - days * 86_400_000).toISOString().slice(0, 10);
}

/** True for a notice only for serving government staff, or for a seat on a company's board. */
export function notForUs(title: string): boolean {
  return (SERVING_ONLY.test(title) && !ALSO_OPEN.test(title)) || (BOARD_POST.test(title) && !BOARD_AND_MORE.test(title));
}

/** [the second years of '2026-27', '2026-2027', ..., the text without them] */
function financialYears(value: string): [number[], string] {
  const ends: number[] = [];
  let rest = "";
  let from = 0;
  for (const m of findAll(FINANCIAL_YEAR, value)) {
    const end = pyInt(m[1]) + 1;
    if (end % 100 !== pyInt(m[2])) continue; // '2025-11' is a month
    ends.push(end);
    rest += value.slice(from, m.index) + " ";
    from = m.index + m[0].length;
  }
  return [ends, rest + value.slice(from)];
}

function namesAYear(value: string): boolean {
  const [ends, rest] = financialYears(value);
  return ends.length > 0 || years(rest).length > 0;
}

/**
 * True when a notice clearly shows an old year or date and nothing newer (Python: is_old, with the rules explained).
 * around = the text and address near it. A last date that has not passed wins, unless it is too far ahead to be true.
 */
export function isOld(title: string, around: string, now: Date, lastDate: string | null = null, days = OLD_AFTER_DAYS): boolean {
  const today = indiaToday(now);
  if (lastDate && today <= lastDate && lastDate <= daysBefore(today, -OPEN_DAYS_AHEAD)) return false;
  const thisYear = Number(today.slice(0, 4));
  const all = `${title} ${around}`;
  const [ends, rest] = financialYears(all);
  const plain = years(rest);
  const [titleEnds, titleRest] = financialYears(title);
  let named = [...titleEnds, ...years(titleRest)];
  if (named.length === 0) named = [...ends, ...plain];
  if (named.length === 0) return false;
  if (Math.max(...named) < thisYear - 1) return true;
  if (lastDate) return false;
  const newest = Math.max(...ends, ...plain);
  if (newest < thisYear && Number(today.slice(5, 7)) > 3) return true;
  if (Math.max(0, ...ends) === newest && Math.max(0, ...plain) < newest && today > `${newest}-09-30`) return true;
  const dates = findAll(FULL_DATE, all).map((m) => parseDate(m[0])).filter((d): d is string => d !== null);
  if (dates.length === 0) return false;
  const latest = dates.reduce((a, b) => (b > a ? b : a));
  return newest <= Number(latest.slice(0, 4)) && latest < daysBefore(today, days);
}

/** The newest full date (or month of an upload folder, as its 28th) in a text that is not in the future, or null. */
export function newestDate(value: string, now: Date): string | null {
  const today = indiaToday(now);
  const folders = findAll(UPLOAD_FOLDERS, value).map((m) => `${m[0].slice(1, -1).replaceAll("/", "-")}-28`);
  const days = [...findAll(FULL_DATE, value).map((m) => m[0]), ...folders].map(parseDate).filter((d): d is string => d !== null)
    .map((d) => d.endsWith("-28") && d.slice(0, 7) === today.slice(0, 7) && d > today ? today : d)
    .filter((d) => d <= today);
  return days.length === 0 ? null : days.reduce((a, b) => (b > a ? b : a));
}

/** The address without the part that only says when the file was put there ('?t=1797933817281', 'x.pdf?v=1.4'). */
export function documentId(url: string): string {
  const short = url.replace(VERSION_PART, "");
  return short === url || short.includes("?") ? short : short.replace("&", "?");
}

/** The link is the id, except when the site makes a new link on every visit (NTPC): then the advert number. */
function noticeId(url: string, title: string, pageUrl: string): string {
  return SESSION_LINK.test(url) ? titleId(title, pageUrl) : documentId(url);
}

export function titleId(title: string, pageUrl: string): string {
  const number = ADVT_NUMBER.exec(title);
  const name = number ? number[1] : title;
  return `${pageUrl}#${pyHead(pyStrip(name.toLowerCase().replace(ID_UNSAFE, "-"), "-"), 150)}`;
}

/** The biggest box around a link of a second list that is about one advert only. */
function panelCard(link: Node): Node {
  let best = link;
  let node = link.parent;
  for (let i = 0; i < MAX_CLIMB && node !== null; i++, node = node.parent) {
    if (text(node).toLowerCase().split("advertisement text").length > 2) break;
    best = node;
  }
  return best;
}

/** The id of a notice of a second list: of the notice of the first list with its advert number or that it names in
 * full, else its advert number. */
function panelId(nearby: string, notice: Notice, others: Notice[], pageUrl: string): string {
  const number = ADVT_NUMBER.test(nearby) ? titleId(nearby, pageUrl) : "";
  const same = others.find((other) => number && ADVT_NUMBER.test(other.title) && titleId(other.title, pageUrl) === number) ??
    others.find((other) => pyLen(other.title) > 20 && nearby.includes(pyHead(other.title, 100)));
  return same?.external_id ?? (number || notice.external_id);
}

/** Hindi titles only when the page has no English ones. */
export function keepOneLanguage(notices: Iterable<Notice>): Notice[] {
  const found = [...notices];
  const english = found.filter((n) => !DEVANAGARI.test(n.title));
  return english.length > 0 ? english : found;
}

/**
 * The recruitment notices on a page, one per opening, in page order.
 * titleIds: the site makes new links at every visit, so the title is the id (option id:title in psu_lists.ts).
 * leftOut: a list that gets the titles of old notices, results and other things that are not openings.
 */
export function findNotices(html: string, pageUrl: string, fetchFilter: string | null = null, now: Date = new Date(),
  titleIds = false, leftOut: string[] = []): Notice[] {
  const wanted = fetchFilter ? py(fetchFilter, "i") : null;
  const pageKey = pageUrl.split("#")[0].replace(/\/+$/, "");
  const pagePath = urlsplit(pageUrl).path;
  const copies = new Map<string, [number, boolean, Notice][]>(); // [score, alone, notice]: documents of one opening
  const panel = new Map<string, string>(); // the same key -> text around a notice of a second list (PANEL_LABEL)
  const old = new Map<string, number>(); // best score of its documents that are old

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
    if (!title || SECTION_NAME.test(title) || TABLE_HEAD.test(title)) continue;
    if (NOT_AN_OPENING.test(title) || notForUs(title)) {
      leftOut.push(title);
      continue;
    }
    if (!NOTICE_WORDS.test(`${title} ${isNamed || isPdf ? aboutLink : ownText}`)) continue;
    if (wanted && !wanted.test(title)) {
      leftOut.push(title);
      continue;
    }
    const nearby = surroundings(link);
    const lastDate = readLastDate(nearby);
    const folder = UPLOAD_FOLDER.exec(parts.path);
    const nearLink = `${aboutLink} ${nearby} ${folder ? folder[0] : ""}`;
    const broken = parts.path.endsWith("."); // no real copy on the page: any other document is better
    const score = documentScore(ownText, aboutLink, isPdf) - (broken ? 9 : 0);
    // Two table rows with the same words are two notices (BARC); elsewhere the same title is the same notice.
    // NTPC: every card of its second list is one advert (panel), also when an older one had the same title.
    const label = PANEL_LABEL.exec(title);
    const box = label ? panelCard(link) : row;
    const key = `${title.toLowerCase().replace(NOT_WORD_RUN, "")}\u0000${box !== null ? box.id : ""}`;
    if (isOld(title, nearLink, now, lastDate)) {
      old.set(key, Math.max(score, old.get(key) ?? score));
      leftOut.push(title);
      continue;
    }

    const id = titleIds ? titleId(title, pageUrl) : noticeId(url, title, pageUrl);
    if (label) {
      if (APPLY_LINK.test(ownText) && !SESSION_LINK.test(url)) continue; // the log-in page, the same for every advert
      panel.set(key, text(box!));
    }
    const notice: Notice = {
      external_id: id,
      title: label ? title.slice(label[0].length) : title,
      url,
      last_date: lastDate,
      has_document: true,
      dated: newestDate(`${title} ${nearLink}`, now),
    };
    // On its own: it names the notice itself (NFC uses one title every year) or has a date.
    const alone = !broken && (isNamed || !!lastDate || namesAYear(nearLink.replaceAll(title, " ")));
    const known = copies.get(key);
    if (known) known.push([score, alone, notice]);
    else copies.set(key, [[score, alone, notice]]);
  }

  const notices = new Map<string, Notice>();
  const firstList: Notice[] = [];
  const ordered = [...copies].sort(([a], [b]) => Number(panel.has(a)) - Number(panel.has(b))); // the second list last
  for (const [key, all] of ordered) {
    // The advertisement is old: its Hindi copy or 'Apply online' link without any date is not a new notice.
    const oldScore = old.get(key);
    const found = all.filter(([score, alone]) => alone || oldScore === undefined || score > oldScore);
    if (found.length === 0) continue;
    let notice = found.reduce((a, b) => (b[0] > a[0] ? b : a))[2]; // the first one with the highest score
    const around = panel.get(key);
    if (around !== undefined) notice = { ...notice, external_id: panelId(around, notice, firstList, pageUrl) };
    else firstList.push(notice);
    // ISRO lists one notice several times ('Inviting applications...', 'Extension of time...'): keep one,
    // with the latest date.
    const same = notices.get(notice.external_id);
    if (same) {
      const days = [same.last_date, notice.last_date].filter((d): d is string => d !== null);
      const keep = around === undefined && UPDATE.test(same.title) && !UPDATE.test(notice.title) ? notice : same;
      const lastDate = days.includes("") ? "" : days.length > 0 ? days.reduce((a, b) => (b > a ? b : a)) : null;
      notice = { ...keep, last_date: lastDate };
    }
    notices.set(notice.external_id, notice);
  }
  return keepOneLanguage(notices.values());
}

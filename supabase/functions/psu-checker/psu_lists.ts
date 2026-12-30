// Port of code/watcher/psu_lists.py: notice lists that need a hint (companies.fetch_filter of a government company)
// and public JSON lists. The hint's options (box:, title:, not:, first:, json:, ...) are explained at the top of the
// Python file; both readers must give every notice the same id, title and date.
import { unescape } from "./html_parser.ts";
import {
  cells,
  cleanTitle,
  documentId,
  documentScore,
  EXTRA_DOCUMENT,
  findNotices,
  FULL_DATE,
  isDocumentLink,
  isOld,
  keepOneLanguage,
  linkParts,
  type Node,
  NOT_AN_OPENING,
  notForUs,
  type Notice,
  newestDate,
  NOTICE_WORDS,
  OLD_AFTER_DAYS,
  pageText,
  read,
  rowText,
  squeeze,
  text,
  titleId,
} from "./psu_page.ts";
import { parseDate, readLastDate } from "./psu_rules.ts";
import { findAll, py, pyHead, pyLen, pySplit, pyStrip } from "./pyre.ts";
import { urljoin } from "./urls.ts";

const OPTION = py(String.raw`^(not|box|title|take|say|last|first|days|id|link|json|keep):\s*(.*)\Z`, "s");
const NO_OPENINGS = py(
  String.raw`\bno\s+(?:(?:active|current|new|open|live)\s+)*(?:vacanc|(?:job\s+|recruitment\s+)?openings?\b|` +
    String.raw`jobs?\s+(?:is\s+|are\s+)?(?:available|found|opening))`,
  "i",
);
const COLUMN_NAME = py(
  String.raw`^\W*(?:s(?:r|l|erial)?\W*no|(?:last|closing|opening|start|end|publish\w*|posted)\s*(?:on|date))\W*\Z`,
  "i",
);
const SELECTOR = py(String.raw`^\s*([a-z0-9]*)(?:([.#])([\w-]+))?\s*\Z`);
const COLUMN = py(String.raw`^\d+\Z`);
const NOT_LETTERS = /[^\p{L}\p{Nl}\p{No}]/gu; // Python: [\W\d_]
const LIST_NUMBER = py(String.raw`^\d{1,2}\. (?=\D)`); // '3. Recruitment of Officers'
const MAX_BOXES = 3000;
const MAX_JSON_DEPTH = 8;
const MAX_NEARBY = 3000;

type Hint = Record<string, string | undefined>;
type Matcher = (node: Node) => boolean;

/** 'box:tr ;; title:2 ;; engineer' -> {box: 'tr', title: '2', wanted: 'engineer'} */
export function readHint(fetchFilter: string | null): Hint {
  const hint: Hint = {};
  for (const piece of (fetchFilter ?? "").split(" ;; ")) {
    const part = pyStrip(piece);
    const option = OPTION.exec(part);
    if (option) hint[option[1]] = pyStrip(option[2]);
    else if (part) hint.wanted = part;
  }
  return hint;
}

const daysOf = (hint: Hint) => hint.days === undefined ? OLD_AFTER_DAYS : Number(hint.days);
const patternOf = (value: string | undefined) => value === undefined ? null : py(value, "i");

/**
 * [notices, true when the page could be read although it has none now: it says so, or the list named by the hint is
 * there with only results, old notices and so on]. Any other empty page gives false, so its stored notices are not
 * closed: it may be half loaded, and a link beside the list ('Exam results') proves nothing about the list.
 */
export function readPage(
  content: string,
  pageUrl: string,
  fetchFilter: string | null = null,
  now: Date = new Date(),
): [Notice[], boolean] {
  const leftOut: string[] = [];
  const hint = readHint(fetchFilter);
  let found: Notice[];
  if (hint.json !== undefined) found = jsonNotices(content, pageUrl, hint, now, leftOut);
  else if (hint.box !== undefined) found = boxNotices(content, pageUrl, hint, now, leftOut);
  else found = findNotices(content, pageUrl, hint.wanted ?? null, now, hint.id === "title", leftOut);
  const unwanted = patternOf(hint.not);
  if (unwanted) {
    for (const notice of found) if (unwanted.test(notice.title)) leftOut.push(notice.title);
    found = found.filter((notice) => !unwanted.test(notice.title));
  }
  if (hint.first !== undefined) found = found.slice(0, Number(hint.first));
  if (found.length > 0 || (leftOut.length > 0 && (hint.json ?? hint.box) !== undefined)) return [found, true];
  return [found, hint.json === undefined && NO_OPENINGS.test(pageText(content))];
}

/** 'div.card, tr' -> a function that tells whether a node matches. '#x' = the id starts with x. */
function selector(value: string): Matcher {
  const choices = value.split(",").map((one) => {
    const parts = SELECTOR.exec(one);
    if (!parts) throw new Error(`bad selector in the hint: ${one}`);
    return parts;
  });
  return (node) =>
    choices.some(([, tag, kind, name]) =>
      !(tag && node.tag !== tag) &&
      !(kind === "." && !pySplit(node.attrs["class"] ?? "").includes(name)) &&
      !(kind === "#" && !(node.attrs["id"] ?? "").startsWith(name))
    );
}

/** Every node inside a box (not the box itself) that matches, in page order. */
function inside(box: Node, wanted: Matcher): Node[] {
  const found: Node[] = [];
  const todo: (string | Node)[] = [...box.children].reverse();
  while (todo.length > 0) {
    const node = todo.pop()!;
    if (typeof node === "string") continue;
    if (wanted(node)) found.push(node);
    for (let i = node.children.length - 1; i >= 0; i--) todo.push(node.children[i]);
  }
  return found;
}

/** The text of the column numbers or selectors in where ('2', '.name', '2+3'); '' when one is missing. */
function boxText(box: Node, where: string): string {
  const texts = where.split("+").map((one) => {
    const column = pyStrip(one);
    const found = COLUMN.test(column) ? cells(box)[Number(column) - 1] : inside(box, selector(one))[0];
    return found ? text(found) : "";
  });
  return texts.every(Boolean) ? texts.join(" - ") : "";
}

/** The link around a box (a card that is one big link), or null. */
function outerLink(box: Node): Node | null {
  let node: Node | null = box;
  while (node !== null && !isDocumentLink(node)) node = node.parent;
  return node;
}

/** [address, file name text] of the best document or page of a box, or null: the notice in English first. */
function boxDocument(box: Node, pageUrl: string): [string, string] | null {
  let best: [number, string, string] | null = null;
  const outer = outerLink(box);
  const pageKey = pageUrl.split("#")[0].replace(/\/+$/, "");
  for (const link of [...(outer ? [outer] : []), ...inside(box, isDocumentLink)]) {
    const found = linkParts(link, pageUrl);
    if (!found) continue;
    const [url, parts] = found;
    // the text of a link around the box is the whole card
    const aboutLink = link === outer ? found[2].slice(text(link).length) : found[2];
    if (url.replace(/\/+$/, "") === pageKey) continue;
    if (NOT_AN_OPENING.test(aboutLink) || EXTRA_DOCUMENT.test(aboutLink)) continue;
    const score = documentScore(text(link), aboutLink, parts.path.toLowerCase().endsWith(".pdf"));
    if (best === null || score > best[0]) best = [score, url, `${aboutLink} ${parts.path}`];
  }
  return best && [best[1], best[2]];
}

function boxNotices(html: string, pageUrl: string, hint: Hint, now: Date, leftOut: string[]): Notice[] {
  const wanted = patternOf(hint.wanted);
  const take = patternOf(hint.take);
  const days = daysOf(hint);
  const notices = new Map<string, Notice>();
  for (const box of inside(read(html).root, selector(hint.box!)).slice(0, MAX_BOXES)) {
    let title: string;
    if (take) {
      const found = take.exec(text(box));
      title = found ? cleanTitle((hint.say ?? "{}").replaceAll("{}", () => found[1])) : "";
    } else {
      title = cleanTitle(hint.title === undefined ? text(box) : boxText(box, hint.title));
      title = title.replace(LIST_NUMBER, "");
    }
    if (pyLen(title.replace(NOT_LETTERS, "")) < 3 || isTableHead(box)) continue;
    if (NOT_AN_OPENING.test(title) || notForUs(title) || EXTRA_DOCUMENT.test(title) || (wanted && !wanted.test(title))) {
      leftOut.push(title);
      continue;
    }
    const nearby = pyHead(box.tag === "tr" ? rowText(box) : text(box), MAX_NEARBY);
    const document = hint.link === "no" ? null : boxDocument(box, pageUrl);
    const last = hint.last === undefined ? "" : boxText(box, hint.last);
    const lastDate = last ? lastOf(last) : readLastDate(nearby);
    if (isOld(title, `${document ? document[1] : ""} ${nearby}`, now, lastDate, days)) {
      leftOut.push(title);
      continue;
    }
    const id = !document || hint.id === "title" ? titleId(title, pageUrl) : documentId(document[0]);
    if (!notices.has(id)) {
      notices.set(id, {
        external_id: id,
        title,
        url: document ? document[0] : pageUrl,
        last_date: lastDate,
        has_document: document !== null,
        dated: newestDate(`${title} ${document ? document[1] : ""} ${nearby}`, now),
      });
    }
  }
  return keepOneLanguage(notices.values());
}

/** The last date in a place that holds only that date, or the opening and the closing date (IBPS). */
function lastOf(value: string): string | null {
  const dates = findAll(FULL_DATE, value).map((m) => parseDate(m[0])).filter((d): d is string => d !== null);
  return dates.length > 0 ? dates.reduce((a, b) => (b > a ? b : a)) : readLastDate(`Last date: ${value}`);
}

/** True for a table row with only column names. */
function isTableHead(box: Node): boolean {
  const row = box.tag === "tr" ? cells(box) : [];
  return row.length > 0 && (row.every((cell) => cell.tag === "th") || row.some((cell) => COLUMN_NAME.test(text(cell))));
}

// --- public JSON lists --------------------------------------------------------------------------------------------
type Item = Record<string, unknown>;

function isItem(value: unknown): value is Item {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

/** item.a.b for 'a.b'; the first entry of a list. '' when it is missing. */
function field(item: Item, path: string): string {
  let value: unknown = item;
  for (const name of path.split(".")) {
    if (Array.isArray(value)) value = value[0];
    value = isItem(value) && Object.hasOwn(value, name) ? value[name] : null;
  }
  if (typeof value === "string") return squeeze(unescape(value));
  return typeof value === "boolean" || Number.isInteger(value) ? String(value) : "";
}

/** Every object in the JSON that has the title field, in order. */
function* items(value: unknown, title: string, depth = 0): Generator<Item> {
  if (depth > MAX_JSON_DEPTH) return;
  if (isItem(value) && Object.hasOwn(value, title) && typeof value[title] === "string") {
    yield value;
    return;
  }
  for (const one of Array.isArray(value) ? value : isItem(value) ? Object.values(value) : []) {
    yield* items(one, title, depth + 1);
  }
}

/** Python's quote(text, safe=...) with the same letters left alone. */
function quote(value: string): string {
  return [...value].map((ch) => "/%:?=&+,;@".includes(ch) ? ch : encodeURIComponent(ch)).join("");
}

function jsonNotices(content: string, pageUrl: string, hint: Hint, now: Date, leftOut: string[]): Notice[] {
  let data: unknown;
  try {
    data = JSON.parse(content);
  } catch {
    throw new Error("the notice list is not JSON");
  }
  const fields: Hint = {};
  for (const part of hint.json!.split(", ")) {
    const [name, ...value] = pyStrip(part).split("=");
    fields[name] = value.join("=");
  }
  const wanted = patternOf(hint.wanted) ?? NOTICE_WORDS;
  const [onlyField, ...only] = (fields.only ?? "").split(":");
  const onlyValue = only.join(":").toLowerCase();
  const page = fields.page ?? pageUrl;
  const notices = new Map<string, Notice>();
  for (const item of items(data, fields.title!)) {
    const title = cleanTitle(field(item, fields.title!));
    leftOut.push(title); // the list can be read, also when nothing in it is an opening
    if (onlyField && field(item, onlyField).toLowerCase() !== onlyValue) continue;
    const fileName = fields.file === undefined ? "" : field(item, fields.file).replaceAll("\\", "/");
    const about = `${title} ${fileName.split("/").pop()!.replaceAll("_", " ")}`;
    if (!title || NOT_AN_OPENING.test(about) || notForUs(title) || !wanted.test(title)) continue;
    const last = fields.last === undefined ? "" : pyHead(field(item, fields.last), 10);
    const published = fields.date === undefined ? "" : pyHead(field(item, fields.date), 10);
    const lastDate = last ? lastOf(last) : null;
    if (isOld(title, `${fileName} ${last} ${published}`, now, lastDate, daysOf(hint))) continue;
    const url = fileName ? urljoin(fields.base ?? pageUrl, quote(fileName)) : page;
    const notice: Notice = {
      external_id: fileName ? documentId(url) : titleId(title, page),
      title,
      url,
      last_date: lastDate,
      has_document: fileName !== "",
      dated: newestDate(published, now),
    };
    // one opening often has several documents: the first, or the first with a date
    const same = notices.get(title.toLowerCase());
    if (!same || (notice.last_date && !same.last_date)) notices.set(title.toLowerCase(), notice);
  }
  return keepOneLanguage(notices.values());
}

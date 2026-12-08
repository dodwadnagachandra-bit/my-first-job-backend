// A faithful port of Python 3.13's html.parser.HTMLParser (convert_charrefs=True), the part psu_page.py uses:
// one feed() of the whole page and NO close(), so text the Python parser keeps waiting for at the end (an unclosed
// comment, a cut-off tag, a trailing '&...') is dropped here too. Also html.unescape().
// Behaviour checked against the real Python parser in supabase/functions/tests/psu_checker_test.ts
// (cases from code/tests/fixtures/psu_cases.json, made by Python).
import { HTML5, INVALID_CHARREFS, INVALID_CODEPOINTS } from "./entities.ts";
import { PY_SPACE, pyStrip } from "./pyre.ts";

export interface ParserHandler {
  starttag(tag: string, attrs: [string, string | null][]): void;
  startendtag(tag: string, attrs: [string, string | null][]): void;
  endtag(tag: string): void;
  data(text: string): void;
}

const CHARREF = /&(#[0-9]+;?|#[xX][0-9a-fA-F]+;?|[^\t\n\f <&#;]{1,32};?)/g;

function replaceCharref(_match: string, s: string): string {
  if (s[0] === "#") {
    const digits = s[1] === "x" || s[1] === "X" ? s.slice(2).replace(/;$/, "") : s.slice(1).replace(/;$/, "");
    const num = Number.parseInt(digits, s[1] === "x" || s[1] === "X" ? 16 : 10);
    if (String(num) in INVALID_CHARREFS) return INVALID_CHARREFS[String(num)];
    if ((num >= 0xd800 && num <= 0xdfff) || num > 0x10ffff || !Number.isFinite(num)) return "\ufffd";
    for (const [from, to] of INVALID_CODEPOINTS) if (num >= from && num <= to) return "";
    return String.fromCodePoint(num);
  }
  if (Object.hasOwn(HTML5, s)) return HTML5[s];
  // the longest name the standard knows without ';' (like '&ampx' -> '&x')
  for (let x = s.length - 1; x > 1; x--) {
    if (Object.hasOwn(HTML5, s.slice(0, x))) return HTML5[s.slice(0, x)] + s.slice(x);
  }
  return "&" + s;
}

/** Python's html.unescape(). */
export function unescape(s: string): string {
  if (!s.includes("&")) return s;
  return s.replace(CHARREF, replaceCharref);
}

// In attribute values (HTML5 rule): '&copy=3' in a link stays as it is; numeric references and exact names are read.
const ATTR_CHARREF = /&(#[0-9]+|#[xX][0-9a-fA-F]+|[a-zA-Z][a-zA-Z0-9]*)[;=]?/g;

/** Python's html.parser._unescape_attrvalue(). */
export function unescapeAttribute(s: string): string {
  if (!s.includes("&")) return s;
  return s.replace(ATTR_CHARREF, (ref) => {
    if (ref.startsWith("&#")) return unescape(ref);
    if (!ref.endsWith("=") && Object.hasOwn(HTML5, ref.slice(1))) return unescape(ref);
    return ref;
  });
}

const STARTTAG_OPEN = /<[a-zA-Z]/y;
const ENDTAG_OPEN = /<\/[a-zA-Z]/y;
const COMMENT_CLOSE = /--!?>/g;
const COMMENT_ABRUPT_CLOSE = /-?>/y;
const TAGFIND = /([a-zA-Z][^\t\n\r\f />]*)(?:[\t\n\r\f ]|\/(?!>))*/y;
const ATTRFIND =
  /((?<=['"\t\n\r\f /])[^\t\n\r\f />][^\t\n\r\f /=>]*)([\t\n\r\f ]*=[\t\n\r\f ]*('[^']*'|"[^"]*"|(?!['"])[^>\t\n\r\f ]*))?(?:[\t\n\r\f ]|\/(?!>))*/y;
const LOCATE_TAG_END =
  /[a-zA-Z][^\t\n\r\f />]*[\t\n\r\f /]*(?:(?<=['"\t\n\r\f /])[^\t\n\r\f />][^\t\n\r\f /=>]*(?:[\t\n\r\f ]*=[\t\n\r\f ]*(?:'[^']*'|"[^"]*"|(?!['"])[^>\t\n\r\f ]*))?[\t\n\r\f /]*)*>?/y;
const MARKED_SECTION_CLOSE = new RegExp(`\\][${PY_SPACE}]*\\][${PY_SPACE}]*>`, "gu"); // _markupbase: ]\s*]\s*>
const DECL_NAME = new RegExp(`[a-zA-Z][-_.a-zA-Z0-9]*[${PY_SPACE}]*`, "uy");
const MS_MARKED_SECTION_CLOSE = new RegExp(`\\][${PY_SPACE}]*>`, "gu");
const WAIT_FOR_CHARREF = /[\t\n\r\f ;]/g;

const CDATA_CONTENT_ELEMENTS = new Set(["script", "style"]);
const RCDATA_CONTENT_ELEMENTS = new Set(["textarea", "title"]);

function matchAt(re: RegExp, s: string, pos: number): RegExpExecArray | null {
  re.lastIndex = pos;
  return re.exec(s);
}

function searchFrom(re: RegExp, s: string, pos: number): RegExpExecArray | null {
  re.lastIndex = pos;
  return re.exec(s);
}

export class HtmlParser {
  private raw = "";
  private cdataElem: string | null = null;
  private escapable = true;
  private interesting: RegExp | null = null;

  constructor(private handler: ParserHandler) {}

  /** Text the parser is still waiting to understand (Python: self.rawdata); never read, as no close() comes. */
  get pending(): string {
    return this.raw;
  }

  /** Python's feed(); the parser is used for one whole page and never closed (like psu_page._read). */
  feed(data: string): void {
    this.raw += data;
    this.goahead();
  }

  private setCdataMode(elem: string, escapable: boolean) {
    this.cdataElem = elem.toLowerCase();
    this.escapable = escapable;
    // Python: re.compile(r'</%s(?=[\t\n\r\f />])' % elem, re.IGNORECASE|re.ASCII)
    this.interesting = new RegExp(`</${this.cdataElem.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}(?=[\\t\\n\\r\\f />])`, "gi");
  }

  private clearCdataMode() {
    this.cdataElem = null;
    this.escapable = true;
    this.interesting = null;
  }

  private goahead() {
    const raw = this.raw;
    const n = raw.length;
    let i = 0;
    while (i < n) {
      let j: number;
      if (!this.cdataElem) {
        j = raw.indexOf("<", i);
        if (j < 0) {
          // Python waits for more text when an '&' near the end might be a cut-off character reference
          const amp = raw.lastIndexOf("&");
          if (amp >= Math.max(i, n - 34) && !searchFrom(WAIT_FOR_CHARREF, raw, amp)) break;
          j = n;
        }
      } else {
        const match = searchFrom(this.interesting!, raw, i);
        if (match) j = match.index;
        else break; // inside <script> etc. without its end tag: Python waits (and the rest is never read)
      }
      if (i < j) this.handler.data(this.escapable ? unescape(raw.slice(i, j)) : raw.slice(i, j));
      i = j;
      if (i === n) break;
      // raw[i] is '<'
      let k: number;
      if (matchAt(STARTTAG_OPEN, raw, i)) k = this.parseStarttag(i);
      else if (raw.startsWith("</", i)) k = this.parseEndtag(i);
      else if (raw.startsWith("<!--", i)) k = this.parseComment(i);
      else if (raw.startsWith("<?", i)) k = this.parsePi(i);
      else if (raw.startsWith("<!", i)) k = this.parseHtmlDeclaration(i);
      else if (i + 1 < n) {
        this.handler.data("<");
        k = i + 1;
      } else break;
      if (k < 0) break; // incomplete: Python waits for more data, which never comes
      i = k;
    }
    this.raw = raw.slice(i);
  }

  private parseStarttag(i: number): number {
    const raw = this.raw;
    const located = matchAt(LOCATE_TAG_END, raw, i + 1)!;
    const endpos = located.index + located[0].length;
    if (raw[endpos - 1] !== ">") return -1;
    const attrs: [string, string | null][] = [];
    const found = matchAt(TAGFIND, raw, i + 1)!;
    let k = found.index + found[0].length;
    const tag = found[1].toLowerCase();
    while (k < endpos) {
      const m = matchAt(ATTRFIND, raw, k);
      if (!m) break;
      const name = m[1];
      const rest = m[2];
      let value: string | null = m[3] ?? null;
      if (!rest) value = null;
      else if (
        value !== null && value.length > 0 &&
        ((value[0] === "'" && value[value.length - 1] === "'") || (value[0] === '"' && value[value.length - 1] === '"'))
      ) value = value.slice(1, -1);
      if (value) value = unescapeAttribute(value);
      attrs.push([name.toLowerCase(), value]);
      k = m.index + m[0].length;
    }
    const end = pyStrip(raw.slice(k, endpos));
    if (end !== ">" && end !== "/>") {
      this.handler.data(raw.slice(i, endpos));
      return endpos;
    }
    if (end.endsWith("/>")) {
      this.handler.startendtag(tag, attrs); // XHTML-style empty tag: <br/>
    } else {
      this.handler.starttag(tag, attrs);
      if (CDATA_CONTENT_ELEMENTS.has(tag)) this.setCdataMode(tag, false);
      else if (RCDATA_CONTENT_ELEMENTS.has(tag)) this.setCdataMode(tag, true);
    }
    return endpos;
  }

  private parseEndtag(i: number): number {
    const raw = this.raw;
    if (raw.indexOf(">", i + 2) < 0) return -1;
    if (!matchAt(ENDTAG_OPEN, raw, i)) {
      if (raw[i + 2] === ">") return i + 3; // '</>' is ignored
      return this.parseBogusComment(i);
    }
    const located = matchAt(LOCATE_TAG_END, raw, i + 2)!;
    const j = located.index + located[0].length;
    if (raw[j - 1] !== ">") return -1;
    const found = matchAt(TAGFIND, raw, i + 2)!;
    this.handler.endtag(found[1].toLowerCase());
    this.clearCdataMode();
    return j;
  }

  private parseComment(i: number): number {
    const raw = this.raw;
    let match = searchFrom(COMMENT_CLOSE, raw, i + 4);
    if (!match) {
      match = matchAt(COMMENT_ABRUPT_CLOSE, raw, i + 4);
      if (!match) return -1;
    }
    return match.index + match[0].length; // comments carry no text for us
  }

  private parseBogusComment(i: number): number {
    const pos = this.raw.indexOf(">", i + 2);
    return pos === -1 ? -1 : pos + 1;
  }

  private parsePi(i: number): number {
    const pos = this.raw.indexOf(">", i + 2);
    return pos === -1 ? -1 : pos + 1;
  }

  private parseHtmlDeclaration(i: number): number {
    const raw = this.raw;
    if (raw.startsWith("<!--", i)) return this.parseComment(i);
    if (raw.startsWith("<![CDATA[", i)) return this.parseMarkedSection(i);
    if (raw.slice(i, i + 9).toLowerCase() === "<!doctype") {
      const gt = raw.indexOf(">", i + 9);
      return gt === -1 ? -1 : gt + 1;
    }
    return this.parseBogusComment(i);
  }

  /** _markupbase.ParserBase.parse_marked_section (only reached for '<![CDATA['). */
  private parseMarkedSection(i: number): number {
    const raw = this.raw;
    const name = matchAt(DECL_NAME, raw, i + 3);
    if (!name) return -1;
    const sectName = name[0].replace(new RegExp(`[${PY_SPACE}]+$`, "u"), "").toLowerCase();
    let match: RegExpExecArray | null;
    if (["temp", "cdata", "ignore", "include", "rcdata"].includes(sectName)) {
      match = searchFrom(MARKED_SECTION_CLOSE, raw, i + 3);
    } else if (["if", "else", "endif"].includes(sectName)) {
      match = searchFrom(MS_MARKED_SECTION_CLOSE, raw, i + 3);
    } else {
      throw new Error("unknown status keyword in marked section");
    }
    return match ? match.index + match[0].length : -1;
  }
}

// Text of a PDF's first pages, like code/watcher/pdf_text.py (pypdf on King's PC), with pdf.js from the npm
// package unpdf (pure JavaScript, made for edge runtimes; no native code, no worker). The text is not letter for
// letter the same as pypdf's, but on the 95 saved PSU notices the rules (last date, posts, qualification, age
// limit) give the same result for 93 (see supabase/functions/tests/psu_checker_test.ts and psu_cases.json).
// pypdf's text reaches the rules through print() on Windows, so every line ends with "\r\n"; we do the same,
// because the rules count letters between 'last date' and the date.
import { getDocumentProxy } from "npm:unpdf@2.2.3";
import { HeavyPdfError } from "./errors.ts";
import { pyHead, pyLen, pyStrip } from "./pyre.ts";

export const MAX_PAGES = 15;
export const MAX_LETTERS = 200_000;
// Bigger PDFs are not opened here at all (HeavyPdfError; the PC reads them): pdf.js reads the whole file before the
// first time check, and a 15 MB notice (BEML) could use up the call's ~2 s of CPU, which makes Supabase stop the
// call. The biggest saved notice (HPCL, 6.8 MiB = 7.2 MB) still fits; most are under 2 MB.
export const HEAVY_PDF_BYTES = 8 * 1024 * 1024;

const LONE_SURROGATE = /[\ud800-\udbff](?![\udc00-\udfff])|(?<![\ud800-\udbff])[\udc00-\udfff]/g;

interface TextItem {
  str?: string;
  hasEOL?: boolean;
}

/**
 * The text of the first MAX_PAGES pages ('' for a scanned PDF). Throws when the PDF cannot be read, and
 * HeavyPdfError when it is bigger than HEAVY_PDF_BYTES or reading takes longer than limitMs (checked after each page).
 */
export async function pdfText(bytes: Uint8Array, limitMs: number, now: () => number = () => performance.now()): Promise<string> {
  if (bytes.length > HEAVY_PDF_BYTES) {
    throw new HeavyPdfError(`the PDF is ${(bytes.length / 1048576).toFixed(1)} MiB, more than the Edge opens`);
  }
  const started = now();
  // verbosity 0 = no font warnings in the log. (This pdf.js version has no eval-based font code at all, so the old
  // isEvalSupported option is gone.)
  const pdf = await getDocumentProxy(bytes, { verbosity: 0, disableFontFace: true });
  const parts: string[] = [];
  let letters = 0;
  try {
    for (let n = 1; n <= Math.min(MAX_PAGES, pdf.numPages); n++) {
      if (now() - started > limitMs) {
        throw new HeavyPdfError(`reading the PDF took more than ${limitMs} ms (page ${n} of ${pdf.numPages})`);
      }
      const page = await pdf.getPage(n);
      const content = await page.getTextContent();
      let text = "";
      for (const item of content.items as TextItem[]) {
        if (typeof item.str === "string") text += item.str + (item.hasEOL ? "\n" : "");
      }
      page.cleanup();
      parts.push(pyHead(text, MAX_LETTERS - letters));
      letters += pyLen(text);
      if (letters >= MAX_LETTERS) break;
    }
  } finally {
    // free pdf.js' memory (destroy() exists on newer pdf.js only)
    await (pdf as unknown as { destroy?: () => Promise<void> }).destroy?.().catch(() => {});
  }
  // print() of each page on Windows: "\n" becomes "\r\n"; letters Python cannot print become '?'
  const printed = parts.map((part) => part + "\n").join("").replaceAll("\n", "\r\n").replace(LONE_SURROGATE, "?");
  return pyStrip(printed);
}

# Small program used by psu_download.py: prints the text of a PDF's first pages.
# Usage: python pdf_text.py <file.pdf> [folder with extra libraries]
import sys

MAX_PAGES = 15
MAX_LETTERS = 200_000


def main():
    if len(sys.argv) > 2:
        sys.path.append(sys.argv[2])
    try:
        from pypdf import PdfReader
    except ImportError:
        sys.exit(3)  # NO_LIBRARY in psu_download.py
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    letters = 0
    for page in PdfReader(sys.argv[1]).pages[:MAX_PAGES]:
        text = page.extract_text() or ""
        print(text[: MAX_LETTERS - letters])
        letters += len(text)
        if letters >= MAX_LETTERS:
            break


if __name__ == "__main__":
    main()

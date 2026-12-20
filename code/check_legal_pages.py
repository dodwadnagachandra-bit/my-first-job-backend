# Checks the web pages in docs/ (privacy policy, delete account, terms) before they are published: lists blanks that
# are still to be filled in, such as [DATE], and links to files or page sections that do not exist.
# Offline: links to other websites are not opened. Run from the code folder: python check_legal_pages.py
# Exit code 0 = ready to publish, 1 = something is left to do.
import re
import sys
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urlsplit

DOCS = Path(__file__).resolve().parent.parent / "docs"
REQUIRED_PAGES = ("index.html", "privacy.html", "delete-account.html", "terms.html")
# [DATE], [EMAIL SENDER IN USE], also with a note behind it: [EMAIL SENDER IN USE: Resend and/or Google (Gmail)]
BLANK = re.compile(r"\[[A-Z][A-Z0-9 /-]+(?::[^\]]*)?\]")


class _Page(HTMLParser):
    """Collects a page's text, links (href, src) and ids."""

    def __init__(self, html):
        super().__init__()
        self.parts, self.links, self.ids = [], [], set()
        self.feed(html)
        self.close()

    def handle_starttag(self, tag, attrs):
        for name, value in attrs:
            if name in ("href", "src"):
                self.links.append(value or "")
            elif name == "id" and value:
                self.ids.add(value)
            elif value:
                self.parts.append(f" {value} ")  # a blank can also hide in a description or alt text

    def handle_data(self, data):
        self.parts.append(data)

    @property
    def text(self):
        return " ".join("".join(self.parts).split())  # a blank may be broken over two lines


def find_blanks(html):
    """The blanks left in a page, each once, in order."""
    page = _Page(html)
    return list(dict.fromkeys(BLANK.findall(page.text) + [b for link in page.links for b in BLANK.findall(link)]))


def _exists(folder, relative):
    """Is there a file with exactly this name? GitHub Pages cares about capital letters, Windows does not."""
    current = folder
    for part in Path(relative).parts:
        if part == ".." or not current.is_dir() or part not in {entry.name for entry in current.iterdir()}:
            return False
        current = current / part
    return current.is_file()


def find_broken_links(html, folder):
    """The links of a page in `folder` that lead nowhere: missing files or sections, and links starting with "/"
    (the site lives in a sub-folder of github.io, so those would leave it)."""
    page, broken = _Page(html), []
    for link in page.links:
        if BLANK.search(link):
            continue  # listed as a blank already
        parts = urlsplit(link)
        if parts.scheme or parts.netloc:
            continue  # another website or mailto:
        path, ids = unquote(parts.path), page.ids
        if not path and not parts.fragment:
            broken.append(link or "(empty link)")
            continue
        if path:
            if path.startswith("/") or not _exists(folder, path):
                broken.append(link)
                continue
            if parts.fragment:
                ids = _Page((folder / path).read_text(encoding="utf-8")).ids
        if parts.fragment and parts.fragment not in ids:
            broken.append(link)
    return list(dict.fromkeys(broken))


def check(folder):
    """All problems as lines of text; an empty list means ready to publish."""
    folder = Path(folder)
    problems = [f"{name}: page missing" for name in REQUIRED_PAGES if not (folder / name).is_file()]
    for path in sorted(folder.glob("*.html")):
        html = path.read_text(encoding="utf-8")
        problems += [f"{path.name}: blank to fill in: {blank}" for blank in find_blanks(html)]
        problems += [f"{path.name}: broken link: {link}" for link in find_broken_links(html, folder)]
    return problems


def main(folder=DOCS):
    problems = check(folder)
    for line in problems:
        print(line)
    if problems:
        print(f"NOT ready to publish: {len(problems)} thing(s) to fix")
        return 1
    print("Ready to publish: no blanks left, all links between the pages work")
    return 0


if __name__ == "__main__":
    sys.exit(main())

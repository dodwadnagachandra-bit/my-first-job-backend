# Fetches each company's logo (its website's icon) ONCE and stores it in OUR Supabase Storage bucket "company-logos"
# (database/migration_step20_company_logos.sql), then saves the file's public address in companies.logo_url. The app
# shows logos only from our own project, so phones never tell Google or anyone else which companies a user looks at.
#
# Run by hand from the code folder (uses SUPABASE_URL and SUPABASE_SECRET_KEY from .env, never prints them):
#   python fetch_logos.py            companies with a website and no logo yet (same as --missing)
#   python fetch_logos.py --all      every company with a website again (e.g. after a company changed its logo)
#   python fetch_logos.py --limit 5  only the first 5 (a quick try)
#   python fetch_logos.py --names "NTPC,AMD"   only these companies (exact names, any case)
#   python fetch_logos.py --dry-run ...        only reports which source would win; uploads and changes NOTHING
#   python fetch_logos.py --file "AMD=downloads\logos\amd.svg" [--file ...]   hand-picked file (only inside
#                                      downloads\logos) for these companies only, replacing a logo they already have;
#                                      checked like a header logo (SVG rules, size, up to 4:1, not white or empty)
# Icon sources, in this order (the first usable icon wins; the log line "Logo saved for ..." names the source):
#   1. Google's favicon service (asks for 128 px), 2. DuckDuckGo's icon service, for the website (e.g. cisco.com),
#   3./4. the same two services for www.<website> (some sites give their icon only there),
#   5. the company's own home page https://<website>/ (or https://www.<website>/ when that one cannot be read):
#      a. the icons named in its <link rel="apple-touch-icon"> / <link rel="icon" sizes=...> tags, biggest first,
#         plus /apple-touch-icon.png as a guess (at most 5 of these),
#      b. SVG icons (<link rel="icon" type="image/svg+xml"> or .svg; sizes="any" counts as big),
#      c. header logos: the first 3 <img> whose src, alt, class or id (or that of the link around it) says "logo",
#         those inside <header>/<nav> or in a link to the home page first; they may be up to 4 times wider than high,
#      d. <meta property="og:image">, only when it is about square (often it is a wide banner),
#      e. <link rel="mask-icon"> (a one-colour SVG), last.
#      At most 8 files per home page. A file that ends a search must be at least 64 px on its short side; otherwise
#      the one with the longest short side is kept.
# SVG pictures (phones cannot show them in an Image) are drawn into a 256 px PNG (longer side, transparent
# background) by the optional library resvg_py (in downloads/python_packages; without it SVGs are skipped with one log
# line). SVGs with a script, foreignObject, XML entities or links to other files are refused before drawing (the
# library would read files from this PC); drawing runs as a separate program (watcher/svg_render.py) with a 10 s limit.
# A drawing that is (almost) empty or all white (invisible on the white tile) is refused. Only the PNG is stored.
# An icon is refused when the source says it has none (not 200), when it is not a PNG/ICO/GIF/JPEG/WebP/SVG picture,
# smaller than 32 x 32 px, bigger than 512 KB, or a known generic "no icon" picture. Then the company keeps its letter
# tile. Addresses taken from a home page are fetched only over http/https and only when the site name leads to the
# public internet (also after each redirect, at most 5); reading stops at 512 KB or after 30 s.
# 1 s between requests, polite retries (429 / server errors / network errors), never stops on one company's problem,
# and ends with a summary line. After a new logo is saved, the company's older file with another extension (e.g.
# c1.ico when c1.png is new) is deleted from the bucket. Exit code 1 when a company failed (download worked but saving
# did not) or the list of companies could not be read.
import argparse
import hashlib
import importlib.util
import logging
import os
import re
import subprocess
import sys
import threading
import time
import zlib
from html.parser import HTMLParser
from pathlib import Path
from typing import NamedTuple
from urllib.parse import urljoin, urlsplit

import requests

from watcher.config import load_settings
from watcher.psu_download import DOWNLOADS, LIBRARIES, check_address, new_session
from watcher.repository import LOGO_BUCKET, create_repository

log = logging.getLogger("watcher")

GOOGLE_URL = "https://www.google.com/s2/favicons"
DUCKDUCKGO_URL = "https://icons.duckduckgo.com/ip3/{domain}.ico"
REQUEST_GAP_SECONDS = 1  # between any two requests (icon services and company sites)
TIMEOUT_SECONDS = 15
MAX_TRIES = 3
RETRY_WAITS = (2, 5)  # seconds before the 2nd and 3rd try
MAX_RETRY_AFTER = 30
MIN_SIDE = 32  # smaller icons look blurry on the 44 dp tile
GOOD_SIDE = 64  # a home-page icon this big ends the search at once; smaller usable ones are kept as a fallback
MAX_BYTES = 512 * 1024  # = the bucket's file_size_limit; also the most read of a home page
MAX_READ_SECONDS = 30  # a site that sends its page very slowly is given up after this
READ_CHUNK = 1024  # small pieces, so the 30 s limit is checked often
MAX_REDIRECTS = 5
MAX_PAGE_ICONS = 8  # icon files downloaded per home page at most (politeness)
MAX_LINK_ICONS = 5  # of them at most this many from <link rel="icon"> tags and the guess, so the other kinds get a turn
MAX_ICON_LINKS = 50  # <link> tags looked at per page
MAX_LOGO_IMAGES = 3  # header logo <img> tried per page
MAX_LOGO_SCAN = 30  # "logo" <img> tags noted per page (before picking the 3)
LOGO_MAX_RATIO = 4  # a header logo may be 4 times wider than high (400x100), not more
LOGO_MAX_SIDE = 1000  # a header logo is drawn small; a bigger "logo" picture is a background, banner or social icon
# <img> whose src/alt/class/id has one of these words is not the company's own logo (or is white, made for a dark bar)
LOGO_SKIP_WORDS = ("background", "banner", "hero", "partner", "customer", "client", "award", "facebook", "twitter",
                   "linkedin", "instagram", "youtube", "whatsapp", "pinterest", "social", "white")
LOGO_ALT_WORDS = 5  # an alt text with more words describes a photo: its "logo" does not count
# og:image only when about square. Not 2: the usual og:image is a 1200x630 banner (1.9:1), which looks bad on a tile.
OG_MAX_RATIO = 1.5
ANY_SIZE = 1024  # sizes="any" (an SVG can be drawn at any size) counts as big
SVG_SIDE = 256  # an SVG is drawn this big on its longer side
SVG_SECONDS = 10  # time limit for drawing one SVG
NO_RENDERER = 3  # exit code of watcher/svg_render.py when resvg_py is missing
SVG_RENDER_SCRIPT = Path(__file__).resolve().with_name("watcher") / "svg_render.py"
PROJECT_DIR = DOWNLOADS.parent  # --file paths are relative to the project folder
LOGO_FILES = DOWNLOADS / "logos"  # hand-picked logo files (--file) must be inside this folder
# A PNG with fewer visible pixels than this share counts as empty; with fewer visible NON-white pixels as white.
MIN_VISIBLE_SHARE = 0.005
# A picture with a transparent background (fewer visible pixels than OPAQUE_SHARE) whose visible pixels are at least
# WHITE_SHARE white is a white logo with a small coloured mark (Tata Steel: 95 % white): mostly invisible on the tile.
OPAQUE_SHARE = 0.95
WHITE_SHARE = 0.85
CHECK_PIXELS_MAX = 300_000  # pixels: bigger PNGs are not decoded for the empty/white check (time)
KIND_ICON, KIND_SVG, KIND_LOGO, KIND_OG, KIND_MASK = "icon", "svg icon", "header logo", "og:image", "mask-icon"
OG_PROPERTIES = frozenset({"og:image", "og:image:url", "og:image:secure_url"})
MAX_SVG_DATA_BYTES = 100 * 1024  # an embedded data: picture in an SVG may be at most this long
SAFE_DATA_IMAGES = ("data:image/png", "data:image/jpeg", "data:image/jpg", "data:image/gif", "data:image/webp")
REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; logo-fetcher/1.0)", "Accept": "image/*"}
# Company sites: a normal browser name (some sites refuse unknown programs), still one request per second.
SITE_USER_AGENT = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                   "Chrome/124.0 Safari/537.36")
PAGE_HEADERS = {"User-Agent": SITE_USER_AGENT, "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.5",
                "Accept-Language": "en-US,en;q=0.9"}
# Pictures from company sites: like a browser (some, e.g. cisco.com, refuse requests without a language or without
# the page as Referer; homepage_icon adds the Referer). image/webp is NOT named: image servers (e.g. Next.js) then send
# PNG, whose pixels the empty/white check can read (WebP cannot be decoded without a library).
SITE_ICON_HEADERS = {"User-Agent": SITE_USER_AGENT, "Accept": "image/png,image/svg+xml,image/*;q=0.8,*/*;q=0.5",
                     "Accept-Language": "en-US,en;q=0.9"}
ICON_RELS = frozenset({"icon", "apple-touch-icon", "apple-touch-icon-precomposed"})  # "shortcut icon" has "icon"
APPLE_TOUCH_SIZE = 180  # what an apple-touch-icon without sizes= usually is
# sha256 of generic "no icon" pictures that a service sends with status 200. The services normally answer 404 for
# a site without an icon (refused anyway); if a generic picture ever slips through, add the hash from the log here.
KNOWN_DEFAULT_ICON_SHA256 = frozenset()
# website = plain lower-case domain, the same rule as the companies_website_format check in migration step 20
DOMAIN_RE = re.compile(r"^(?=.{1,253}$)([a-z0-9]([a-z0-9-]*[a-z0-9])?\.)+[a-z]{2,}$")

CONTENT_TYPES = {"png": "image/png", "gif": "image/gif", "jpg": "image/jpeg", "webp": "image/webp",
                 "ico": "image/x-icon"}
_JPEG_SIZE_MARKERS = {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF}
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


class Icon:
    """A usable icon: the bytes to store, file extension, content type, pixel size and where it came from."""

    def __init__(self, data, ext, width, height, source):
        self.data, self.ext, self.width, self.height, self.source = data, ext, width, height, source
        self.content_type = CONTENT_TYPES[ext]
        self.sha256 = hashlib.sha256(data).hexdigest()


def _u16be(data, at):
    return int.from_bytes(data[at:at + 2], "big")


def _u16le(data, at):
    return int.from_bytes(data[at:at + 2], "little")


def _u24le(data, at):
    return int.from_bytes(data[at:at + 3], "little")


def _u32le(data, at):
    return int.from_bytes(data[at:at + 4], "little")


def _jpeg_size(data):
    """(width, height) from a JPEG's frame header, or None."""
    at = 2
    while at + 9 < len(data):
        if data[at] != 0xFF:
            return None
        marker = data[at + 1]
        if marker == 0xFF:  # padding
            at += 1
            continue
        if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:  # markers without a length
            at += 2
            continue
        length = _u16be(data, at + 2)
        if length < 2:
            return None
        if marker in _JPEG_SIZE_MARKERS:
            return _u16be(data, at + 7), _u16be(data, at + 5)
        at += 2 + length
    return None


def _webp_size(data):
    chunk = data[12:16]
    if chunk == b"VP8 " and len(data) >= 30:
        return _u16le(data, 26) & 0x3FFF, _u16le(data, 28) & 0x3FFF
    if chunk == b"VP8L" and len(data) >= 25 and data[20] == 0x2F:
        b0, b1, b2, b3 = data[21:25]
        return 1 + (((b1 & 0x3F) << 8) | b0), 1 + (((b3 & 0x0F) << 10) | (b2 << 2) | ((b1 & 0xC0) >> 6))
    if chunk == b"VP8X" and len(data) >= 30:
        return 1 + _u24le(data, 24), 1 + _u24le(data, 27)
    return None


def image_info(data):
    """(ext, width, height) of a PNG, GIF, JPEG, WebP or ICO picture (for ICO: its largest image), else None.
    Reads only the headers (no image library needed)."""
    if not isinstance(data, (bytes, bytearray)) or len(data) < 10:
        return None
    if data.startswith(PNG_SIGNATURE) and len(data) >= 24 and data[12:16] == b"IHDR":
        return "png", int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "gif", _u16le(data, 6), _u16le(data, 8)
    if data[:2] == b"\xff\xd8":
        size = _jpeg_size(data)
        return ("jpg", *size) if size else None
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        size = _webp_size(data)
        return ("webp", *size) if size else None
    entry = _largest_ico_entry(data)
    if entry:
        return "ico", entry[0], entry[1]
    return None


def _largest_ico_entry(data):
    """(width, height, offset, size) of the biggest image inside an ICO file, or None when it is not an ICO."""
    if data[:4] != b"\x00\x00\x01\x00":
        return None
    count = _u16le(data, 4)
    best = None
    for index in range(count):
        at = 6 + 16 * index
        if at + 16 > len(data):
            return None
        width, height = data[at] or 256, data[at + 1] or 256  # 0 means 256 px
        size, offset = _u32le(data, at + 8), _u32le(data, at + 12)
        if size <= 0 or offset + size > len(data):
            continue
        if best is None or width * height > best[0] * best[1]:
            best = (width, height, offset, size)
    return best


def looks_like_svg(data):
    """True when the file starts like an SVG picture (and not like a web page)."""
    head = bytes(data[:4096]).lstrip(b"\xef\xbb\xbf \t\r\n").lower()
    return head.startswith(b"<") and b"<svg" in head and b"<html" not in head and b"<!doctype html" not in head


def svg_text(data):
    """The SVG file as text (UTF-8; anything else is read as Latin-1, which never fails)."""
    data = bytes(data)
    if data.startswith(b"\xef\xbb\xbf"):
        data = data[3:]
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("latin-1")


# Any href / xlink:href (or another prefix:href) attribute, and any CSS url(...), in the lower-cased SVG text.
_SVG_HREF_RE = re.compile(r"""(?:^|[\s"'])(?:[\w.-]+:)?href\s*=\s*(["'])(.*?)\1""", re.S)
_SVG_URL_RE = re.compile(r"""url\(\s*(['"]?)(.*?)\1\s*\)""", re.S)


def svg_problem(text):
    """Why an SVG must not be drawn, or "" when it is safe. The drawing library never goes online, but it DOES read
    files from this PC named in <image href="C:/..."> (the PNG would then be public), so only links inside the SVG
    itself (#name) and embedded PNG/JPEG/GIF/WebP pictures are allowed. Scripts and foreignObject are refused too
    (never drawn anyway, but a sign of an unusual file), and XML entities (they could hide the rest)."""
    low = text.lower()
    for marker, reason in (("<script", "has a script"), ("<foreignobject", "has a foreignObject"),
                           ("<!entity", "defines XML entities"), ("@import", "imports a style sheet")):
        if marker in low:
            return reason
    for _quote, value in _SVG_HREF_RE.findall(low):
        value = value.strip()
        if not value.startswith("#") and not value.startswith(SAFE_DATA_IMAGES):
            return "links to another file"
        if value.startswith(SAFE_DATA_IMAGES) and len(value) > MAX_SVG_DATA_BYTES:
            return f"embedded picture too big (over {MAX_SVG_DATA_BYTES // 1024} KB)"
    for _quote, value in _SVG_URL_RE.findall(low):
        if not value.strip().startswith("#"):
            return "links to another file"
    return ""


def render_svg(text):
    """(PNG, "") of the SVG drawn SVG_SIDE px on its longer side on a transparent background, or (None, reason).
    Runs watcher/svg_render.py as a separate program with a time limit (a broken SVG cannot freeze this one)."""
    try:
        result = subprocess.run([sys.executable, "-I", str(SVG_RENDER_SCRIPT), str(LIBRARIES), str(SVG_SIDE)],
                                input=text.encode("utf-8"), capture_output=True, timeout=SVG_SECONDS)
    except subprocess.TimeoutExpired:
        return None, f"SVG took over {SVG_SECONDS} s to draw"
    except OSError as error:
        return None, f"SVG reader could not start ({type(error).__name__})"
    if result.returncode == NO_RENDERER:
        return None, "SVG reader resvg_py not installed"
    if result.returncode:
        problem = result.stderr.decode("utf-8", "replace").strip()[:150]
        return None, f"SVG not drawable ({problem or 'exit code ' + str(result.returncode)})"
    if not result.stdout.startswith(PNG_SIGNATURE):
        return None, "SVG reader gave no PNG"
    return result.stdout, ""


def find_svg_renderer():
    """render_svg when the optional library resvg_py can be found (also in downloads/python_packages), else None."""
    if LIBRARIES.is_dir() and str(LIBRARIES) not in sys.path:
        sys.path.append(str(LIBRARIES))  # last, so a normally installed copy wins
    try:
        found = importlib.util.find_spec("resvg_py") is not None
    except (ImportError, ValueError):
        found = False
    return render_svg if found else None


def _unfilter_row(kind, line, previous, bpp):
    """Undoes a PNG row filter in place (bpp = bytes per pixel, at least 1). False for an unknown filter."""
    if kind == 1:
        for i in range(bpp, len(line)):
            line[i] = (line[i] + line[i - bpp]) & 255
    elif kind == 2:
        for i in range(len(line)):
            line[i] = (line[i] + previous[i]) & 255
    elif kind == 3:
        for i in range(len(line)):
            left = line[i - bpp] if i >= bpp else 0
            line[i] = (line[i] + ((left + previous[i]) >> 1)) & 255
    elif kind == 4:
        for i in range(len(line)):
            a = line[i - bpp] if i >= bpp else 0
            b, c = previous[i], previous[i - bpp] if i >= bpp else 0
            p = a + b - c
            pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
            line[i] = (line[i] + (a if pa <= pb and pa <= pc else b if pb <= pc else c)) & 255
    elif kind != 0:
        return False
    return True


_PNG_CHANNELS = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}  # grey, RGB, palette, grey + alpha, RGBA


def _png_samples(line, depth, count):
    """The first `count` samples of an unfiltered row as numbers 0-255 (16-bit: the high byte; 1/2/4-bit: unpacked,
    palette indexes stay indexes)."""
    if depth == 8:
        return line[:count]
    if depth == 16:
        return line[0:2 * count:2]
    per_byte, mask = 8 // depth, (1 << depth) - 1
    return [(line[i // per_byte] >> (8 - depth * (i % per_byte + 1))) & mask for i in range(count)]


def png_visibility(png):
    """(visible pixels, near-white visible pixels, all pixels) of a PNG, or None when it cannot be checked (not a
    PNG, interlaced, bigger than CHECK_PIXELS_MAX, broken): then nothing is refused. Visible = alpha >= 32 (opaque
    types: every pixel). Reads grey, RGB, palette (with tRNS transparency), grey + alpha and RGBA PNGs."""
    if not png.startswith(PNG_SIGNATURE):
        return None
    at, header, parts, palette, trns = 8, None, [], b"", b""
    while at + 8 <= len(png):
        length, kind = int.from_bytes(png[at:at + 4], "big"), png[at + 4:at + 8]
        chunk = png[at + 8:at + 8 + length]
        if kind == b"IHDR":
            header = chunk
        elif kind == b"PLTE":
            palette = chunk
        elif kind == b"tRNS":
            trns = chunk
        elif kind == b"IDAT":
            parts.append(chunk)
        elif kind == b"IEND":
            break
        at += 12 + length
    if header is None or len(header) < 13:
        return None
    width, height = int.from_bytes(header[0:4], "big"), int.from_bytes(header[4:8], "big")
    depth, color, interlace = header[8], header[9], header[12]
    channels = _PNG_CHANNELS.get(color)
    if (channels is None or interlace or depth not in (1, 2, 4, 8, 16) or (depth < 8 and color not in (0, 3))
            or (color == 3 and (depth == 16 or not palette)) or not 0 < width * height <= CHECK_PIXELS_MAX):
        return None
    stride = (width * channels * depth + 7) // 8
    bpp = max(1, channels * depth // 8)
    try:
        raw = zlib.decompressobj().decompress(b"".join(parts), height * (stride + 1))
    except zlib.error:
        return None
    if len(raw) < height * (stride + 1):
        return None
    scale = 255 // ((1 << depth) - 1) if depth < 8 and color == 0 else 1  # 1/2/4-bit grey to 0-255
    previous, visible, light = bytearray(stride), 0, 0
    for row in range(height):
        start = row * (stride + 1)
        line = bytearray(raw[start + 1:start + 1 + stride])
        if not _unfilter_row(raw[start], line, previous, bpp):
            return None
        previous = line
        samples = _png_samples(line, depth, width * channels)
        for x in range(width):
            pixel = samples[x * channels:(x + 1) * channels]
            if color == 3:
                index = pixel[0]
                alpha = trns[index] if index < len(trns) else 255
                rgb = palette[3 * index:3 * index + 3] or b"\x00\x00\x00"
            elif color == 6:
                rgb, alpha = pixel[:3], pixel[3]
            elif color == 4:
                rgb, alpha = (pixel[0],) * 3, pixel[1]
            elif color == 2:
                rgb, alpha = pixel, 255
            else:
                rgb, alpha = (pixel[0] * scale,) * 3, 255
            if alpha >= 32:
                visible += 1
                if min(rgb) > 230:
                    light += 1
    return visible, light, width * height


def usable_icon(data, source, kind=KIND_ICON, renderer=None):
    """An Icon when the picture is good enough for the app, else (None, reason). kind decides the allowed shape
    (header logo up to 4:1, og:image up to 1.5:1, icons any); renderer (render_svg or a test fake) draws SVGs."""
    if not data:
        return None, "empty answer"
    if len(data) > MAX_BYTES:
        return None, f"too big ({len(data)} bytes)"
    info, drawn = image_info(data), False
    if info is None and looks_like_svg(data):
        if renderer is None:
            return None, "an SVG (no SVG reader installed)"
        text = svg_text(data)
        problem = svg_problem(text)
        if problem:
            return None, f"SVG refused: {problem}"
        data, reason = renderer(text)
        if data is None:
            return None, reason
        if len(data) > MAX_BYTES:
            return None, f"SVG drawing too big ({len(data)} bytes)"
        info, drawn, source = image_info(data), True, source + " [SVG]"
    if info is None:
        return None, "not a PNG/ICO/GIF/JPEG/WebP/SVG picture"
    ext, width, height = info
    if ext == "ico":
        # Many ICO files hold a PNG for the large size: store that PNG (every phone shows PNG).
        width, height, offset, size = _largest_ico_entry(data)
        inner = bytes(data[offset:offset + size])
        inner_info = image_info(inner) if inner.startswith(PNG_SIGNATURE) else None
        if inner_info:
            ext, width, height = inner_info
            data = inner
    if min(width, height) < MIN_SIDE:
        return None, f"too small ({width}x{height})"
    ratio = max(width, height) / min(width, height)
    if kind == KIND_OG and ratio > OG_MAX_RATIO:
        return None, f"not square enough ({width}x{height}, probably a banner)"
    if kind == KIND_LOGO and ratio > LOGO_MAX_RATIO:
        return None, f"too wide ({width}x{height})"
    if kind == KIND_LOGO and max(width, height) > LOGO_MAX_SIDE:
        return None, f"too big for a header logo ({width}x{height})"
    if ext == "png":
        # Refuse an empty picture and a white one (e.g. a logo made for a dark header bar): on the app's white tile
        # both look like an empty tile, so the letter tile is better. A coloured logo on a white background passes.
        seen = png_visibility(data)
        if seen:
            visible, light, total = seen
            if visible < total * MIN_VISIBLE_SHARE:
                return None, f"(almost) empty picture ({width}x{height})"
            if visible - light < total * MIN_VISIBLE_SHARE or \
                    (visible < total * OPAQUE_SHARE and light >= visible * WHITE_SHARE):
                return None, f"white picture, invisible on the white tile ({width}x{height})"
    icon = Icon(bytes(data), ext, width, height, source)
    if icon.sha256 in KNOWN_DEFAULT_ICON_SHA256:
        return None, "a generic 'no icon' picture"
    return icon, ""


def _retry_wait(response, attempt):
    default = RETRY_WAITS[min(attempt, len(RETRY_WAITS) - 1)]
    if response is None:
        return default
    try:
        value = float(response.headers.get("Retry-After", default))
    except (TypeError, ValueError):
        return default
    if value != value or value in (float("inf"), float("-inf")):  # NaN or infinite
        return default
    return min(max(value, 0), MAX_RETRY_AFTER)


def _close(response):
    close = getattr(response, "close", None)
    if callable(close):
        try:
            close()
        except Exception:
            pass


def _read_capped(response, clock=time.monotonic):
    """The body of a streamed answer, or None when it is bigger than MAX_BYTES or takes over MAX_READ_SECONDS.

    The reading runs in a helper thread: a site that sends one letter every few seconds never triggers the normal
    timeout and could keep one read waiting for a long time. After MAX_READ_SECONDS we stop waiting and close the
    answer (which ends the helper's wait too). An error while reading is raised here, as without the thread."""
    try:
        if int(response.headers.get("Content-Length") or 0) > MAX_BYTES:
            return None
    except (TypeError, ValueError):
        pass
    stop_at = clock() + MAX_READ_SECONDS
    result = {}

    def read():
        body = bytearray()
        try:
            for piece in response.iter_content(READ_CHUNK):
                body += piece
                if len(body) > MAX_BYTES or clock() > stop_at:
                    result["body"] = None
                    return
            result["body"] = bytes(body)
        except Exception as error:
            result["error"] = error

    reader = threading.Thread(target=read, name="logo-read", daemon=True)
    reader.start()
    reader.join(MAX_READ_SECONDS)
    if reader.is_alive():
        _close(response)
        return None
    if "error" in result:
        raise result["error"]
    return result.get("body")


_AUTO = object()  # IconClient(renderer=...) not given: use resvg_py when it is installed


class IconClient:
    """Downloads with 1 s between requests and polite retries. get/sleep/check/renderer are swapped for fakes in the
    tests. check(url) raises when an address is not http/https or does not lead to the public internet. renderer draws
    an SVG into a PNG (None = SVGs are skipped)."""

    def __init__(self, get=None, sleep=time.sleep, check=check_address, renderer=_AUTO):
        # A session that checks https certificates with Windows itself when truststore is there (bel-india.in).
        self.get = get or new_session().get
        self.sleep, self.check = sleep, check
        self.renderer = find_svg_renderer() if renderer is _AUTO else renderer
        self.requests = 0

    def _send(self, url, params, headers, ok_statuses, **options):
        """One request with polite retries: the response when its status is in ok_statuses, else None."""
        for attempt in range(MAX_TRIES):
            if self.requests:
                self.sleep(REQUEST_GAP_SECONDS)
            self.requests += 1
            response, retry = None, False
            try:
                response = self.get(url, params=params, headers=headers, timeout=TIMEOUT_SECONDS, **options)
                status = response.status_code
                if status in ok_statuses:
                    return response
                _close(response)
                problem = f"HTTP {status}"
                retry = status == 429 or status >= 500
            except (requests.exceptions.ConnectionError, requests.exceptions.Timeout) as error:
                problem, retry = type(error).__name__, True
            except Exception as error:  # anything else: this source simply has no icon for us
                problem = f"{type(error).__name__}: {error}"
            if not retry or attempt == MAX_TRIES - 1:
                log.debug("%s: %s", url[:200], problem)
                return None
            wait = _retry_wait(response, attempt)
            log.info("Site busy (%s); trying again in %.0f s", problem, wait)
            self.sleep(wait)
        return None

    def fetch(self, url, params=None):
        """From an icon service (a fixed, trusted address): the body of a 200 answer, or None."""
        response = self._send(url, params, HEADERS, {200})
        return None if response is None else response.content

    def fetch_safe(self, url, headers):
        """From an address found on a company's site: (final address, body) of a 200 answer, or None.
        Only http/https to public addresses (checked again after each redirect, at most MAX_REDIRECTS), at most
        MAX_BYTES read."""
        for _ in range(MAX_REDIRECTS + 1):
            try:
                self.check(url)
            except Exception as error:  # ValueError (not http/https, private address) or a failed name lookup
                log.debug("Not fetched: %s (%s)", url[:200], error)
                return None
            response = self._send(url, None, headers, REDIRECT_STATUSES | {200}, stream=True, allow_redirects=False)
            if response is None:
                return None
            try:
                if response.status_code in REDIRECT_STATUSES:
                    location = response.headers.get("Location")
                    if not location:
                        return None
                    url = urljoin(url, location.strip())
                    continue
                body = _read_capped(response)
                if body is None:
                    log.debug("Too big or too slow: %s", url[:200])
                    return None
                return url, body
            except Exception as error:  # a broken connection while reading
                log.debug("%s: %s", url[:200], type(error).__name__)
                return None
            finally:
                _close(response)
        log.debug("Too many redirects: %s", url[:200])
        return None


class Candidate(NamedTuple):
    """A picture address found on a home page: its declared size (0 = not said) and its kind (KIND_...)."""
    url: str
    side: int
    kind: str


def _image_source(values):
    """The address of an <img>: src, or a lazy-loading attribute when src is missing or an inline data: picture."""
    for name in ("src", "data-src", "data-lazy-src", "data-original"):
        value = values.get(name, "")
        if value and not value.lower().startswith("data:"):
            return value
    srcset = values.get("srcset") or values.get("data-srcset") or ""
    first = srcset.split(",")[0].split()[0] if srcset.strip() else ""
    return "" if first.lower().startswith("data:") else first


class _IconLinkParser(HTMLParser):
    """Collects <link rel="icon" / "apple-touch-icon" / "mask-icon"> tags, the first <base href>, the first og:image
    and <img> tags that look like the site's logo (noting whether they sit in <header>/<nav> and the link around them).
    Inline <svg> drawings are not looked at."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.links, self.masks, self.logos, self.base, self.og = [], [], [], None, None
        self.header_depth, self.anchor = 0, None

    def handle_starttag(self, tag, attrs):
        values = {name.lower(): (value or "").strip() for name, value in attrs if name}
        if tag == "base":
            if self.base is None and values.get("href"):
                self.base = values["href"]
        elif tag in ("header", "nav"):
            self.header_depth += 1
        elif tag == "a":
            self.anchor = values
        elif tag == "link":
            self._link(values)
        elif tag == "meta":
            name = (values.get("property") or values.get("name") or "").lower()
            if self.og is None and name in OG_PROPERTIES and values.get("content"):
                self.og = values["content"]
        elif tag == "img" and len(self.logos) < MAX_LOGO_SCAN:
            self._logo(values)

    def handle_endtag(self, tag):
        if tag in ("header", "nav"):
            self.header_depth = max(0, self.header_depth - 1)
        elif tag == "a":
            self.anchor = None

    def _link(self, values):
        rels, href = set(values.get("rel", "").lower().split()), values.get("href")
        if not href or len(self.links) + len(self.masks) >= MAX_ICON_LINKS:
            return
        if "mask-icon" in rels:
            self.masks.append(href)
        elif rels & ICON_RELS:
            self.links.append((rels, href, values.get("sizes", "").lower(), values.get("type", "").lower()))

    def _logo(self, values):
        src = _image_source(values)
        if not src:
            return
        if urlsplit(src).path.lower().endswith((".jpg", ".jpeg")):
            return  # a photo; logos are PNG, SVG, GIF or WebP
        declared = [int(v) for v in (values.get("width", ""), values.get("height", "")) if re.fullmatch(r"\d{1,5}", v)]
        if len(declared) == 2 and max(declared) < MIN_SIDE:
            return  # shown smaller than 32 px (e.g. 22x22 menu icons with class "nav-item-logo")
        anchor = self.anchor or {}
        alt = values.get("alt", "")
        if len(alt.split()) > LOGO_ALT_WORDS:
            alt = ""  # a long description ("Zenlabs logo inside our Pune office") is a photo, not a logo
        own = " ".join((src, alt, values.get("class", ""), values.get("id", ""))).lower()
        if any(word in own for word in LOGO_SKIP_WORDS):
            return
        # "logo" on the link around the picture counts only for a home link or one in <header>/<nav> (checked in
        # icon_candidates): menus put "logo" in the class of every item link.
        by_link = "logo" in f"{anchor.get('class', '')} {anchor.get('id', '')}".lower()
        if "logo" in own or by_link:
            self.logos.append((src, self.header_depth > 0, anchor.get("href", ""), "logo" in own))


# A home page path: "/", "/en", "/en-in/", "/index.html" ...
_HOME_PATH_RE = re.compile(r"^/?([a-z]{2}([-_][a-z]{2})?/?)?(index\.html?)?$", re.I)


def _same_site(host_a, host_b):
    def plain(host):
        host = (host or "").lower()
        return host[4:] if host.startswith("www.") else host
    return plain(host_a) == plain(host_b)


def _is_home_link(href, base, page_url):
    """True for a link (resolved against the page's base address) to the home page of the page's own site."""
    if not href:
        return False
    parts = urlsplit(urljoin(base, href))
    return _same_site(parts.hostname, urlsplit(page_url).hostname) and bool(_HOME_PATH_RE.match(parts.path))


def _declared_side(sizes):
    """The biggest side named in a sizes= value ("16x16 180x180" -> 180), 0 when there is none."""
    sides = [min(int(w), int(h)) for w, h in re.findall(r"(\d{1,4})x(\d{1,4})", sizes)]
    return max(sides, default=0)


def _is_svg(url, type_, sizes):
    return "svg" in type_ or "any" in sizes.split() or urlsplit(url).path.lower().endswith((".svg", ".svgz"))


def _web(url):
    return urlsplit(url).scheme in ("http", "https")


def _svg_path(url):
    return urlsplit(url).path.lower().endswith((".svg", ".svgz"))


def icon_candidates(html, page_url, svg=False):
    """Picture addresses named on a home page, as [Candidate], in the order they are tried: icons from <link> tags
    (biggest declared size first), the /apple-touch-icon.png guess, SVG icons (only with svg=True), header logos (at
    most 3, those in <header>/<nav> or a home link first), og:image, mask-icon (only with svg=True). Relative
    addresses are resolved against the page (or its <base href>); non-http(s) ones are left out, each address once.
    Without svg, addresses ending in .svg are left out too."""
    parser = _IconLinkParser()
    try:
        parser.feed(html)
        parser.close()
    except Exception as error:  # a badly broken page: use what was found up to there
        log.debug("Page not fully readable: %s", error)
    base = urljoin(page_url, parser.base) if parser.base else page_url
    found, svgs = {}, {}
    for rels, href, sizes, type_ in parser.links:
        url = urljoin(base, href)
        if not _web(url):
            continue
        side = _declared_side(sizes)
        if _is_svg(url, type_, sizes):
            svgs[url] = max(ANY_SIZE if "any" in sizes.split() else side, svgs.get(url, 0))
            continue
        if not side and rels & {"apple-touch-icon", "apple-touch-icon-precomposed"}:
            side = APPLE_TOUCH_SIZE
        found[url] = max(side, found.get(url, 0))
    # sorted() is stable: page order among equal sizes
    ordered = [Candidate(url, side, KIND_ICON) for url, side in sorted(found.items(), key=lambda item: -item[1])]
    guess = urljoin(page_url, "/apple-touch-icon.png")
    if guess not in found:
        ordered.append(Candidate(guess, 0, KIND_ICON))
    if svg:
        ordered += [Candidate(url, side, KIND_SVG) for url, side in sorted(svgs.items(), key=lambda item: -item[1])]
    logos = []
    for src, in_header, link, own_match in parser.logos:
        url = urljoin(base, src)
        if link and _web(urljoin(base, link)) and not _same_site(urlsplit(urljoin(base, link)).hostname,
                                                                 urlsplit(page_url).hostname):
            continue  # in a link to another site: a partner's, client's or sister company's logo
        preferred = in_header or _is_home_link(link, base, page_url)
        if not own_match and not preferred:
            continue  # only the link's class says "logo", and it is a menu item
        if _web(url) and (svg or not _svg_path(url)):
            logos.append((not preferred, url))  # False (= preferred) sorts first
    ordered += [Candidate(url, 0, KIND_LOGO) for _, url in sorted(logos, key=lambda item: item[0])[:MAX_LOGO_IMAGES]]
    if parser.og:
        url = urljoin(base, parser.og)
        if _web(url) and (svg or not _svg_path(url)):
            ordered.append(Candidate(url, 0, KIND_OG))
    if svg:
        ordered += [Candidate(url, 0, KIND_MASK) for url in (urljoin(base, href) for href in parser.masks)
                    if _web(url)]
    seen, unique = set(), []
    for candidate in ordered:
        if candidate.url not in seen:
            seen.add(candidate.url)
            unique.append(candidate)
    return unique


def _budget(candidates):
    """The candidates actually downloaded: at most MAX_LINK_ICONS plain icons (so the other kinds get a turn) and
    MAX_PAGE_ICONS in all, in the given order."""
    picked, icons = [], 0
    for candidate in candidates:
        if candidate.kind == KIND_ICON:
            if icons >= MAX_LINK_ICONS:
                continue
            icons += 1
        picked.append(candidate)
    return picked[:MAX_PAGE_ICONS]


def _page_source(candidate):
    kind = "" if candidate.kind == KIND_ICON else f" {candidate.kind}"
    return f"home page{kind} ({candidate.url[:150]})"


def homepage_icon(website, client):
    """The best icon or logo named on the company's own home page, or (None, reason)."""
    bases = [f"https://{website}/"]
    if not website.startswith("www."):
        bases.append(f"https://www.{website}/")
    page = None
    for base in bases:
        page = client.fetch_safe(base, PAGE_HEADERS)
        if page is not None:
            break
    if page is None:
        return None, "home page: not readable"
    page_url, body = page
    best, reasons = None, []
    candidates = icon_candidates(body.decode("utf-8", "replace"), page_url, svg=client.renderer is not None)
    # Only the site's address as Referer (what a browser sends to other sites), never the full page address.
    parts = urlsplit(page_url)
    headers = dict(SITE_ICON_HEADERS, Referer=f"{parts.scheme}://{parts.netloc}/")
    for candidate in _budget(candidates):
        answer = client.fetch_safe(candidate.url, headers)
        if answer is None:
            reasons.append("no file")
            continue
        icon, reason = usable_icon(answer[1], _page_source(candidate), candidate.kind, client.renderer)
        if icon is None:
            reasons.append(reason)
            continue
        if min(icon.width, icon.height) >= GOOD_SIDE:
            return icon, ""
        # Otherwise keep the one with the longest short side (a wide 200x40 logo is not better than a 48x48 icon).
        if best is None or (min(icon.width, icon.height), icon.width * icon.height) > \
                (min(best.width, best.height), best.width * best.height):
            best = icon
    if best:
        return best, ""
    return None, "home page: " + (", ".join(reasons) or "no icon named")


def find_icon(website, client):
    """The first usable icon for a domain (see the sources at the top of this file), or (None, reasons)."""
    reasons = []
    domains = [("", website)]
    if not website.startswith("www."):
        domains.append((" www", f"www.{website}"))
    for suffix, domain in domains:
        sources = (
            ("google" + suffix, GOOGLE_URL, {"domain": domain, "sz": "128"}),
            ("duckduckgo" + suffix, DUCKDUCKGO_URL.format(domain=domain), None),
        )
        for source, url, params in sources:
            data = client.fetch(url, params)
            if data is None:
                reasons.append(f"{source}: no icon")
                continue
            icon, reason = usable_icon(data, source)
            if icon:
                return icon, ""
            reasons.append(f"{source}: {reason}")
    icon, reason = homepage_icon(website, client)
    if icon:
        return icon, ""
    reasons.append(reason)
    return None, "; ".join(reasons)


def public_logo_url(supabase_url, path, version):
    """Public address of a file in the logo bucket. ?v= changes when the picture changes, so phones that cached the
    old picture load the new one."""
    return f"{supabase_url.rstrip('/')}/storage/v1/object/public/{LOGO_BUCKET}/{path}?v={version}"


def _mask(text, secret):
    return text.replace(secret, "***") if secret else text


def _pick_names(companies, names, redo):
    """Only the companies named (exact names, any case); a warning for each name not in the list."""
    wanted = {name.strip().lower() for name in names if name.strip()}
    picked = [company for company in companies if (company.get("name") or "").strip().lower() in wanted]
    for name in sorted(wanted - {(company.get("name") or "").strip().lower() for company in picked}):
        log.warning("No company named %r in the list (active, with a website%s)", name,
                    "" if redo else ", without a logo: add --all for companies that have one")
    return picked


def _inside(path, folder):
    """True when the (absolute) path lies inside folder (not the folder itself). Compares text only."""
    path, folder = os.path.normcase(os.path.abspath(path)), os.path.normcase(os.path.abspath(folder))
    try:
        return path != folder and os.path.commonpath([path, folder]) == folder
    except ValueError:  # another drive
        return False


def logo_file_path(text):
    """The resolved Path of a hand-picked logo file given relative to the project folder (or absolute), or ValueError
    when it is not an existing file inside downloads/logos. The text is checked BEFORE anything is looked up on disk,
    so a path outside the folder (absolute, or with ..) is never touched; after resolving links it is checked again."""
    text = (text or "").strip().strip('"')
    if not text:
        raise ValueError("no file given")
    joined = os.path.join(str(PROJECT_DIR), text)  # an absolute text replaces PROJECT_DIR
    if not _inside(joined, LOGO_FILES):
        raise ValueError(f"{text!r} is not inside downloads\\logos")
    real = Path(os.path.abspath(joined)).resolve()
    if not _inside(real, Path(LOGO_FILES).resolve()):
        raise ValueError(f"{text!r} leads outside downloads\\logos")
    if not real.is_file():
        raise ValueError(f"{text!r}: no such file in downloads\\logos")
    return real


def _file_label(path):
    try:
        return str(Path(path).relative_to(Path(PROJECT_DIR).resolve()))
    except ValueError:
        return Path(path).name


def icon_from_file(path, renderer):
    """An Icon from a hand-picked file (checked like a header logo: up to 4:1, white/empty refused), or
    (None, reason). An SVG goes through svg_problem and the renderer like a downloaded one."""
    try:
        with open(path, "rb") as file:
            data = file.read(MAX_BYTES + 1)
    except OSError as error:
        return None, f"file not readable ({type(error).__name__})"
    return usable_icon(data, f"file {_file_label(path)}", KIND_LOGO, renderer)


def _pick_files(companies, files):
    """[(company, path)] for the --file pairs [(name, path)], or None (logged) when a name is unknown or repeated."""
    by_name = {(company.get("name") or "").strip().lower(): company for company in companies}
    picked, seen = [], set()
    for name, path in files:
        key = name.strip().lower()
        if key not in by_name:
            log.error("--file: no company named %r (active, with a website); nothing done", name)
            return None
        if key in seen:
            log.error("--file: %r is given twice; nothing done", name)
            return None
        seen.add(key)
        picked.append((by_name[key], path))
    return picked


def fetch_logos(repo, supabase_url, redo=False, limit=None, client=None, secret=None, names=None, dry_run=False,
                files=None):
    """Fetches and stores the logos. Returns {companies, ok, no_logo, failed}, or None when the company list could
    not be read (or a --file name is unknown). Never raises because of one company. names = only these companies;
    dry_run = only report which picture would be saved (the company list is read, nothing is uploaded or changed; ok
    counts the finds); files = [(company name, Path from logo_file_path)]: ONLY these companies, each with its
    hand-picked file instead of the search, also when it already has a logo (the new one replaces it)."""
    client = client or IconClient()
    if client.renderer is None:
        log.info("SVG icons and logos are skipped: the SVG reader resvg_py is not installed (python -m pip install "
                 "--no-cache-dir --target downloads\\python_packages resvg_py)")
    try:
        companies = repo.get_logo_companies(redo=redo or bool(files))
    except Exception as error:
        log.error("Could not read the companies (%s). Is database/migration_step20_company_logos.sql applied?",
                  _mask(f"{type(error).__name__}: {error}", secret))
        return None
    if files:
        work = _pick_files(companies, files)
        if work is None:
            return None
    else:
        if names:
            companies = _pick_names(companies, names, redo)
        if limit is not None:
            companies = companies[:limit]
        work = [(company, None) for company in companies]
    summary = {"companies": len(work), "ok": 0, "no_logo": 0, "failed": 0}
    for company, file_path in work:
        name = company.get("name") or "?"
        website = (company.get("website") or "").strip().lower()
        if file_path is None and not DOMAIN_RE.match(website):
            log.warning("No logo for %s: website %r is not a plain domain like example.com", name, website)
            summary["no_logo"] += 1
            continue
        try:
            if file_path is None:
                icon, reason = find_icon(website, client)
            else:
                icon, reason = icon_from_file(file_path, client.renderer)
            if icon is None:
                where = website if file_path is None else f"file {_file_label(file_path)}"
                log.info("No logo for %s (%s): %s", name, where, reason)
                summary["no_logo"] += 1
                continue
            if dry_run:
                log.info("Would save the logo of %s (source: %s, %dx%d %s, sha256 %s)", name, icon.source,
                         icon.width, icon.height, icon.ext, icon.sha256[:12])
                summary["ok"] += 1
                continue
            path = f"{company['id']}.{icon.ext}"
            repo.upload_logo(path, icon.data, icon.content_type)
            repo.set_logo_url(company["id"], public_logo_url(supabase_url, path, icon.sha256[:12]))
            log.info("Logo saved for %s (source: %s, %dx%d %s, sha256 %s)", name, icon.source, icon.width,
                     icon.height, icon.ext, icon.sha256[:12])
            summary["ok"] += 1
        except Exception as error:  # one company's problem never stops the others
            log.error("Logo NOT saved for %s (%s)", name, _mask(f"{type(error).__name__}: {error}", secret))
            summary["failed"] += 1
            continue
        _remove_old_files(repo, company["id"], icon.ext, name, secret)
    return summary


def _remove_old_files(repo, company_id, kept_ext, name, secret):
    """Deletes the company's files with the other extensions (an older logo of another type). Only tidies the bucket:
    the app already uses the new address, so a failure here is a warning, not a failed company."""
    old = [f"{company_id}.{ext}" for ext in CONTENT_TYPES if ext != kept_ext]
    try:
        repo.remove_logos(old)
    except Exception as error:
        log.warning("Old logo files of %s not removed (%s)", name, _mask(f"{type(error).__name__}: {error}", secret))


def _positive_int(text):
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{text!r} is not a whole number")
    if value < 1:
        raise argparse.ArgumentTypeError("must be 1 or more")
    return value


def _name_list(text):
    names = [name.strip() for name in text.split(",") if name.strip()]
    if not names:
        raise argparse.ArgumentTypeError("give at least one company name")
    return names


def _file_pair(text):
    """'Name=path' from --file -> (name, resolved Path inside downloads/logos)."""
    name, sep, path = text.partition("=")
    if not sep or not name.strip():
        raise argparse.ArgumentTypeError(f"{text!r} is not NAME=PATH")
    try:
        return name.strip(), logo_file_path(path)
    except ValueError as error:
        raise argparse.ArgumentTypeError(str(error))


def main(argv=None):
    parser = argparse.ArgumentParser(description="Store each company's logo in Supabase Storage (once).")
    which = parser.add_mutually_exclusive_group()
    which.add_argument("--missing", action="store_true",
                       help="only companies without a logo (the default)")
    which.add_argument("--all", action="store_true", help="fetch again also for companies that have a logo")
    parser.add_argument("--limit", type=_positive_int, help="only the first N companies (by name)")
    parser.add_argument("--names", type=_name_list,
                        help='only these companies, comma-separated exact names (any case), e.g. "NTPC,AMD"')
    parser.add_argument("--dry-run", action="store_true",
                        help="only report which picture would be saved; upload and change nothing")
    parser.add_argument("--file", action="append", type=_file_pair, metavar='"NAME=PATH"',
                        help=r'use this hand-picked file (inside downloads\logos, path from the project folder) as '
                             r'the logo of this company, e.g. "AMD=downloads\logos\amd.svg"; may be given more than '
                             'once; only these companies are done, also when they have a logo')
    args = parser.parse_args(argv)
    if args.file and (args.names or args.limit or args.all or args.missing):
        parser.error("--file cannot go with --names, --limit, --all or --missing")
    # Redirected to a file, Windows Python writes cp1252 and crashes on letters like "ā".
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    url, key, _ = load_settings()
    summary = fetch_logos(create_repository(url, key), url, redo=args.all, limit=args.limit, secret=key,
                          names=args.names, dry_run=args.dry_run, files=args.file)
    if summary is None:
        print("Logos: nothing done (see the error above)")
        return 1
    if args.dry_run:
        print(f"Logos (dry run, nothing saved): {summary['ok']} found, {summary['no_logo']} without a usable logo, "
              f"{summary['failed']} failed (of {summary['companies']} companies)")
    else:
        print(f"Logos: {summary['ok']} saved, {summary['no_logo']} without a usable logo, {summary['failed']} failed "
              f"(of {summary['companies']} companies)")
    return 1 if summary["failed"] else 0


if __name__ == "__main__":
    sys.exit(main())

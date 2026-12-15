# Tests for fetch_logos.py (company logos into Supabase Storage) and the repository's logo methods, all offline:
# the icon services, the company home pages (and their address check), the database and Storage are fakes.
import io
import struct
import subprocess
import threading
import time
import unittest
import zlib
from pathlib import Path
from unittest.mock import patch

import requests

import fetch_logos
from fetch_logos import (DOMAIN_RE, IconClient, fetch_logos as run_fetch, find_icon, homepage_icon, icon_candidates,
                         image_info, public_logo_url, usable_icon)
from watcher.repository import LOGO_BUCKET, SupabaseRepository

BASE = "https://proj.supabase.co"
SVG_NS = 'xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink"'
SVG_WIDE = f'<svg {SVG_NS} width="400" height="100"><rect width="400" height="100" fill="#c00"/></svg>'.encode()
SVG_SQUARE = (f'<?xml version="1.0"?>\n<!DOCTYPE svg PUBLIC "-//W3C//DTD SVG 1.1//EN" '
              f'"http://www.w3.org/Graphics/SVG/1.1/DTD/svg11.dtd">\n<svg {SVG_NS} viewBox="0 0 10 10">'
              f'<defs><linearGradient id="g"><stop offset="0" stop-color="#036"/></linearGradient></defs>'
              f'<circle cx="5" cy="5" r="5" fill="url(#g)"/><use xlink:href="#g"/></svg>').encode()
# fetch_logos adds downloads/python_packages to the path; None when resvg_py is not installed there (tests skip).
RENDERER = fetch_logos.find_svg_renderer()


def _png_chunk(kind, data):
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)


def real_png(width, height, color, rows, depth=8, extra=b""):
    """A real PNG from already-packed rows (bytes per row, filter byte included)."""
    return (b"\x89PNG\r\n\x1a\n" + _png_chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, depth, color, 0, 0, 0))
            + extra + _png_chunk(b"IDAT", zlib.compress(b"".join(rows))) + _png_chunk(b"IEND", b""))


def rgba_png(width, height, pixel):
    """A real 8-bit RGBA PNG (filter 0) whose every pixel is the 4 bytes `pixel`."""
    return real_png(width, height, 6, [b"\x00" + pixel * width] * height)


def palette_png(width, height, rgb, alpha):
    """A real 1-bit palette PNG: left half colour 0 (fully transparent), right half colour 1 = rgb with alpha."""
    row = bytes((1 << (7 - x % 8)) if x >= width // 2 else 0 for x in range(width))
    packed = bytes(sum(row[i:i + 8]) for i in range(0, width, 8))
    extra = _png_chunk(b"PLTE", b"\x00\x00\x00" + rgb) + _png_chunk(b"tRNS", bytes((0, alpha)))
    return real_png(width, height, 3, [b"\x00" + packed] * height, depth=1, extra=extra)


def png(width, height, extra=b""):
    """A PNG header with the given size (enough for the size check; the pixels do not matter here)."""
    return (b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 13) + b"IHDR" + struct.pack(">II", width, height)
            + b"\x08\x06\x00\x00\x00" + b"\x00" * 4 + extra)


def ico(*images):
    """An ICO file holding the given (width, height, payload) images."""
    header = struct.pack("<HHH", 0, 1, len(images))
    offset = 6 + 16 * len(images)
    entries, payload = b"", b""
    for width, height, data in images:
        entries += struct.pack("<BBBBHHII", width % 256, height % 256, 0, 0, 1, 32, len(data), offset + len(payload))
        payload += data
    return header + entries + payload


def gif(width, height):
    return b"GIF89a" + struct.pack("<HH", width, height) + b"\x00" * 6


def jpeg(width, height):
    app0 = b"\xff\xe0" + struct.pack(">H", 16) + b"JFIF\x00" + b"\x00" * 9
    sof = b"\xff\xc0" + struct.pack(">HBHHB", 11, 8, height, width, 1) + b"\x01\x11\x00"
    return b"\xff\xd8" + app0 + sof + b"\xff\xd9"


def webp_vp8x(width, height):
    body = b"VP8X" + struct.pack("<I", 10) + b"\x00" * 4 + (width - 1).to_bytes(3, "little") \
        + (height - 1).to_bytes(3, "little")
    return b"RIFF" + struct.pack("<I", len(body) + 4) + b"WEBP" + body


class FakeResponse:
    def __init__(self, status=200, content=b"", headers=None):
        self.status_code, self.content, self.headers = status, content, headers or {}
        self.closed = False

    def iter_content(self, size):
        for at in range(0, len(self.content), size):
            yield self.content[at:at + size]

    def close(self):
        self.closed = True


class FakeGet:
    """Answers each request from a list (an Exception in the list is raised) and records the calls. When the list
    is used up, every further request gets 404."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.calls, self.options = [], []

    def __call__(self, url, params=None, headers=None, timeout=None, **options):
        self.calls.append((url, params))
        self.options.append(options)
        answer = self.answers.pop(0) if self.answers else FakeResponse(404)
        if isinstance(answer, Exception):
            raise answer
        return answer


class SiteGet:
    """Answers by address (a dict url -> FakeResponse), 404 for anything else; records the addresses."""

    def __init__(self, pages):
        self.pages, self.calls, self.headers = pages, [], []

    def __call__(self, url, params=None, headers=None, timeout=None, **options):
        self.calls.append(url)
        self.headers.append(headers)
        return self.pages.get(url, FakeResponse(404))


def refuse_private(url):
    """Stand-in for check_address without name lookups: refuses non-web links and private/local hosts."""
    parts = fetch_logos.urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("not a web link")
    if parts.hostname in ("localhost", "127.0.0.1", "10.0.0.5", "192.168.1.1"):
        raise ValueError("not a public address")


class FakeLogoRepo:
    def __init__(self, companies, upload_error=None, read_error=None, remove_error=None):
        self.companies, self.upload_error, self.read_error = companies, upload_error, read_error
        self.remove_error = remove_error
        self.uploads, self.urls, self.redo, self.removed = [], {}, None, []

    def get_logo_companies(self, redo=False):
        self.redo = redo
        if self.read_error:
            raise self.read_error
        return list(self.companies)

    def upload_logo(self, path, data, content_type):
        if self.upload_error:
            raise self.upload_error
        self.uploads.append((path, data, content_type))

    def set_logo_url(self, company_id, logo_url):
        self.urls[company_id] = logo_url

    def remove_logos(self, paths):
        self.removed.append(list(paths))
        if self.remove_error:
            raise self.remove_error


def client_with(*answers, renderer=None):
    get, sleeps = FakeGet(*answers), []
    return IconClient(get=get, sleep=sleeps.append, check=refuse_private, renderer=renderer), get, sleeps


def site_client(pages, renderer=None):
    """renderer=None: like a PC without resvg_py (SVGs skipped), unless a test gives a fake or the real one."""
    get, sleeps = SiteGet(pages), []
    return IconClient(get=get, sleep=sleeps.append, check=refuse_private, renderer=renderer), get, sleeps


class ImageInfoTests(unittest.TestCase):
    def test_reads_the_size_of_each_picture_type(self):
        self.assertEqual(image_info(png(128, 96)), ("png", 128, 96))
        self.assertEqual(image_info(gif(48, 40)), ("gif", 48, 40))
        self.assertEqual(image_info(jpeg(200, 100)), ("jpg", 200, 100))
        self.assertEqual(image_info(webp_vp8x(64, 64)), ("webp", 64, 64))
        self.assertEqual(image_info(ico((16, 16, b"x" * 40), (48, 48, b"y" * 80))), ("ico", 48, 48))
        self.assertEqual(image_info(ico((0, 0, b"z" * 50))), ("ico", 256, 256))  # 0 means 256 px

    def test_anything_else_is_not_a_picture(self):
        for data in (b"", b"<html>no icon</html>", b"<svg xmlns='http://www.w3.org/2000/svg'/>", None, "text",
                     b"\x00\x00\x01\x00\x05\x00", b"\xff\xd8\xff"):
            self.assertIsNone(image_info(data), data)


class UsableIconTests(unittest.TestCase):
    def test_a_big_png_is_used_as_it_is(self):
        icon, reason = usable_icon(png(128, 128), "google")
        self.assertEqual((icon.ext, icon.content_type, icon.width, reason), ("png", "image/png", 128, ""))

    def test_the_png_inside_an_ico_is_taken(self):
        inner = png(64, 64, b"pixels")
        icon, _ = usable_icon(ico((16, 16, b"b" * 40), (64, 64, inner)), "duckduckgo")
        self.assertEqual((icon.ext, icon.width, icon.data), ("png", 64, inner))

    def test_an_ico_without_png_inside_is_stored_as_ico(self):
        icon, _ = usable_icon(ico((32, 32, b"bmp" * 30)), "duckduckgo")
        self.assertEqual((icon.ext, icon.content_type), ("ico", "image/x-icon"))

    def test_small_odd_and_huge_pictures_are_refused(self):
        self.assertIn("too small", usable_icon(png(16, 16), "google")[1])
        self.assertIn("too small", usable_icon(png(128, 20), "google")[1])
        self.assertIn("not a PNG", usable_icon(b"<html></html>", "google")[1])
        self.assertIn("empty", usable_icon(b"", "google")[1])
        self.assertIn("too big", usable_icon(png(128, 128, b"\x00" * fetch_logos.MAX_BYTES), "google")[1])

    def test_a_known_generic_picture_is_refused(self):
        data = png(64, 64, b"globe")
        icon, _ = usable_icon(data, "google")
        with patch.object(fetch_logos, "KNOWN_DEFAULT_ICON_SHA256", frozenset({icon.sha256})):
            self.assertIn("generic", usable_icon(data, "google")[1])

    def test_shape_rules_per_kind(self):
        self.assertIsNotNone(usable_icon(png(300, 40), "x")[0])  # icons: any shape, short side >= 32
        self.assertIsNotNone(usable_icon(png(400, 100), "x", "header logo")[0])  # 4:1 is fine for a header logo
        self.assertIn("too wide (500x100)", usable_icon(png(500, 100), "x", "header logo")[1])
        self.assertIn("too small (400x30)", usable_icon(png(400, 30), "x", "header logo")[1])  # short side
        self.assertIn("too big for a header logo (2084x2084)", usable_icon(png(2084, 2084), "x", "header logo")[1])
        self.assertIsNotNone(usable_icon(png(2084, 2084), "x")[0])  # only header logos have this limit
        self.assertIn("not square enough (1200x630", usable_icon(jpeg(1200, 630), "x", "og:image")[1])
        self.assertIsNotNone(usable_icon(jpeg(600, 600), "x", "og:image")[0])
        self.assertIsNotNone(usable_icon(png(300, 400), "x", "og:image")[0])

    def test_empty_and_white_header_logos_are_refused(self):
        self.assertIn("empty", usable_icon(rgba_png(120, 40, b"\x00\x00\x00\x00"), "x", "header logo")[1])
        self.assertIn("white picture", usable_icon(rgba_png(120, 40, b"\xff\xff\xff\xff"), "x", "header logo")[1])
        self.assertIsNotNone(usable_icon(rgba_png(120, 40, b"\x00\x33\x66\xff"), "x", "header logo")[0])
        # every PNG is checked: a white icon from Google is invisible on the white tile too
        self.assertIn("white picture", usable_icon(rgba_png(40, 40, b"\xff\xff\xff\xff"), "google")[1])
        # a white palette logo with transparency (like Tata Steel's tata_logo.png), and a coloured one
        self.assertIn("white picture", usable_icon(palette_png(64, 48, b"\xff\xff\xff", 255), "x", "header logo")[1])
        self.assertIsNotNone(usable_icon(palette_png(64, 48, b"\x00\x50\x9e", 255), "x", "header logo")[0])

    def test_a_white_logo_with_a_small_coloured_mark_is_refused(self):
        # transparent background, visible pixels 90 % white (like Tata Steel's tata-steel-logo.png)
        clear, white, red = b"\x00\x00\x00\x00", b"\xff\xff\xff\xff", b"\xe0\x10\x10\xff"
        rows = [b"\x00" + (clear * 100 if y < 5 else white * 90 + red * 10) for y in range(40)]
        self.assertIn("white picture", usable_icon(real_png(100, 40, 6, rows), "x", "header logo")[1])
        rows = [b"\x00" + (clear * 100 if y < 5 else white * 70 + red * 30) for y in range(40)]
        self.assertIsNotNone(usable_icon(real_png(100, 40, 6, rows), "x", "header logo")[0])  # 70 % white is fine

    def test_a_coloured_logo_on_a_white_background_passes(self):
        # opaque RGB, 96% white with a dark bar: the white background is not "a white logo"
        white, dark = b"\xff\xff\xff", b"\x10\x20\x80"
        rows = [b"\x00" + (dark * 64 if y < 2 else white * 64) for y in range(50)]
        self.assertIsNotNone(usable_icon(real_png(64, 50, 2, rows), "x", "header logo")[0])


class SvgTests(unittest.TestCase):
    def test_looks_like_svg(self):
        self.assertTrue(fetch_logos.looks_like_svg(SVG_SQUARE))
        self.assertTrue(fetch_logos.looks_like_svg(b"\xef\xbb\xbf  <svg/>"))
        for data in (b"<!doctype html><html><svg></svg></html>", b"GIF89a<svg", b"", png(10, 10)):
            self.assertFalse(fetch_logos.looks_like_svg(data), data)

    def test_unsafe_svgs_are_refused(self):
        problem = fetch_logos.svg_problem
        cases = {
            "<svg><script>alert(1)</script></svg>": "has a script",
            "<svg><SCRIPT href='x.js'/></svg>": "has a script",
            "<svg><foreignObject><div/></foreignObject></svg>": "has a foreignObject",
            '<!DOCTYPE svg [<!ENTITY a "x">]><svg/>': "defines XML entities",
            "<svg><style>@import url(https://x.com/a.css);</style></svg>": "imports a style sheet",
            '<svg><image href="https://evil.com/a.png"/></svg>': "links to another file",
            '<svg><image xlink:href="file:///C:/Users/a.png"/></svg>': "links to another file",
            '<svg><image xlink:href="C:/Users/me/secret.png"/></svg>': "links to another file",
            "<svg><image x:href = 'secret.png'/></svg>": "links to another file",
            '<svg><image href="data:image/svg+xml;base64,PHN2Zz4="/></svg>': "links to another file",
            '<svg><image href="&#102;ile:///x"/></svg>': "links to another file",
            '<svg><rect style="fill:url(https://x.com/p.svg#a)"/></svg>': "links to another file",
            '<?xml-stylesheet href="s.css"?><svg/>': "links to another file",
        }
        for text, reason in cases.items():
            self.assertEqual(problem(text), reason, text)

    def test_an_embedded_picture_over_100_kb_is_refused(self):
        limit = fetch_logos.MAX_SVG_DATA_BYTES
        head = "data:image/png;base64,"
        ok = f'<svg><image href="{head}{"A" * (limit - len(head))}"/></svg>'
        big = f'<svg><image href="{head}{"A" * (limit - len(head) + 1)}"/></svg>'
        self.assertEqual(fetch_logos.svg_problem(ok), "")
        self.assertEqual(fetch_logos.svg_problem(big), "embedded picture too big (over 100 KB)")

    def test_safe_svgs_pass(self):
        self.assertEqual(fetch_logos.svg_problem(SVG_SQUARE.decode()), "")
        self.assertEqual(fetch_logos.svg_problem(
            '<svg><image href=" data:image/png;base64,iVBOR"/><rect fill="url( \'#g\' )"/>'
            '<a data-href="https://x.com"/></svg>'), "")

    def test_an_unsafe_svg_is_never_given_to_the_renderer(self):
        svg = f'<svg {SVG_NS} width="8" height="8"><image width="8" height="8" xlink:href="C:/x.png"/></svg>'
        icon, reason = usable_icon(svg.encode(), "x", renderer=lambda text: self.fail("must not be drawn"))
        self.assertEqual((icon, reason), (None, "SVG refused: links to another file"))

    def test_renderer_errors_and_time_limit(self):
        def run(result):
            def fake(*args, **kwargs):
                if isinstance(result, Exception):
                    raise result
                return result
            with patch.object(fetch_logos.subprocess, "run", fake):
                return fetch_logos.render_svg("<svg/>")

        self.assertEqual(run(subprocess.TimeoutExpired("python", 10)), (None, "SVG took over 10 s to draw"))
        self.assertEqual(run(subprocess.CompletedProcess([], 3, b"", b"")),
                         (None, "SVG reader resvg_py not installed"))
        self.assertEqual(run(subprocess.CompletedProcess([], 2, b"", b"ValueError: bad")),
                         (None, "SVG not drawable (ValueError: bad)"))
        self.assertEqual(run(subprocess.CompletedProcess([], 0, b"junk", b"")), (None, "SVG reader gave no PNG"))
        self.assertEqual(run(OSError("no python")), (None, "SVG reader could not start (OSError)"))

    def test_the_renderer_runs_isolated_with_a_time_limit(self):
        seen = {}

        def fake(command, **kwargs):
            seen.update(command=command, **kwargs)
            return subprocess.CompletedProcess(command, 0, png(256, 256), b"")

        with patch.object(fetch_logos.subprocess, "run", fake):
            self.assertEqual(fetch_logos.render_svg("<svg>ā</svg>"), (png(256, 256), ""))
        self.assertEqual(seen["command"][1], "-I")
        self.assertTrue(seen["command"][2].endswith("svg_render.py"))
        self.assertEqual((seen["timeout"], seen["input"]), (fetch_logos.SVG_SECONDS, "<svg>ā</svg>".encode()))

    def test_missing_library_means_no_renderer(self):
        with patch.object(fetch_logos.importlib.util, "find_spec", return_value=None):
            self.assertIsNone(fetch_logos.find_svg_renderer())
            self.assertIsNone(IconClient(get=FakeGet(), renderer=fetch_logos._AUTO).renderer)

    def test_png_visibility_reads_real_pngs_only(self):
        self.assertEqual(fetch_logos.png_visibility(rgba_png(4, 2, b"\xff\xff\xff\x80")), (8, 8, 8))
        self.assertEqual(fetch_logos.png_visibility(rgba_png(4, 2, b"\x10\x10\x10\x10")), (0, 0, 8))
        self.assertIsNone(fetch_logos.png_visibility(png(64, 64)))  # no pixel data
        self.assertIsNone(fetch_logos.png_visibility(gif(64, 64)))
        # palette with tRNS: half the pixels transparent, the other half visible white
        self.assertEqual(fetch_logos.png_visibility(palette_png(16, 2, b"\xff\xff\xff", 200)), (16, 16, 32))
        # 8-bit grey + alpha, and 8-bit grey (opaque); the Sub filter (1) on RGB
        self.assertEqual(fetch_logos.png_visibility(real_png(2, 1, 4, [b"\x00\xff\xff\x00\x00"])), (1, 1, 2))
        self.assertEqual(fetch_logos.png_visibility(real_png(3, 1, 0, [b"\x00\x00\x80\xff"])), (3, 1, 3))
        sub = b"\x01" + b"\x10\x10\x10" + b"\xef\xef\xef"  # second pixel = 0x10 + 0xef = 0xff (white)
        self.assertEqual(fetch_logos.png_visibility(real_png(2, 1, 2, [sub])), (2, 1, 2))
        interlaced = rgba_png(4, 4, b"\x00\x00\x00\xff")
        interlaced = interlaced[:28] + b"\x01" + interlaced[29:]  # interlace byte set (CRC not checked)
        self.assertIsNone(fetch_logos.png_visibility(interlaced))


@unittest.skipIf(RENDERER is None, "resvg_py is not installed in downloads/python_packages")
class RealSvgRendererTests(unittest.TestCase):
    """With the real resvg_py (installed on King's PC in downloads/python_packages)."""

    def test_a_wide_svg_becomes_a_256_px_png(self):
        icon, reason = usable_icon(SVG_WIDE, "home page header logo (x)", "header logo", RENDERER)
        self.assertEqual(reason, "")
        self.assertEqual((icon.ext, icon.content_type, icon.width, icon.height), ("png", "image/png", 256, 64))
        self.assertTrue(icon.data.startswith(fetch_logos.PNG_SIGNATURE))
        self.assertTrue(icon.source.endswith("[SVG]"))
        visible, _, total = fetch_logos.png_visibility(icon.data)
        self.assertEqual(visible, total)  # the red bar fills it all

    def test_a_tall_and_a_square_svg(self):
        tall = f'<svg {SVG_NS} viewBox="0 0 10 40"><rect width="10" height="40" fill="navy"/></svg>'.encode()
        icon, _ = usable_icon(tall, "x", renderer=RENDERER)
        self.assertEqual((icon.width, icon.height), (64, 256))
        icon, _ = usable_icon(SVG_SQUARE, "x", renderer=RENDERER)
        self.assertEqual((icon.width, icon.height), (256, 256))
        visible, _, total = fetch_logos.png_visibility(icon.data)
        self.assertTrue(0 < visible < total)  # a circle: transparent corners

    def test_empty_white_and_broken_svgs_are_refused(self):
        empty = f'<svg {SVG_NS} width="50" height="50"></svg>'.encode()
        white = f'<svg {SVG_NS} width="50" height="50"><rect width="50" height="50" fill="#fff"/></svg>'.encode()
        broken = f'<svg {SVG_NS} width="0" height="0"><rect/></svg>'.encode()
        self.assertIn("empty", usable_icon(empty, "x", renderer=RENDERER)[1])
        self.assertIn("white picture", usable_icon(white, "x", renderer=RENDERER)[1])
        self.assertIn("SVG not drawable", usable_icon(broken, "x", renderer=RENDERER)[1])


class FindIconTests(unittest.TestCase):
    def test_google_first_with_the_domain_as_a_parameter(self):
        client, get, sleeps = client_with(FakeResponse(200, png(128, 128)))
        icon, _ = find_icon("bosch.com", client)
        self.assertEqual(icon.source, "google")
        self.assertEqual(get.calls, [(fetch_logos.GOOGLE_URL, {"domain": "bosch.com", "sz": "128"})])
        self.assertEqual(sleeps, [])  # no wait before the very first request

    def test_falls_back_to_duckduckgo_one_second_later(self):
        client, get, sleeps = client_with(FakeResponse(404, png(16, 16)), FakeResponse(200, png(64, 64)))
        icon, _ = find_icon("msd.com", client)
        self.assertEqual(icon.source, "duckduckgo")
        self.assertEqual(get.calls[1][0], "https://icons.duckduckgo.com/ip3/msd.com.ico")
        self.assertEqual(sleeps, [1])

    def test_no_usable_icon_anywhere(self):
        client, get, _ = client_with(FakeResponse(200, png(16, 16)), FakeResponse(404))
        icon, reason = find_icon("tiny.in", client)
        self.assertIsNone(icon)
        self.assertEqual(reason, "google: too small (16x16); duckduckgo: no icon; google www: no icon; "
                                 "duckduckgo www: no icon; home page: not readable")
        self.assertEqual([url for url, _ in get.calls[4:]], ["https://tiny.in/", "https://www.tiny.in/"])

    def test_the_www_name_is_asked_after_the_plain_one(self):
        client, get, _ = client_with(FakeResponse(404), FakeResponse(200, png(16, 16)), FakeResponse(404),
                                     FakeResponse(200, png(64, 64)))
        icon, _ = find_icon("cisco.com", client)
        self.assertEqual(icon.source, "duckduckgo www")
        self.assertEqual(get.calls[2], (fetch_logos.GOOGLE_URL, {"domain": "www.cisco.com", "sz": "128"}))
        self.assertEqual(get.calls[3][0], "https://icons.duckduckgo.com/ip3/www.cisco.com.ico")

    def test_a_www_website_is_not_asked_twice(self):
        client, get, _ = client_with()
        find_icon("www.jobs.abbott", client)
        self.assertEqual(len(get.calls), 3)  # Google, DuckDuckGo, the home page
        self.assertNotIn("www.www.", str(get.calls))

    def test_busy_service_is_tried_again_politely(self):
        client, get, sleeps = client_with(FakeResponse(429, headers={"Retry-After": "3"}),
                                          requests.exceptions.ConnectionError("down"),
                                          FakeResponse(200, png(128, 128)))
        icon, _ = find_icon("bosch.com", client)
        self.assertEqual(icon.source, "google")
        self.assertEqual(len(get.calls), 3)
        self.assertEqual(sleeps, [3, 1, 5, 1])  # Retry-After, gap, second wait, gap

    def test_retry_after_is_capped_and_retries_end(self):
        client, get, sleeps = client_with(*[FakeResponse(503, headers={"Retry-After": "9999"})] * 3,
                                          FakeResponse(404))
        icon, _ = find_icon("bosch.com", client)
        self.assertIsNone(icon)
        # 3 tries at Google, then DuckDuckGo once, the two for www.bosch.com, the two home pages
        self.assertEqual(len(get.calls), 8)
        self.assertIn(fetch_logos.MAX_RETRY_AFTER, sleeps)
        self.assertNotIn(9999, sleeps)

    def test_an_unexpected_error_is_not_retried(self):
        client, get, _ = client_with(ValueError("odd"), FakeResponse(200, png(40, 40)))
        icon, _ = find_icon("bosch.com", client)
        self.assertEqual((icon.source, len(get.calls)), ("duckduckgo", 2))


PAGE = """<!doctype html><html><head>
<link rel="stylesheet" href="/site.css">
<link rel="shortcut icon" href="/favicon.ico">
<link rel="icon" type="image/svg+xml" href="/logo.svg">
<link rel="icon" sizes="any" href="/logo-any.png">
<link rel="mask-icon" href="/mask.svg" color="#000">
<link rel="icon" type="image/png" sizes="32x32" href="img/icon-32.png">
<link rel="icon" type="image/png" sizes="16x16 192x192" href="img/icon-192.png">
<link rel="apple-touch-icon" href="//cdn.example.com/apple.png">
<link rel="icon" href="data:image/png;base64,AAAA">
<link rel="icon" href="javascript:alert(1)">
<link rel="icon" href="http://127.0.0.1/local.png">
</head><body><link rel="icon" href="/IN-BODY.png"></body></html>"""


class IconCandidatesTests(unittest.TestCase):
    def test_relative_addresses_resolved_biggest_first_svg_skipped(self):
        found = icon_candidates(PAGE, "https://www.example.com/en/home")
        self.assertEqual(found, [
            ("https://www.example.com/en/img/icon-192.png", 192, "icon"),
            ("https://cdn.example.com/apple.png", 180, "icon"),  # apple-touch-icon without sizes = 180
            ("https://www.example.com/en/img/icon-32.png", 32, "icon"),
            ("https://www.example.com/favicon.ico", 0, "icon"),
            ("http://127.0.0.1/local.png", 0, "icon"),  # listed, but refused when fetched (see the home page tests)
            ("https://www.example.com/IN-BODY.png", 0, "icon"),
            ("https://www.example.com/apple-touch-icon.png", 0, "icon"),  # the guess, always last of the icons
        ])

    def test_with_svg_support_svg_icons_then_mask_icon_last(self):
        found = icon_candidates(PAGE, "https://www.example.com/en/home", svg=True)
        self.assertEqual(found[7:], [
            ("https://www.example.com/logo-any.png", fetch_logos.ANY_SIZE, "svg icon"),  # sizes="any" = big
            ("https://www.example.com/logo.svg", 0, "svg icon"),
            ("https://www.example.com/mask.svg", 0, "mask-icon"),  # lowest priority
        ])

    def test_base_href_and_no_double_guess(self):
        html = '<base href="https://static.example.com/assets/"><link rel="apple-touch-icon" href="/apple-touch-icon.png">'
        self.assertEqual(icon_candidates(html, "https://example.com/"), [
            ("https://static.example.com/apple-touch-icon.png", 180, "icon"),
            ("https://example.com/apple-touch-icon.png", 0, "icon"),
        ])
        html = '<link rel="apple-touch-icon" sizes="152x152" href="/apple-touch-icon.png">'
        self.assertEqual(icon_candidates(html, "https://example.com/"),
                         [("https://example.com/apple-touch-icon.png", 152, "icon")])

    def test_a_page_without_icons_or_broken_html_gives_only_the_guess(self):
        for html in ("", "not html at all", "<link rel=icon href=", "<<<>>><link", "\x00\xff"):
            for svg in (False, True):
                self.assertEqual(icon_candidates(html, "https://example.com/a", svg=svg),
                                 [("https://example.com/apple-touch-icon.png", 0, "icon")], html)

    def test_header_logos_first_three_header_and_home_link_preferred(self):
        html = """<html><head><meta property="og:image" content="/og.png"></head><body>
        <img src="/promo/hero.jpg" alt="Our people">
        <div><img src="/brands/sub-logo-1.png"></div>
        <div><img class="site-logo" src="data:image/gif;base64,R0lGOD" data-src="/lazy-logo.png"></div>
        <a href="https://www.example.com/en-in/" class="brand"><img src="img/brand.png" alt="Example logo"></a>
        <header><nav><a href="/about"><img id="logo" src="../top-logo.png"></a></nav></header>
        <img src="/footer-logo.svg">
        <a class="logo-link" href="/x"><img src="/plain.png"></a>
        </body></html>"""
        found = icon_candidates(html, "https://example.com/en/home")
        self.assertEqual([c for c in found if c.kind == "header logo"], [
            ("https://example.com/en/img/brand.png", 0, "header logo"),  # in a link to the home page
            ("https://example.com/top-logo.png", 0, "header logo"),  # inside <header>/<nav>
            ("https://example.com/brands/sub-logo-1.png", 0, "header logo"),  # then document order
        ])
        self.assertEqual(found[-1], ("https://example.com/og.png", 0, "og:image"))
        self.assertNotIn("hero", str(found))
        # with svg support the .svg logo is allowed too, but the first 3 are still the same
        logos = [c.url for c in icon_candidates(html, "https://example.com/en/home", svg=True) if c.kind == "header logo"]
        self.assertEqual(len(logos), 3)

    def test_lazy_logo_and_logo_class_on_the_link(self):
        html = ('<img class="site-logo" src="data:image/gif;base64,R0lGOD" data-src="/lazy-logo.png">'
                '<a class="cmp-logo-item" href="/ai/chips.html"><img src="/icon/ai-chip-black.png"></a>'
                '<header><img class="nav-item-logo" src="/icon/menu.svg" width="22" height="22"></header>'
                '<a class="logo-link" href="/"><img src="/plain.png"></a>'
                '<img alt="logo" srcset="/s-1x.png 1x, /s-2x.png 2x">')
        found = icon_candidates(html, "https://example.com/")
        # the link class counts only for the home link (first: preferred); the menu item link is left out
        self.assertEqual([c.url for c in found if c.kind == "header logo"],
                         ["https://example.com/plain.png", "https://example.com/lazy-logo.png",
                          "https://example.com/s-1x.png"])

    def test_social_partner_background_and_white_pictures_are_not_logos(self):
        html = ('<img src="/media/facebook_logo.png"><img src="/logos/partners/aws-logo.png">'
                '<img src="/img/homepage-logo-wall-background.jpg"><img alt="LinkedIn logo" src="/a.png">'
                '<img class="logo logo--white" src="/b.png"><img src="/logos/customer/x-logo.svg">'
                '<img src="/img/company-logo.png">')
        found = icon_candidates(html, "https://example.com/", svg=True)
        self.assertEqual([c.url for c in found if c.kind == "header logo"], ["https://example.com/img/company-logo.png"])

    def test_other_site_links_long_alt_texts_and_photos_are_not_logos(self):
        html = ('<a href="https://foolproof.co.uk/"><img src="/foolproof-logo.png"></a>'
                '<a href="https://ansys.synopsys.com"><img src="/ansys-part-of-synopsys-logo.svg"></a>'
                '<img alt="Zenlabs innovation hub logo inside modern Zensar workspace" src="/zenlabs.webp">'
                '<img src="/img/team-logo-photo.JPG"><img alt="Zensar logo" src="/z.webp">'
                '<a href="https://www.synopsys.com/"><img src="/footer-logo.png"></a>')
        found = icon_candidates(html, "https://synopsys.com/", svg=True)
        self.assertEqual([c.url for c in found if c.kind == "header logo"],
                         ["https://synopsys.com/footer-logo.png", "https://synopsys.com/z.webp"])

    def test_svg_logo_and_og_left_out_without_svg_support(self):
        html = '<meta property="og:image" content="/og.svg"><header><img src="/logo.svg"></header>'
        self.assertEqual([c.kind for c in icon_candidates(html, "https://example.com/")], ["icon"])
        self.assertEqual([c.kind for c in icon_candidates(html, "https://example.com/", svg=True)],
                         ["icon", "header logo", "og:image"])

    def test_budget_keeps_room_for_the_new_kinds(self):
        icons = [fetch_logos.Candidate(f"https://a.com/{i}.png", 0, "icon") for i in range(7)]
        others = [fetch_logos.Candidate(f"https://a.com/l{i}.png", 0, "header logo") for i in range(5)]
        picked = fetch_logos._budget(icons + others)
        self.assertEqual([c.kind for c in picked], ["icon"] * 5 + ["header logo"] * 3)


class HomePageTests(unittest.TestCase):
    def test_the_biggest_home_page_icon_wins_after_a_redirect(self):
        client, get, _ = site_client({
            "https://bel-india.in/": FakeResponse(301, headers={"Location": "https://www.bel-india.in/en/home"}),
            "https://www.bel-india.in/en/home": FakeResponse(200, PAGE.encode()),
            "https://www.bel-india.in/en/img/icon-192.png": FakeResponse(200, png(192, 192)),
        })
        icon, reason = find_icon("bel-india.in", client)
        self.assertEqual((icon.width, icon.ext, reason), (192, "png", ""))
        self.assertEqual(icon.source, "home page (https://www.bel-india.in/en/img/icon-192.png)")
        self.assertFalse(any(url.endswith(".svg") for url in get.calls))
        self.assertEqual(get.calls[-1], "https://www.bel-india.in/en/img/icon-192.png")  # nothing after the winner
        self.assertNotIn("https://www.bel-india.in/", get.calls)  # the plain one was readable

    def test_a_small_icon_is_kept_when_nothing_bigger_works(self):
        client, get, _ = site_client({
            "https://ecil.co.in/": FakeResponse(200, PAGE.encode()),
            "https://ecil.co.in/img/icon-192.png": FakeResponse(200, b"<html>not found</html>"),
            "https://ecil.co.in/img/icon-32.png": FakeResponse(200, png(40, 40)),
            "https://ecil.co.in/favicon.ico": FakeResponse(200, ico((16, 16, b"x" * 40))),
        })
        icon, _ = homepage_icon("ecil.co.in", client)
        self.assertEqual((icon.width, icon.source), (40, "home page (https://ecil.co.in/img/icon-32.png)"))
        # only the first MAX_PAGE_ICONS (5) candidates; the 5th (127.0.0.1) is refused without a request
        self.assertEqual(get.calls, ["https://ecil.co.in/", "https://ecil.co.in/img/icon-192.png",
                                     "https://cdn.example.com/apple.png", "https://ecil.co.in/img/icon-32.png",
                                     "https://ecil.co.in/favicon.ico"])

    def test_private_and_non_web_addresses_are_never_requested(self):
        html = ('<link rel="icon" sizes="512x512" href="http://127.0.0.1/a.png">'
                '<link rel="icon" sizes="256x256" href="http://192.168.1.1/b.png">'
                '<link rel="icon" sizes="128x128" href="ftp://example.com/c.png">'
                '<link rel="icon" sizes="96x96" href="/redirect.png">')
        client, get, _ = site_client({
            "https://drdo.gov.in/": FakeResponse(200, html.encode()),
            "https://drdo.gov.in/redirect.png": FakeResponse(302, headers={"Location": "http://localhost/x.png"}),
            "https://drdo.gov.in/apple-touch-icon.png": FakeResponse(302, headers={"Location": "file:///etc/passwd"}),
        })
        icon, reason = homepage_icon("drdo.gov.in", client)
        self.assertIsNone(icon)
        self.assertEqual(get.calls, ["https://drdo.gov.in/", "https://drdo.gov.in/redirect.png",
                                     "https://drdo.gov.in/apple-touch-icon.png"])
        self.assertIn("home page: no file", reason)

    def test_the_www_page_is_tried_when_the_plain_one_cannot_be_read(self):
        client, get, _ = site_client({
            "https://www.sail.co.in/": FakeResponse(200, b'<link rel="icon" sizes="64x64" href="/i.png">'),
            "https://www.sail.co.in/i.png": FakeResponse(200, png(64, 64)),
        })
        icon, _ = homepage_icon("sail.co.in", client)
        self.assertEqual(icon.width, 64)
        self.assertEqual(get.calls[:2], ["https://sail.co.in/", "https://www.sail.co.in/"])

    def test_requests_to_sites_are_streamed_without_automatic_redirects(self):
        client, get, sleeps = client_with(FakeResponse(200, b"<html></html>"))
        self.assertEqual(client.fetch_safe("https://a.com/", fetch_logos.PAGE_HEADERS), ("https://a.com/", b"<html></html>"))
        self.assertEqual(get.options[0], {"stream": True, "allow_redirects": False})
        self.assertEqual(sleeps, [])

    def test_too_big_and_too_many_redirects_are_refused(self):
        big = FakeResponse(200, b"x" * (fetch_logos.MAX_BYTES + 1))
        declared = FakeResponse(200, b"small", headers={"Content-Length": str(fetch_logos.MAX_BYTES + 1)})
        loop = [FakeResponse(301, headers={"Location": "/again"}) for _ in range(fetch_logos.MAX_REDIRECTS + 1)]
        client, get, _ = client_with(big, declared, *loop)
        self.assertIsNone(client.fetch_safe("https://a.com/", fetch_logos.PAGE_HEADERS))
        self.assertIsNone(client.fetch_safe("https://a.com/", fetch_logos.PAGE_HEADERS))
        self.assertIsNone(client.fetch_safe("https://a.com/", fetch_logos.PAGE_HEADERS))
        self.assertEqual(len(get.calls), 2 + fetch_logos.MAX_REDIRECTS + 1)
        self.assertTrue(big.closed and declared.closed)

    def test_a_slow_site_is_given_up(self):
        ticks = iter([0, 10, 20, 40])
        response = FakeResponse(200, b"x" * (64 * 1024))
        self.assertIsNone(fetch_logos._read_capped(response, clock=lambda: next(ticks)))

    def test_a_site_that_stops_sending_is_given_up_at_the_time_limit(self):
        release = threading.Event()

        class Stuck(FakeResponse):
            def iter_content(self, size):
                yield b"<html>"
                release.wait(10)  # like a socket that sends one letter now and then
                yield b"late"

        response = Stuck(200)
        started = time.monotonic()
        with patch.object(fetch_logos, "MAX_READ_SECONDS", 0.3):
            self.assertIsNone(fetch_logos._read_capped(response))
        self.assertLess(time.monotonic() - started, 3)
        self.assertTrue(response.closed)  # closing ends the helper's wait on a real connection
        release.set()

    def test_reading_uses_small_pieces_and_passes_errors_on(self):
        sizes = []

        class Recording(FakeResponse):
            def iter_content(self, size):
                sizes.append(size)
                yield b"ok"

        self.assertEqual(fetch_logos._read_capped(Recording(200)), b"ok")
        self.assertEqual(sizes, [1024])

        class Broken(FakeResponse):
            def iter_content(self, size):
                raise requests.exceptions.ChunkedEncodingError("cut")
                yield b""

        with self.assertRaises(requests.exceptions.ChunkedEncodingError):
            fetch_logos._read_capped(Broken(200))
        client, _, _ = client_with(Broken(200))
        self.assertIsNone(client.fetch_safe("https://a.com/", fetch_logos.PAGE_HEADERS))  # handled there

    def test_a_header_logo_svg_is_drawn_when_the_icons_fail(self):
        drawn = []

        def renderer(text):
            drawn.append(text)
            return png(256, 64), ""

        page = ('<link rel="icon" sizes="16x16" href="/favicon-16.png">'
                '<header><a href="/"><img src="/assets/logo.svg" alt="Cadence"></a></header>')
        client, get, _ = site_client({
            "https://cadence.com/": FakeResponse(200, page.encode()),
            "https://cadence.com/favicon-16.png": FakeResponse(200, png(16, 16)),
            "https://cadence.com/assets/logo.svg": FakeResponse(200, SVG_WIDE),
        }, renderer=renderer)
        icon, _ = homepage_icon("cadence.com", client)
        self.assertEqual((icon.ext, icon.content_type, icon.width, icon.height), ("png", "image/png", 256, 64))
        self.assertEqual(icon.source, "home page header logo (https://cadence.com/assets/logo.svg) [SVG]")
        self.assertEqual(len(drawn), 1)
        self.assertEqual(get.calls, ["https://cadence.com/", "https://cadence.com/favicon-16.png",
                                     "https://cadence.com/apple-touch-icon.png", "https://cadence.com/assets/logo.svg"])
        # pictures are asked for like a browser: with a language and only the site (not the page) as Referer
        self.assertNotIn("Referer", get.headers[0])
        self.assertEqual(get.headers[-1]["Referer"], "https://cadence.com/")
        self.assertIn("Accept-Language", get.headers[-1])

    def test_og_banner_refused_and_mask_icon_tried_last(self):
        page = ('<link rel="mask-icon" href="/mask.svg"><meta property="og:image" content="/banner.jpg">'
                '<img class="logo" src="/tiny-logo.png">')
        client, get, _ = site_client({
            "https://zensar.com/": FakeResponse(200, page.encode()),
            "https://zensar.com/tiny-logo.png": FakeResponse(200, png(120, 20)),
            "https://zensar.com/banner.jpg": FakeResponse(200, jpeg(1200, 630)),
            "https://zensar.com/mask.svg": FakeResponse(200, SVG_SQUARE),
        }, renderer=lambda text: (png(256, 256), ""))
        icon, _ = homepage_icon("zensar.com", client)
        self.assertEqual(icon.source, "home page mask-icon (https://zensar.com/mask.svg) [SVG]")
        self.assertEqual(get.calls[-3:], ["https://zensar.com/tiny-logo.png", "https://zensar.com/banner.jpg",
                                          "https://zensar.com/mask.svg"])

    def test_reasons_name_the_refused_svg_and_banner(self):
        page = ('<meta property="og:image" content="/banner.jpg"><header><img src="/logo.svg"></header>')
        client, _, _ = site_client({
            "https://haleon.com/": FakeResponse(200, page.encode()),
            "https://haleon.com/logo.svg": FakeResponse(200, b'<svg xmlns="http://www.w3.org/2000/svg">'
                                                             b'<script>alert(1)</script></svg>'),
            "https://haleon.com/banner.jpg": FakeResponse(200, jpeg(1200, 630)),
        }, renderer=lambda text: self.fail("a refused SVG must never be drawn"))
        icon, reason = homepage_icon("haleon.com", client)
        self.assertIsNone(icon)
        self.assertIn("SVG refused: has a script", reason)
        self.assertIn("not square enough (1200x630", reason)

    def test_without_the_renderer_svg_files_are_not_even_downloaded(self):
        page = '<link rel="icon" type="image/svg+xml" href="/i.svg"><header><img src="/logo.svg"></header>'
        client, get, _ = site_client({"https://amd.com/": FakeResponse(200, page.encode())})
        homepage_icon("amd.com", client)
        self.assertEqual(get.calls, ["https://amd.com/", "https://amd.com/apple-touch-icon.png"])

    def test_an_icon_that_is_really_an_svg_is_refused_without_the_renderer(self):
        self.assertEqual(usable_icon(SVG_SQUARE, "x")[1], "an SVG (no SVG reader installed)")


class FetchLogosTests(unittest.TestCase):
    def test_saves_the_logo_under_the_company_id_with_a_version(self):
        repo = FakeLogoRepo([{"id": "c1", "name": "Bosch", "website": "bosch.com", "logo_url": None}])
        client, _, _ = client_with(FakeResponse(200, png(128, 128)))
        summary = run_fetch(repo, BASE, client=client)
        self.assertEqual(summary, {"companies": 1, "ok": 1, "no_logo": 0, "failed": 0})
        path, data, content_type = repo.uploads[0]
        self.assertEqual((path, content_type), ("c1.png", "image/png"))
        self.assertRegex(repo.urls["c1"],
                         r"^https://proj\.supabase\.co/storage/v1/object/public/company-logos/c1\.png\?v=[0-9a-f]{12}$")
        self.assertFalse(repo.redo)

    def test_one_failing_company_does_not_stop_the_others(self):
        companies = [{"id": "c1", "name": "A", "website": "a.com"}, {"id": "c2", "name": "B", "website": "b.com"},
                     {"id": "c3", "name": "C", "website": "c.com"}]
        repo = FakeLogoRepo(companies, upload_error=RuntimeError("storage down, key sb_secret_abc"))
        # A: Google. B: nothing from the 4 services and the 2 home pages. C: Google.
        client, _, _ = client_with(FakeResponse(200, png(64, 64)), *[FakeResponse(404)] * 6,
                                   FakeResponse(200, png(64, 64)))
        with self.assertLogs("watcher", "INFO") as logs:
            summary = run_fetch(repo, BASE, client=client, secret="sb_secret_abc")
        self.assertEqual(summary, {"companies": 3, "ok": 0, "no_logo": 1, "failed": 2})
        text = "\n".join(logs.output)
        self.assertNotIn("sb_secret_abc", text)
        self.assertIn("Logo NOT saved for A", text)
        self.assertIn("Logo NOT saved for C", text)
        self.assertEqual(repo.removed, [])  # nothing is tidied up after a failed upload

    def test_old_files_with_other_extensions_are_removed_after_a_save(self):
        repo = FakeLogoRepo([{"id": "c1", "name": "Bosch", "website": "bosch.com"}])
        client, _, _ = client_with(FakeResponse(200, png(128, 128)))
        with self.assertLogs("watcher", "INFO") as logs:
            run_fetch(repo, BASE, client=client)
        self.assertEqual(repo.removed, [["c1.gif", "c1.jpg", "c1.webp", "c1.ico"]])
        self.assertIn("source: google", "\n".join(logs.output))

    def test_a_failed_tidy_up_is_only_a_warning(self):
        repo = FakeLogoRepo([{"id": "c1", "name": "Bosch", "website": "bosch.com"}],
                            remove_error=RuntimeError("storage down, key sb_secret_abc"))
        client, _, _ = client_with(FakeResponse(200, gif(64, 64)))
        with self.assertLogs("watcher", "WARNING") as logs:
            summary = run_fetch(repo, BASE, client=client, secret="sb_secret_abc")
        self.assertEqual((summary["ok"], summary["failed"]), (1, 0))
        self.assertEqual(repo.removed, [["c1.png", "c1.jpg", "c1.webp", "c1.ico"]])
        self.assertIn("Old logo files of Bosch not removed", logs.output[0])
        self.assertNotIn("sb_secret_abc", logs.output[0])

    def test_a_bad_website_is_never_requested(self):
        repo = FakeLogoRepo([{"id": "c1", "name": "X", "website": "https://x.com/careers"},
                             {"id": "c2", "name": "Y", "website": None}])
        client, get, _ = client_with()
        with self.assertLogs("watcher", "WARNING") as logs:
            summary = run_fetch(repo, BASE, client=client)
        self.assertEqual((summary["no_logo"], get.calls), (2, []))
        self.assertIn("not a plain domain", logs.output[0])

    def test_all_and_limit(self):
        companies = [{"id": f"c{i}", "name": f"N{i}", "website": f"n{i}.com"} for i in range(3)]
        repo = FakeLogoRepo(companies)
        client, get, _ = client_with(FakeResponse(200, png(64, 64)), FakeResponse(200, png(64, 64)))
        summary = run_fetch(repo, BASE, redo=True, limit=2, client=client)
        self.assertTrue(repo.redo)
        self.assertEqual((summary["companies"], summary["ok"], len(get.calls)), (2, 2, 2))

    def test_missing_svg_reader_is_logged_once(self):
        companies = [{"id": f"c{i}", "name": f"N{i}", "website": f"n{i}.com"} for i in range(2)]
        client, _, _ = client_with(FakeResponse(200, png(64, 64)), FakeResponse(200, png(64, 64)))
        with self.assertLogs("watcher", "INFO") as logs:
            run_fetch(FakeLogoRepo(companies), BASE, client=client)
        skipped = [line for line in logs.output if "SVG icons and logos are skipped" in line]
        self.assertEqual(len(skipped), 1)
        self.assertIn("resvg_py", skipped[0])
        client, _, _ = client_with(FakeResponse(200, png(64, 64)), renderer=lambda text: (None, "x"))
        with self.assertLogs("watcher", "INFO") as logs:
            run_fetch(FakeLogoRepo(companies[:1]), BASE, client=client)
        self.assertNotIn("skipped", "\n".join(logs.output))

    def test_dry_run_changes_nothing(self):
        repo = FakeLogoRepo([{"id": "c1", "name": "NTPC", "website": "ntpc.co.in"},
                             {"id": "c2", "name": "AMD", "website": "amd.com"}])
        # NTPC: Google. AMD: nothing from the 4 services and the 2 home pages.
        client, _, _ = client_with(FakeResponse(200, png(128, 128)), *[FakeResponse(404)] * 6)
        with self.assertLogs("watcher", "INFO") as logs:
            summary = run_fetch(repo, BASE, client=client, dry_run=True)
        self.assertEqual(summary, {"companies": 2, "ok": 1, "no_logo": 1, "failed": 0})
        self.assertEqual((repo.uploads, repo.urls, repo.removed), ([], {}, []))
        text = "\n".join(logs.output)
        self.assertIn("Would save the logo of NTPC (source: google, 128x128 png", text)
        self.assertIn("No logo for AMD (amd.com)", text)

    def test_names_pick_companies_any_case_and_warn_about_unknown_ones(self):
        companies = [{"id": f"c{i}", "name": name, "website": f"n{i}.com"}
                     for i, name in enumerate(("AMD", "Bosch", "Lowe's India", "NTPC"))]
        repo = FakeLogoRepo(companies)
        client, get, _ = client_with(FakeResponse(200, png(64, 64)), FakeResponse(200, png(64, 64)))
        with self.assertLogs("watcher", "INFO") as logs:
            summary = run_fetch(repo, BASE, client=client, names=["ntpc", " lowe's india ", "Nope"], dry_run=True)
        self.assertEqual((summary["companies"], summary["ok"]), (2, 2))
        self.assertEqual([params["domain"] for _, params in get.calls], ["n2.com", "n3.com"])  # list order kept
        self.assertIn("No company named 'nope' in the list", "\n".join(logs.output))
        self.assertIn("add --all", "\n".join(logs.output))

    def test_unreadable_company_list(self):
        repo = FakeLogoRepo([], read_error=RuntimeError("column companies.website does not exist"))
        with self.assertLogs("watcher", "ERROR") as logs:
            self.assertIsNone(run_fetch(repo, BASE, client=client_with()[0]))
        self.assertIn("migration_step20_company_logos.sql", logs.output[0])

    def test_domain_rule_matches_the_database_check(self):
        for good in ("bosch.com", "drdo.gov.in", "home.barclays", "quest-global.com", "tide.co"):
            self.assertTrue(DOMAIN_RE.match(good), good)
        for bad in ("Bosch.com", "bosch", "bosch.com/in", "-a.com", "a..com", "a.com.", "x y.com", ""):
            self.assertFalse(DOMAIN_RE.match(bad), bad)

    def test_public_url(self):
        self.assertEqual(public_logo_url(BASE + "/", "c1.png", "abc"),
                         f"{BASE}/storage/v1/object/public/{LOGO_BUCKET}/c1.png?v=abc")


class MainTests(unittest.TestCase):
    def run_main(self, argv, summary):
        raw = io.BytesIO()
        out = io.TextIOWrapper(raw, encoding="cp1252")  # like Windows output redirected to a file
        with patch.object(fetch_logos, "load_settings", return_value=(BASE, "sb_secret_k", 2)), \
                patch.object(fetch_logos, "create_repository", return_value=object()), \
                patch.object(fetch_logos, "fetch_logos", return_value=summary) as fetch, \
                patch.object(fetch_logos.logging, "basicConfig"), \
                patch("sys.stdout", out), patch("sys.stderr", io.TextIOWrapper(io.BytesIO())):
            code = fetch_logos.main(argv)
        out.flush()
        return code, raw.getvalue().decode("utf-8"), fetch

    def test_summary_line_and_exit_codes(self):
        code, text, fetch = self.run_main(["--all", "--limit", "3"],
                                          {"companies": 3, "ok": 2, "no_logo": 1, "failed": 0})
        self.assertEqual(code, 0)
        self.assertIn("Logos: 2 saved, 1 without a usable logo, 0 failed (of 3 companies)", text)
        self.assertEqual(fetch.call_args.kwargs["redo"], True)
        self.assertEqual(fetch.call_args.kwargs["limit"], 3)
        self.assertNotIn("sb_secret_k", text)
        self.assertEqual(self.run_main([], {"companies": 1, "ok": 0, "no_logo": 0, "failed": 1})[0], 1)
        self.assertEqual(self.run_main([], None)[0], 1)

    def test_names_and_dry_run(self):
        code, text, fetch = self.run_main(["--dry-run", "--names", "NTPC, AMD,,Cisco"],
                                          {"companies": 3, "ok": 2, "no_logo": 1, "failed": 0})
        self.assertEqual(code, 0)
        self.assertEqual(fetch.call_args.kwargs["names"], ["NTPC", "AMD", "Cisco"])
        self.assertTrue(fetch.call_args.kwargs["dry_run"])
        self.assertIn("Logos (dry run, nothing saved): 2 found, 1 without a usable logo, 0 failed", text)
        _, _, fetch = self.run_main([], {"companies": 0, "ok": 0, "no_logo": 0, "failed": 0})
        self.assertEqual((fetch.call_args.kwargs["names"], fetch.call_args.kwargs["dry_run"]), (None, False))
        with patch("sys.stderr", io.StringIO()), self.assertRaises(SystemExit):
            fetch_logos.main(["--names", " , "])

    def test_a_wrong_limit_is_refused(self):
        with patch("sys.stderr", io.StringIO()), self.assertRaises(SystemExit):
            fetch_logos.main(["--limit", "0"])

    def test_missing_is_the_default_and_cannot_go_with_all(self):
        summary = {"companies": 0, "ok": 0, "no_logo": 0, "failed": 0}
        for argv in ([], ["--missing"]):
            code, _, fetch = self.run_main(argv, summary)
            self.assertEqual((code, fetch.call_args.kwargs["redo"]), (0, False), argv)
        with patch("sys.stderr", io.StringIO()), self.assertRaises(SystemExit):
            fetch_logos.main(["--missing", "--all"])


FIXTURES = Path(__file__).resolve().parent / "fixtures"


class LogoFileTests(unittest.TestCase):
    """--file: hand-picked logos from tests/fixtures/logos (standing in for downloads/logos)."""

    def setUp(self):
        patcher = patch.multiple(fetch_logos, PROJECT_DIR=FIXTURES, LOGO_FILES=FIXTURES / "logos")
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_paths_outside_the_logo_folder_are_refused(self):
        for text in (r"logos\..\psu_cases.json", r"C:\Windows\win.ini", "logos", r"logos\.", r"..\logos\mark.svg",
                     "", str(Path(__file__))):
            with self.assertRaises(ValueError, msg=text):
                fetch_logos.logo_file_path(text)
        with self.assertRaisesRegex(ValueError, "no such file"):
            fetch_logos.logo_file_path(r"logos\missing.svg")
        self.assertEqual(fetch_logos.logo_file_path(r"logos\mark.svg"), (FIXTURES / "logos" / "mark.svg").resolve())
        self.assertEqual(fetch_logos.logo_file_path(str(FIXTURES / "logos" / "blue.png")).name, "blue.png")

    def test_a_png_file_goes_straight_to_the_checks(self):
        icon, reason = fetch_logos.icon_from_file(fetch_logos.logo_file_path(r"logos\blue.png"), None)
        self.assertEqual((icon.ext, icon.width, icon.height, reason), ("png", 64, 48, ""))
        self.assertEqual(icon.source, r"file logos\blue.png")

    def test_an_svg_file_is_checked_and_drawn(self):
        drawn = []
        icon, _ = fetch_logos.icon_from_file(fetch_logos.logo_file_path(r"logos\mark.svg"),
                                             lambda text: (drawn.append(text) or png(256, 192), ""))
        self.assertEqual((icon.ext, icon.width, icon.source), ("png", 256, r"file logos\mark.svg [SVG]"))
        self.assertIn("Test logo", drawn[0])
        icon, reason = fetch_logos.icon_from_file(fetch_logos.logo_file_path(r"logos\unsafe.svg"),
                                                  lambda text: self.fail("must not be drawn"))
        self.assertEqual((icon, reason), (None, "SVG refused: links to another file"))
        self.assertEqual(fetch_logos.icon_from_file(fetch_logos.logo_file_path(r"logos\mark.svg"), None)[1],
                         "an SVG (no SVG reader installed)")

    @unittest.skipIf(RENDERER is None, "resvg_py is not installed in downloads/python_packages")
    def test_an_svg_file_with_the_real_renderer(self):
        icon, reason = fetch_logos.icon_from_file(fetch_logos.logo_file_path(r"logos\mark.svg"), RENDERER)
        self.assertEqual((icon.ext, icon.width, icon.height, reason), ("png", 256, 192, ""))

    def companies(self):
        return [{"id": "c1", "name": "AMD", "website": "amd.com", "logo_url": "https://old/c1.ico?v=1"},
                {"id": "c2", "name": "Cisco", "website": "cisco.com", "logo_url": None}]

    def test_dry_run_with_files_changes_nothing_and_never_searches(self):
        repo = FakeLogoRepo(self.companies())
        client, get, _ = client_with(renderer=lambda text: (png(256, 192), ""))
        files = [("amd", fetch_logos.logo_file_path(r"logos\mark.svg")),
                 ("CISCO", fetch_logos.logo_file_path(r"logos\blue.png"))]
        with self.assertLogs("watcher", "INFO") as logs:
            summary = run_fetch(repo, BASE, client=client, dry_run=True, files=files)
        self.assertEqual(summary, {"companies": 2, "ok": 2, "no_logo": 0, "failed": 0})
        self.assertTrue(repo.redo)  # companies that already have a logo are in the list
        self.assertEqual((repo.uploads, repo.urls, repo.removed, get.calls), ([], {}, [], []))
        text = "\n".join(logs.output)
        self.assertIn(r"Would save the logo of AMD (source: file logos\mark.svg [SVG], 256x192 png", text)
        self.assertIn(r"Would save the logo of Cisco (source: file logos\blue.png, 64x48 png", text)

    def test_a_file_replaces_an_existing_logo(self):
        repo = FakeLogoRepo(self.companies())
        client, get, _ = client_with()
        with self.assertLogs("watcher", "INFO") as logs:
            summary = run_fetch(repo, BASE, client=client,
                                files=[("AMD", fetch_logos.logo_file_path(r"logos\blue.png"))])
        self.assertEqual((summary["ok"], get.calls), (1, []))
        self.assertEqual(repo.uploads[0][0::2], ("c1.png", "image/png"))
        self.assertRegex(repo.urls["c1"], r"/company-logos/c1\.png\?v=[0-9a-f]{12}$")
        self.assertEqual(repo.removed, [["c1.gif", "c1.jpg", "c1.webp", "c1.ico"]])
        self.assertIn(r"Logo saved for AMD (source: file logos\blue.png, 64x48 png", "\n".join(logs.output))

    def test_a_refused_file_is_no_logo(self):
        repo = FakeLogoRepo(self.companies())
        with self.assertLogs("watcher", "INFO") as logs:
            summary = run_fetch(repo, BASE, client=client_with(renderer=lambda t: (None, "x"))[0],
                                files=[("AMD", fetch_logos.logo_file_path(r"logos\unsafe.svg"))])
        self.assertEqual((summary["no_logo"], repo.uploads), (1, []))
        self.assertIn(r"No logo for AMD (file logos\unsafe.svg): SVG refused", "\n".join(logs.output))

    def test_an_unknown_or_repeated_name_is_an_error(self):
        path = fetch_logos.logo_file_path(r"logos\blue.png")
        for files, message in (([("AMD", path), ("Nvidia", path)], "no company named 'Nvidia'"),
                               ([("AMD", path), ("amd", path)], "given twice")):
            repo = FakeLogoRepo(self.companies())
            with self.assertLogs("watcher", "ERROR") as logs:
                self.assertIsNone(run_fetch(repo, BASE, client=client_with()[0], files=files))
            self.assertIn(message, "\n".join(logs.output))
            self.assertEqual(repo.uploads, [])  # nothing done, also not for AMD

    def test_command_line(self):
        summary = {"companies": 1, "ok": 1, "no_logo": 0, "failed": 0}
        code, text, fetch = MainTests.run_main(self, ["--dry-run", "--file", r"AMD=logos\mark.svg",
                                                      "--file", r" Cisco = logos\blue.png"], summary)
        self.assertEqual(code, 0)
        self.assertEqual([(name, path.name) for name, path in fetch.call_args.kwargs["files"]],
                         [("AMD", "mark.svg"), ("Cisco", "blue.png")])
        for argv in (["--file", r"AMD=C:\Windows\win.ini"], ["--file", "AMD"], ["--file", r"=logos\mark.svg"],
                     ["--file", r"AMD=logos\mark.svg", "--names", "AMD"], ["--file", r"AMD=logos\mark.svg", "--all"]):
            with patch("sys.stderr", io.StringIO()), self.assertRaises(SystemExit, msg=argv):
                fetch_logos.main(argv)


class FakeStorageBucket:
    def __init__(self, calls):
        self.calls = calls

    def upload(self, path, data, options):
        self.calls.append((path, data, options))

    def remove(self, paths):
        self.calls.append(("remove", paths))
        return []


class FakeStorage:
    def __init__(self):
        self.calls, self.buckets = [], []

    def from_(self, bucket):
        self.buckets.append(bucket)
        return FakeStorageBucket(self.calls)


class FakeQuery:
    """supabase-py style chain (with the `not_` property), answering execute() with the client's rows."""

    def __init__(self, client, table):
        self.client, self.table, self.steps = client, table, []

    @property
    def not_(self):
        self.steps.append(("not_", ()))
        return self

    def __getattr__(self, name):
        def step(*args, **kwargs):
            self.steps.append((name, args))
            return self
        return step

    def execute(self):
        self.client.queries.append((self.table, self.steps))

        class Answer:
            data = self.client.rows
        return Answer()


class FakeClient:
    def __init__(self, rows=()):
        self.rows, self.queries, self.storage = list(rows), [], FakeStorage()

    def table(self, name):
        return FakeQuery(self, name)


class RepositoryLogoTests(unittest.TestCase):
    def test_companies_without_a_logo_by_default(self):
        client = FakeClient([{"id": "c1", "name": "A", "website": "a.com", "logo_url": None}])
        rows = SupabaseRepository(client).get_logo_companies()
        self.assertEqual(rows[0]["id"], "c1")
        table, steps = client.queries[0]
        self.assertEqual(table, "companies")
        self.assertIn(("eq", ("active", True)), steps)
        self.assertIn(("not_", ()), steps)
        self.assertIn(("is_", ("website", "null")), steps)
        self.assertIn(("is_", ("logo_url", "null")), steps)

    def test_redo_reads_companies_with_a_logo_too(self):
        client = FakeClient([])
        SupabaseRepository(client).get_logo_companies(redo=True)
        self.assertNotIn(("is_", ("logo_url", "null")), client.queries[0][1])

    def test_upload_replaces_and_url_is_saved(self):
        client = FakeClient()
        repo = SupabaseRepository(client)
        repo.upload_logo("c1.png", b"data", "image/png")
        repo.set_logo_url("c1", "https://x/c1.png?v=1")
        self.assertEqual(client.storage.buckets, [LOGO_BUCKET])
        path, data, options = client.storage.calls[0]
        self.assertEqual((path, data, options["content-type"], options["upsert"]), ("c1.png", b"data", "image/png", "true"))
        table, steps = client.queries[0]
        self.assertEqual(table, "companies")
        self.assertIn(("update", ({"logo_url": "https://x/c1.png?v=1"},)), steps)
        self.assertIn(("eq", ("id", "c1")), steps)

    def test_remove_logos(self):
        client = FakeClient()
        repo = SupabaseRepository(client)
        repo.remove_logos(("c1.ico", "c1.gif"))
        repo.remove_logos([])  # nothing to do: no request
        self.assertEqual(client.storage.calls, [("remove", ["c1.ico", "c1.gif"])])
        self.assertEqual(client.storage.buckets, [LOGO_BUCKET])


if __name__ == "__main__":
    unittest.main()

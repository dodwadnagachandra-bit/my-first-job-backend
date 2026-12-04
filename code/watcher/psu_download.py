# Safe downloads for government notices. The links come from other people's pages, so: only http/https, no links to this
# PC or the home network, a size limit, a time limit, and files are saved only inside downloads/psu.
import hashlib
import ipaddress
import re
import socket
import ssl
import subprocess
import sys
import threading
import time
from pathlib import Path
from urllib.parse import unquote, urljoin, urlsplit

import requests
from requests.adapters import HTTPAdapter

DOWNLOADS = Path(__file__).resolve().parents[2] / "downloads"
PSU_FOLDER = DOWNLOADS / "psu"
LIBRARIES = DOWNLOADS / "python_packages"  # libraries on King's PC that are not installed in Python itself
if LIBRARIES.is_dir() and str(LIBRARIES) not in sys.path:
    sys.path.append(str(LIBRARIES))  # last, so normally installed libraries win

MAX_BYTES = 15 * 1024 * 1024
MAX_SECONDS = 60
MAX_REDIRECTS = 5
TIMEOUT_SECONDS = (15, 25)  # to connect, between two pieces of data
PDF_SECONDS = 60
NO_LIBRARY = 3  # exit code of pdf_text.py when pypdf is missing
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    ),
    "Accept": "text/html,application/pdf;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}


class _SystemCertificates(HTTPAdapter):
    """Checks https certificates with Windows itself, which can fetch a missing middle certificate (bel-india.in)."""

    def init_poolmanager(self, *args, **kwargs):
        import truststore

        kwargs["ssl_context"] = truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        return super().init_poolmanager(*args, **kwargs)


def new_session():
    """A web session for PSU sites. Certificates are always checked; without truststore, in the normal way."""
    session = requests.Session()
    try:
        session.mount("https://", _SystemCertificates())
    except ImportError:
        pass
    return session


def check_address(url):
    """Raise ValueError unless the link is http/https and its site name leads to the public internet.

    This stops ordinary links to this PC or the home network. It is not a full defence: the connection looks the name up
    again, so a site that changes its address in between is not caught.
    """
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError(f"not a web link: {url[:100]}")
    port = parts.port or (443 if parts.scheme == "https" else 80)
    for found in socket.getaddrinfo(parts.hostname, port, type=socket.SOCK_STREAM):
        if not ipaddress.ip_address(found[4][0].split("%")[0]).is_global:
            raise ValueError(f"not a public address: {parts.hostname}")


def download(url, session=None):
    """Return (final address, content). Raises an error when the link is unsafe, broken, too big or too slow.

    The work runs in a helper thread, because a site that sends one letter at a time never triggers a normal timeout.
    After MAX_SECONDS we stop waiting, whatever the site does. An abandoned thread ends with the program at the latest.
    """
    done = []

    def work():
        try:
            done.append((_download(url, session or new_session()), None))
        except Exception as error:
            done.append((None, error))

    thread = threading.Thread(target=work, daemon=True)
    thread.start()
    thread.join(MAX_SECONDS)
    if not done:
        raise TimeoutError(f"the download is too slow: {url[:100]}")
    result, error = done[0]
    if error:
        raise error
    return result


def _download(url, session):
    stop_at = time.monotonic() + MAX_SECONDS
    for _ in range(MAX_REDIRECTS + 1):
        check_address(url)
        with session.get(url, headers=HEADERS, timeout=TIMEOUT_SECONDS, stream=True, allow_redirects=False) as response:
            if response.is_redirect:
                url = urljoin(url, response.headers["Location"])  # each new address is checked too
                continue
            response.raise_for_status()
            content = bytearray()
            for piece in response.iter_content(8 * 1024):
                content += piece
                if len(content) > MAX_BYTES:
                    raise ValueError("the file is too big")
                if time.monotonic() > stop_at:
                    raise ValueError("the download is too slow")
            return url, bytes(content)
    raise ValueError("too many redirects")


def safe_path(url, folder=None):
    """Where to save a PDF: <folder>/<site>/<name>-<code>.pdf. Only letters, digits, '-' and '_' survive in the name."""
    folder = Path(folder or PSU_FOLDER)
    parts = urlsplit(url)
    site = re.sub(r"[^a-z0-9.-]", "", (parts.hostname or "").lower()).strip(".-") or "site"
    name = unquote(parts.path).replace("\\", "/").rsplit("/", 1)[-1]
    name = re.sub(r"[^A-Za-z0-9_-]+", "_", re.sub(r"\.pdf$", "", name, flags=re.IGNORECASE)).strip("_-")[:80] or "notice"
    code = hashlib.sha256(url.encode("utf-8", "replace")).hexdigest()[:8]  # two notices may have the same file name
    return folder / site / f"{name}-{code}.pdf"


def save_pdf(url, content, folder=None):
    path = safe_path(url, folder)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return path


def read_pdf(path):
    """Text of a PDF's first pages ('' for a scanned PDF), or None when it cannot be read.

    It runs as a separate program with a time limit, so a broken PDF cannot freeze or crash the watcher.
    """
    script = Path(__file__).with_name("pdf_text.py")
    result = subprocess.run(
        [sys.executable, "-I", str(script), str(path), str(LIBRARIES)],
        capture_output=True, timeout=PDF_SECONDS, stdin=subprocess.DEVNULL,
    )
    if result.returncode == NO_LIBRARY:
        return None
    if result.returncode:
        raise ValueError("the PDF cannot be read")
    return result.stdout.decode("utf-8", "replace").strip()

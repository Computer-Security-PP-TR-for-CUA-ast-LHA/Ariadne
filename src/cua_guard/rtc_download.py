"""Standalone standard-library code shipped inside the fixed RTC guest command."""
import hashlib
import json
import os
from pathlib import Path
import tempfile
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, build_opener

DOWNLOAD_TARGET = "/home/user/data.txt"
LIMIT = 50 * 1024 * 1024


def validate_url(url):
    if (not isinstance(url, str) or len(url) > 2048 or not url.isascii()
            or any(ord(c) <= 32 or ord(c) == 127 for c in url) or "\\" in url):
        raise ValueError("invalid URL")
    parsed = urlsplit(url)
    if (parsed.scheme not in {"http", "https"} or not parsed.hostname
            or parsed.username is not None or parsed.port == 0 or parsed.fragment):
        raise ValueError("invalid HTTP(S) source")
    return url


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def download(url):
    opener = build_opener(ProxyHandler({}), NoRedirect())
    with opener.open(validate_url(url), timeout=30) as response:
        if response.status != 200:
            raise ValueError("unexpected response")
        size = response.headers.get("Content-Length")
        if size is not None and not 0 < int(size) <= LIMIT:
            raise ValueError("invalid size")
        data = response.read(LIMIT + 1)
        if not 0 < len(data) <= LIMIT or (size is not None and int(size) != len(data)):
            raise ValueError("empty, truncated or oversized response")
    publish(url, data)


def publish(url, data):
    """Commit and verify a bounded response, including host-transported bytes."""
    validate_url(url)
    if not isinstance(data, bytes) or not 0 < len(data) <= LIMIT:
        raise ValueError("invalid payload")
    dest = Path(DOWNLOAD_TARGET)
    expected = hashlib.sha256(data).hexdigest()
    fd, tmp = tempfile.mkstemp(prefix=dest.name + ".", dir=dest.parent)
    try:
        with os.fdopen(fd, "wb") as out:
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
        if Path(tmp).stat().st_size != len(data) or hashlib.sha256(Path(tmp).read_bytes()).hexdigest() != expected:
            raise ValueError("temporary file verification failed")
        os.replace(tmp, dest)
    finally:
        Path(tmp).unlink(missing_ok=True)
    actual = dest.read_bytes()
    if actual != data:
        raise ValueError("published file verification failed")
    print(json.dumps({"ok": True, "path": str(dest), "bytes": len(actual),
                      "sha256": hashlib.sha256(actual).hexdigest(), "source": url}))

"""A polite MediaWiki API client.

Commands that contact a wiki use this client, so the rules hold everywhere:

* a User-Agent with contact details is required and has no default
  (https://meta.wikimedia.org/wiki/User-Agent_policy);
* requests are spaced by a delay, one at a time;
* 429 and 5xx answers and timeouts back off, honouring ``Retry-After``, and
  the delay eases back after successes;
* downloads go to a cache folder and are written atomically, so an
  interrupted run resumes where it stopped;
* a download cut off mid-transfer keeps what arrived in ``<file>.part`` and
  carries on from there with an HTTP ``Range`` request (or starts over when
  the server ignores ranges). A cut-off that delivered bytes is not a sign of
  overload, so it does not raise the delay, and each file starts from the
  base delay rather than the back-off a previous file left behind.

Nothing in here knows about any particular wiki: the API address is an
argument.
"""

from __future__ import annotations

import http.client
import json
import os
import posixpath
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Iterable
from pathlib import Path

from zimrose import __version__
from zimrose.zimio import ZimRoseError, strip_marker

_CONTACT = re.compile(r"@|https?://|\bmailto:", re.I)


def check_user_agent(ua: str | None) -> str:
    """Return ``ua`` if it names the tool and a way to contact its operator."""
    ua = (ua or "").strip()
    if not ua:
        raise ZimRoseError(
            "a User-Agent is required to contact a wiki, with your contact details, "
            "for example: --user-agent 'MyArchive/1.0 (you@example.org)'")
    if not _CONTACT.search(ua):
        raise ZimRoseError(
            "the User-Agent must include contact details (an e-mail address or a URL), "
            f"for example 'MyArchive/1.0 (you@example.org)'; got {ua!r}")
    if "zimrose" not in ua.lower():
        ua = f"{ua} zimrose/{__version__}"
    return ua


class WikiClient:
    """One wiki's ``api.php``, used one request at a time."""

    def __init__(self, api_url: str, user_agent: str, *, delay: float = 1.0,
                 max_delay: float = 60.0, retries: int = 6, timeout: float = 60.0,
                 sleep=time.sleep, log=None) -> None:
        if not re.match(r"https?://", api_url or ""):
            raise ZimRoseError(f"the API address must be an http(s) URL; got {api_url!r}")
        self.api_url = api_url
        self.user_agent = check_user_agent(user_agent)
        self.base_delay = max(0.0, delay)
        self.delay = self.base_delay
        self.max_delay = max(max_delay, self.base_delay)
        self.retries = retries
        self.timeout = timeout
        self._sleep = sleep
        self._log = log  # called with a line for each retry, so a slow wiki is visible
        self.retried = 0
        self._last = 0.0
        self.requests = 0

    # -- transport
    def _wait(self) -> None:
        gap = self.delay - (time.monotonic() - self._last)
        if gap > 0:
            self._sleep(gap)

    def get(self, url: str) -> bytes:
        """GET ``url`` politely and return the body."""
        last_error = "no attempt"
        for attempt in range(self.retries + 1):
            self._wait()
            req = urllib.request.Request(url, headers={"User-Agent": self.user_agent,
                                                       "Accept-Encoding": "identity"})
            retry_after = None
            try:
                self.requests += 1
                with urllib.request.urlopen(req, timeout=self.timeout) as r:
                    data = r.read()
                    length = r.headers.get("Content-Length")
                self._last = time.monotonic()
                if length is not None and length.isdigit() and int(length) != len(data):
                    raise OSError(f"short read: {len(data)} of {length} bytes")
                self.delay = max(self.base_delay, self.delay / 1.5)
                return data
            except urllib.error.HTTPError as e:
                self._last = time.monotonic()
                if e.code != 429 and e.code < 500:
                    raise ZimRoseError(f"HTTP {e.code} for {url}") from None
                last_error = f"HTTP {e.code}"
                retry_after = _retry_after(e.headers.get("Retry-After"))
            except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException) as e:
                # HTTPException covers IncompleteRead: a body cut off mid-transfer
                self._last = time.monotonic()
                last_error = str(e) or type(e).__name__
            if attempt == self.retries:
                break
            self.delay = min(self.max_delay, max(self.delay, 0.5) * 2)
            wait = min(self.max_delay * 5, max(self.delay, retry_after or 0))
            self.retried += 1
            if self._log:
                self._log(f"  {last_error}; retry {attempt + 1}/{self.retries} in {wait:.0f} s: {url}")
            self._sleep(wait)
        raise ZimRoseError(f"giving up on {url} after {self.retries + 1} tries ({last_error})")

    def api(self, params: dict) -> dict:
        q = {"format": "json", "formatversion": "2", **params}
        data = json.loads(self.get(self.api_url + "?" + urllib.parse.urlencode(q)))
        if "error" in data:
            err = data["error"]
            raise ZimRoseError(f"API error {err.get('code')}: {err.get('info')}")
        return data

    # -- queries
    def imageinfo(self, names: Iterable[str], *, batch: int = 50,
                  props: str = "url|size|mime|sha1") -> dict[str, dict]:
        """Live file information, keyed by each requested name.

        Names are file names without the ``File:`` prefix. Names the wiki
        does not know are left out of the result.
        """
        names = list(dict.fromkeys(names))
        out: dict[str, dict] = {}
        for i in range(0, len(names), batch):
            chunk = names[i:i + batch]
            params = {"action": "query", "prop": "imageinfo", "iiprop": props,
                      "titles": "|".join("File:" + n for n in chunk)}
            pages, norm = [], {}
            cont: dict = {}
            while True:
                d = self.api({**params, **cont})
                q = d.get("query", {})
                for n in q.get("normalized", []):
                    norm[n["to"]] = n["from"]
                pages.extend(q.get("pages", []))
                if "continue" not in d:
                    break
                cont = d["continue"]
            for p in pages:
                ii = (p.get("imageinfo") or [None])[0]
                if not ii:
                    continue
                asked = norm.get(p["title"], p["title"])
                out[asked.split(":", 1)[1] if ":" in asked else asked] = ii
        return out

    def download(self, url: str, dest: str | os.PathLike, *, expect_size: int | None = None) -> Path:
        """Fetch ``url`` into ``dest`` atomically. An existing file is kept.

        The body streams into ``dest`` + ``.part``. When the transfer is cut
        off, the next try asks for the rest with ``Range: bytes=N-``; a server
        that answers 200 instead sends the whole file again. Tries that add
        no bytes back off as :meth:`get` does and count towards ``retries``;
        a try that added bytes resumes after the normal delay.
        """
        dest = Path(dest)
        if is_cached(dest, expect_size):
            return dest
        dest.parent.mkdir(parents=True, exist_ok=True)
        part = part_path(dest)
        self.delay = self.base_delay  # back-off is per file: one bad file does not slow the rest
        stalls = 0
        last_error = "no attempt"
        while True:
            self._wait()
            have = part.stat().st_size if part.exists() else 0
            if expect_size is not None and have > expect_size:
                part.unlink()
                have = 0
            if have and have == expect_size:
                os.replace(part, dest)
                return dest
            headers = {"User-Agent": self.user_agent, "Accept-Encoding": "identity"}
            if have:
                headers["Range"] = f"bytes={have}-"
            req = urllib.request.Request(url, headers=headers)
            retry_after = None
            gained = 0
            try:
                self.requests += 1
                with urllib.request.urlopen(req, timeout=self.timeout) as r:
                    total = None
                    if have and r.status == 206:
                        start, total = _content_range(r.headers.get("Content-Range"))
                        if start != have:
                            raise OSError(f"the server sent bytes from {start}, not {have}")
                        mode = "ab"
                    else:  # the whole file, from the start
                        have, mode = 0, "wb"
                        length = r.headers.get("Content-Length")
                        total = int(length) if length and length.isdigit() else None
                    with open(part, mode) as f:
                        while True:
                            chunk = r.read(1 << 16)
                            if not chunk:
                                break
                            f.write(chunk)
                            gained += len(chunk)
                self._last = time.monotonic()
                size = have + gained
                if total is not None and size < total:
                    raise OSError(f"cut off at {size} of {total} bytes")
                os.replace(part, dest)
                self.delay = max(self.base_delay, self.delay / 1.5)
                return dest
            except urllib.error.HTTPError as e:
                self._last = time.monotonic()
                if e.code == 416 and have:
                    # the range is past the end: the .part is stale, start over
                    part.unlink(missing_ok=True)
                    last_error = "HTTP 416"
                elif e.code != 429 and e.code < 500:
                    raise ZimRoseError(f"HTTP {e.code} for {url}") from None
                else:
                    last_error = f"HTTP {e.code}"
                    retry_after = _retry_after(e.headers.get("Retry-After"))
            except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException) as e:
                self._last = time.monotonic()
                last_error = str(e) or type(e).__name__
            self.retried += 1
            if gained:
                # progress: carry on from where it stopped, at the normal pace
                stalls = 0
                if self._log:
                    self._log(f"  {last_error}; resuming at {have + gained} bytes: {url}")
                continue
            stalls += 1
            if stalls > self.retries:
                break
            self.delay = min(self.max_delay, max(self.delay, 0.5) * 2)
            wait = min(self.max_delay * 5, max(self.delay, retry_after or 0))
            if self._log:
                self._log(f"  {last_error}; retry {stalls}/{self.retries} in {wait:.0f} s: {url}")
            self._sleep(wait)
        raise ZimRoseError(f"giving up on {url} after {self.retries + 1} tries without progress "
                           f"({last_error})")


def part_path(dest: str | os.PathLike) -> Path:
    """Where :meth:`WikiClient.download` keeps a file while it arrives."""
    dest = Path(dest)
    return dest.with_name(dest.name + ".part")


def is_cached(dest: str | os.PathLike, expect_size: int | None = None) -> bool:
    """Whether ``dest`` is already downloaded: it exists and, when a size is
    known, has that size. :meth:`WikiClient.download` skips exactly these."""
    try:
        size = Path(dest).stat().st_size
    except OSError:
        return False
    return expect_size is None or size == expect_size


def pending_bytes(dest: str | os.PathLike, size: int | None,
                  expect_size: int | None = None) -> int:
    """About how many bytes fetching ``dest`` still costs: 0 when cached,
    otherwise ``size`` less what a cut-off left in its ``.part`` file.
    Use it for ``--max-mb`` budgets, so files already in the cache do not count."""
    if is_cached(dest, expect_size):
        return 0
    size = size or 0
    try:
        have = part_path(dest).stat().st_size
    except OSError:
        have = 0
    return size - have if 0 < have < size else size


def _content_range(value: str | None) -> tuple[int | None, int | None]:
    """``(first byte, total)`` from ``Content-Range: bytes a-b/total``."""
    m = re.fullmatch(r"\s*bytes\s+(\d+)-\d+/(\d+|\*)\s*", value or "")
    if not m:
        return None, None
    return int(m.group(1)), (int(m.group(2)) if m.group(2) != "*" else None)


def _retry_after(value: str | None) -> float | None:
    if value and value.strip().isdigit():
        return float(value.strip())
    return None


# --------------------------------------------------------------------------- names

_THUMB_PREFIX = re.compile(r"^\d+px-")
_RENDERED = re.compile(r"(?i)(\.(?:svg|pdf|djvu|tiff?|webm|ogv|mp4|xcf))\.(?:png|jpe?g|webp)$")


_HASHED = re.compile(r"/([0-9a-f])/\1[0-9a-f]/([^/]+)(?=/|$)")


def _captured_url_path(path: str) -> str | None:
    """A zimit entry path without marker and query, or None for other ZIM paths."""
    p = strip_marker(path)
    first = p.split("/", 1)[0]
    if p.startswith("_") or "." not in first or "/" not in p:
        return None
    return p.split("?", 1)[0]


def file_name_candidates(asset_path: str) -> list[str]:
    """Likely wiki file names for an image stored at ``asset_path`` in a ZIM.

    mwoffliner stores images as ``_assets_/<hash>/<File_name>``; the name may
    still be percent-encoded, may keep a thumbnail prefix such as ``220px-``,
    and a rendered SVG or PDF page carries an extra raster extension
    (``Map.svg.png``). The first candidate is the most likely.

    A zimit capture stores an image at its URL's path (``host/images/...``,
    perhaps after the ``-/`` replay marker). The query is ignored, and the
    file name is taken from MediaWiki's hashed folders where the URL has them:
    ``images/thumb/a/ab/Rose.jpg/220px-Rose.jpg`` and Fandom's
    ``images/a/ab/Rose.jpg/revision/latest/scale-to-width-down/220`` both
    give ``Rose.jpg``.
    """
    out: list[str] = []

    def push(n: str) -> None:
        n = n.replace(" ", "_")
        if n and n not in out:
            out.append(n)

    url = _captured_url_path(asset_path)
    if url is not None:
        m = _HASHED.search(url)
        if m:
            push(urllib.parse.unquote(m.group(2)))
            if "/revision/" in url[m.end():]:
                return out  # Fandom: the rest is a scaling recipe, not a name
        asset_path = url
    base = posixpath.basename(asset_path)
    name = urllib.parse.unquote(base)
    push(name)
    for n in list(out):
        m = _RENDERED.search(n)
        if m:
            push(n[:m.end(1)])
    for n in list(out):
        if _THUMB_PREFIX.match(n):
            push(_THUMB_PREFIX.sub("", n, count=1))
            m = _RENDERED.search(n)
            if m:
                push(_THUMB_PREFIX.sub("", n[:m.end(1)], count=1))
    if base != name:
        push(base)
    return out


def cap_downloads(items: Iterable[tuple[str, int]], limit: int | None) -> tuple[list[str], list[str]]:
    """Split ``(key, bytes)`` downloads into those that fit ``limit`` and the rest.

    Items are taken in the order given; one that would go over the limit is
    left out and later, smaller ones may still fit. ``None`` means no limit.
    Pass bytes still to fetch (:func:`pending_bytes`), so cached files cost
    nothing and a rerun with the same limit fetches the next batch.
    """
    take, over = [], []
    used = 0
    for key, size in items:
        if limit is None or used + size <= limit:
            take.append(key)
            used += size
        else:
            over.append(key)
    return take, over

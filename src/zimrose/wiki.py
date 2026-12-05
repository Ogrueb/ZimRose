"""A polite MediaWiki API client.

Commands that contact a wiki use this client, so the rules hold everywhere:

* a User-Agent with contact details is required and has no default
  (https://meta.wikimedia.org/wiki/User-Agent_policy);
* requests are spaced by a delay, one at a time;
* 429 and 5xx answers and timeouts back off, honouring ``Retry-After``, and
  the delay eases back after successes;
* downloads go to a cache folder and are written atomically, so an
  interrupted run resumes where it stopped.

Nothing in here knows about any particular wiki: the API address is an
argument.
"""

from __future__ import annotations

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
from zimrose.zimio import ZimRoseError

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
                 sleep=time.sleep) -> None:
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
            except (urllib.error.URLError, TimeoutError, OSError) as e:
                self._last = time.monotonic()
                last_error = str(e) or type(e).__name__
            if attempt == self.retries:
                break
            self.delay = min(self.max_delay, max(self.delay, 0.5) * 2)
            self._sleep(min(self.max_delay * 5, max(self.delay, retry_after or 0)))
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
        """Fetch ``url`` into ``dest`` atomically. An existing file is kept."""
        dest = Path(dest)
        if dest.exists() and (expect_size is None or dest.stat().st_size == expect_size):
            return dest
        dest.parent.mkdir(parents=True, exist_ok=True)
        data = self.get(url)
        part = dest.with_name(dest.name + ".part")
        part.write_bytes(data)
        os.replace(part, dest)
        return dest


def _retry_after(value: str | None) -> float | None:
    if value and value.strip().isdigit():
        return float(value.strip())
    return None


# --------------------------------------------------------------------------- names

_THUMB_PREFIX = re.compile(r"^\d+px-")
_RENDERED = re.compile(r"(?i)(\.(?:svg|pdf|djvu|tiff?|webm|ogv|mp4|xcf))\.(?:png|jpe?g|webp)$")


def file_name_candidates(asset_path: str) -> list[str]:
    """Likely wiki file names for an image stored at ``asset_path`` in a ZIM.

    mwoffliner stores images as ``_assets_/<hash>/<File_name>``; the name may
    still be percent-encoded, may keep a thumbnail prefix such as ``220px-``,
    and a rendered SVG or PDF page carries an extra raster extension
    (``Map.svg.png``). The first candidate is the most likely.
    """
    base = posixpath.basename(asset_path)
    out: list[str] = []

    def push(n: str) -> None:
        n = n.replace(" ", "_")
        if n and n not in out:
            out.append(n)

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

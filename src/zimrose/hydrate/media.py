"""``zimrose hydrate media``: put audio and video players back, and fetch linked files.

For a ZIM built without audio and video (mwoffliner's ``novid`` formats, or a
build that lost them), this command fetches the media files from the wiki
politely and puts native HTML5 players back where the scraper left them out.

What it finds in the ZIM:

* **Empty player wrappers.** mwoffliner deletes the ``<audio>`` or ``<video>``
  element and leaves its wrapper, ``<div class="mediaContainer"
  style="width:200px"></div>``. Each is a slot for one player.
* **Pop-up video players** (``PopUpMediaTransform``): a poster image and a
  "Play media" link to the live file. The whole element becomes an inline
  ``<video>`` that keeps the ZIM's poster image.
* **Links to media and PDF files** on the wiki's file host (``--file-host``,
  plus every host the players' files come from). The file is added and the
  link points to it. ``--no-links`` turns this off.

How it puts players back:

1. Each page with a slot is parsed on the wiki (``action=parse``), by default
   at the last revision on or before the ZIM's date (``--at latest`` uses the
   current one). The players in the live page are listed in order.
2. Slots and live players are paired by width and the text just before each
   one, then remaining runs of equal length and widths are paired in order. A
   pop-up player is paired by its file name. A live player with no slot goes
   in a "Media" section at the end of the page, so nothing is dropped
   silently; a slot with no live player stays as it was.
3. Each kept file is fetched once into the cache, the original checked against
   the wiki's SHA-1 and size. An audio player carries the original (when
   browsers can play it) and the transcodes ``--transcodes`` names (default
   ``mp3``, so readers without Ogg support can still play); for an original
   browsers cannot play (MIDI) the Ogg transcode takes its place. A video
   player carries the largest WebM transcode first and the original after
   it: MP4 markup does not say what the file holds (UESP serves HEVC labelled
   as H.264), and Chromium without proprietary codecs plays neither.

Files go to ``--prefix`` (default ``_assets_/media/``) under their own file
names, stored unmodified. The base is only read. The manifest lists every
entry added and every page changed; its notes count, per page, the slots,
the live players, those put back, those in the fallback section and the
slots left empty, so inserted plus fallback always equals the live count.
Links are counted once per linked file and page, the same way in the log,
the ``--plan`` summary (``media_links``) and the notes, where
``media_links`` equals ``links_rewritten`` plus ``links_without_files``. A
pop-up player's own "Play media" link is part of the player, not a link.

Politeness is the same as ``hydrate images``: a User-Agent with contact
details is required, one request at a time, ``--delay`` apart, backing off on
429 and 5xx, and everything is cached so a rerun resumes. ``--plan`` stops
after the parse step and estimates the download: ``estimated_mb`` for every
file, ``estimated_new_mb`` for those not yet in the cache. ``--max-mb``
counts only the files still to download, so a rerun over a full cache is
never refused; a download cut off mid-file resumes from where it stopped.
"""

from __future__ import annotations

import argparse
import hashlib
import html
import json
import posixpath
import re
import sys
from collections import Counter
from dataclasses import asdict, dataclass, field
from pathlib import Path
from urllib.parse import unquote, urlsplit

from zimrose.wiki import WikiClient, pending_bytes
from zimrose.zimio import (CopyPass, Manifest, ZimRoseError, front_paths, iter_entries,
                           metadata_text, open_archive, relative_href)

# --------------------------------------------------------------------------- HTML helpers

_SLOT = re.compile(r"""<(div|span)\b([^>]*\bclass\s*=\s*["'][^"']*\bmediaContainer\b[^"']*["'][^>]*)>"""
                   r"""\s*</\1\s*>""", re.I)
# A tag's attributes, quoted values skipped whole: mwoffliner 2.x keeps a pop-up's
# ``videopayload`` with raw ``<`` and ``>`` inside the quotes.
_ATTRS = r"""(?:[^>"']|"[^"]*"|'[^']*')*"""
_CONTAINER_OPEN = re.compile(r"""<(div|span)\b(?=[^>]*?\bclass\s*=\s*["'][^"']*\bmediaContainer\b)"""
                             + _ATTRS + ">", re.I)
_POPUP_OPEN = re.compile(r"""<(div|span)\b(?=[^>]*?\bclass\s*=\s*["'][^"']*\bPopUpMediaTransform\b)"""
                         + _ATTRS + ">", re.I)
_MEDIA_EL = re.compile(r"<(audio|video)\b([^>]*)>(.*?)</\1\s*>", re.I | re.S)
_SOURCE = re.compile(r"<source\b([^>]*?)/?>", re.I)
_ATTR = re.compile(r"""([\w:-]+)\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'>]+))""")
_WIDTH = re.compile(r"(?<![-\w])width\s*:\s*(\d+(?:\.\d+)?)px", re.I)
_HEIGHT = re.compile(r"(?<![-\w])height\s*:\s*(\d+(?:\.\d+)?)px", re.I)
_TAG = re.compile(r"<[^>]+>")
_EDITSECTION = re.compile(r"""<span\b[^>]*\bclass\s*=\s*["'][^"']*mw-editsection[^"']*["'][^>]*>.*?</span>\s*</span>""",
                          re.I | re.S)
_HREF = re.compile(r"""(<a\b[^>]*?\bhref\s*=\s*)(["'])([^"']+)\2""", re.I)
_CONTENT_OPEN = re.compile(r"""<div\b[^>]*\bid\s*=\s*["']mw-content-text["'][^>]*>""", re.I)
_IMG_SRC = re.compile(r"""<img\b[^>]*?\bsrc\s*=\s*(["'])([^"']+)\1""", re.I)

LINK_EXTENSIONS = ("ogg", "oga", "ogv", "opus", "mp3", "wav", "flac", "mid", "midi", "webm",
                   "mp4", "m4a", "pdf")
"""File types a ``<a href>`` to the file host may point at, for --links."""

PLAYABLE = ("audio/ogg", "audio/mpeg", "audio/mp3", "audio/wav", "audio/x-wav", "audio/wave",
            "audio/vnd.wave", "audio/flac", "audio/x-flac", "audio/webm", "audio/opus",
            "audio/mp4", "video/webm", "video/mp4", "video/ogg", "application/ogg")
"""Types the Chromium in Kiwix readers plays."""

MIME_BY_EXT = {"ogg": "audio/ogg", "oga": "audio/ogg", "ogv": "video/ogg", "opus": "audio/ogg",
               "mp3": "audio/mpeg", "wav": "audio/wav", "flac": "audio/flac",
               "mid": "audio/midi", "midi": "audio/midi", "webm": "video/webm",
               "mp4": "video/mp4", "m4a": "audio/mp4", "pdf": "application/pdf",
               "jpg": "image/jpeg", "jpeg": "image/jpeg", "png": "image/png",
               "gif": "image/gif", "webp": "image/webp"}


def attrs(tag_inner: str) -> dict[str, str]:
    out = {}
    for m in _ATTR.finditer(tag_inner):
        v = m.group(2) if m.group(2) is not None else m.group(3) if m.group(3) is not None else m.group(4)
        out[m.group(1).lower()] = html.unescape(v)
    return out


def element_end(doc: str, start: int, tag: str) -> int:
    """The end of the ``tag`` element opening at ``start``, nesting counted; -1 if unclosed."""
    rx = re.compile(rf"<(/?){tag}\b{_ATTRS}>", re.I)
    depth = 0
    for m in rx.finditer(doc, start):
        depth += -1 if m.group(1) else 1
        if depth == 0:
            return m.end()
    return -1


def _px(style: str, rx=_WIDTH) -> int | None:
    m = rx.search(style or "")
    return int(float(m.group(1))) if m else None


def context(doc: str, pos: int, since: int = 0, n: int = 40) -> str:
    """The last ``n`` characters of text between ``since`` (the end of the previous
    player) and ``pos``, tags and edit links removed. Bounding it by the previous
    player keeps one added or removed player from changing its neighbours' keys."""
    seg = doc[max(since, pos - 3000):pos]
    seg = _EDITSECTION.sub("", seg)
    seg = html.unescape(_TAG.sub(" ", seg))
    seg = re.sub(r"\s+", " ", seg).strip()
    return seg[-n:]


def mime_of(type_attr: str, url: str) -> str:
    t = (type_attr or "").split(";")[0].strip().lower()
    if t:
        return t
    ext = posixpath.splitext(urlsplit(url).path)[1].lstrip(".").lower()
    return MIME_BY_EXT.get(ext, "application/octet-stream")


# --------------------------------------------------------------------------- live embeds


@dataclass
class Source:
    url: str
    mimetype: str
    transcode: str | None      # TimedMediaHandler transcode key, None for the original
    bandwidth: int | None = None


@dataclass
class Embed:
    kind: str                  # "audio" or "video"
    form: str                  # "container" or "popup"
    width: int | None
    name: str                  # the wiki's file name (data-mwtitle)
    sources: list[Source]
    style: str = ""
    poster: str | None = None
    duration: float | None = None
    context: str = ""


def _absolute(url: str, scheme: str) -> str:
    url = html.unescape(url.strip())
    return f"{scheme}:{url}" if url.startswith("//") else url


def _embed_from_container(inner_html: str, width: int | None, form: str, ctx: str,
                          scheme: str) -> Embed | None:
    m = _MEDIA_EL.search(inner_html)
    if not m:
        return None
    a = attrs(m.group(2))
    sources = []
    for s in _SOURCE.finditer(m.group(3)):
        sa = attrs(s.group(1))
        if not sa.get("src"):
            continue
        url = _absolute(sa["src"], scheme)
        bw = sa.get("data-bandwidth")
        sources.append(Source(url, mime_of(sa.get("type", ""), url),
                              sa.get("data-transcodekey") or None,
                              int(bw) if bw and bw.isdigit() else None))
    if not sources and a.get("src"):
        url = _absolute(a["src"], scheme)
        sources.append(Source(url, mime_of("", url), None))
    if not sources:
        return None
    name = a.get("data-mwtitle") or unquote(posixpath.basename(urlsplit(sources[0].url).path))
    try:
        dur = float(a.get("data-durationhint", ""))
    except ValueError:
        dur = None
    poster = _absolute(a["poster"], scheme) if a.get("poster") else None
    return Embed(m.group(1).lower(), form, width, name.replace(" ", "_"), sources,
                 style=a.get("style", ""), poster=poster, duration=dur, context=ctx)


def live_embeds(doc: str, scheme: str = "https") -> list[Embed]:
    """The players in a page as the wiki renders it, in page order."""
    found: list[tuple[int, int, Embed]] = []
    for m in _CONTAINER_OPEN.finditer(doc):
        end = element_end(doc, m.start(), m.group(1))
        if end < 0:
            continue
        e = _embed_from_container(doc[m.end():end], _px(attrs(m.group(0)).get("style", "")),
                                  "container", "", scheme)
        if e:
            found.append((m.start(), end, e))
    for m in _POPUP_OPEN.finditer(doc):
        a = attrs(m.group(0))
        end = element_end(doc, m.start(), m.group(1))
        payload = a.get("videopayload") or a.get("data-videopayload") or ""
        inner = payload
        cm = _CONTAINER_OPEN.search(payload)
        if cm:
            inner = payload[cm.end():]
        e = _embed_from_container(inner, _px(a.get("style", "")), "popup", "", scheme)
        if e:
            found.append((m.start(), end if end > 0 else m.end(), e))
    found.sort(key=lambda t: t[0])
    prev = 0
    for start, end, e in found:
        e.context = context(doc, start, prev)
        prev = end
    return [e for _, _, e in found]


# --------------------------------------------------------------------------- ZIM slots


@dataclass
class Slot:
    form: str                  # "container" or "popup"
    start: int
    end: int
    width: int | None
    context: str
    name: str | None = None    # popups: the file name in the play link
    open_tag: str = ""
    poster_src: str | None = None


def zim_slots(doc: str) -> list[Slot]:
    """Empty player wrappers and pop-up players in a ZIM page, in page order."""
    out = []
    for m in _SLOT.finditer(doc):
        a = attrs(m.group(2))
        open_tag = m.group(0)[:m.group(0).index(">") + 1]
        out.append(Slot("container", m.start(), m.end(), _px(a.get("style", "")),
                        "", open_tag=open_tag))
    for m in _POPUP_OPEN.finditer(doc):
        end = element_end(doc, m.start(), m.group(1))
        if end < 0:
            continue
        body = doc[m.end():end]  # after the opening tag, so its payload attribute is skipped
        name = None
        for h in _HREF.finditer(body):
            base = unquote(posixpath.basename(urlsplit(html.unescape(h.group(3))).path))
            if base:
                name = base.replace(" ", "_")
        im = _IMG_SRC.search(body)
        out.append(Slot("popup", m.start(), end, _px(attrs(m.group(0)).get("style", "")),
                        "", name=name, poster_src=html.unescape(im.group(2)) if im else None))
    out.sort(key=lambda s: s.start)
    cm = _CONTENT_OPEN.search(doc)
    prev = cm.end() if cm and (not out or cm.end() <= out[0].start) else 0
    for s in out:
        s.context = context(doc, s.start, prev)
        prev = s.end
    return out


def _same(x: tuple, y: tuple) -> bool:
    """Same width, and one context ends the other (a page's first player may
    have the page title before it in the ZIM but not in the parsed text)."""
    if x[0] != y[0]:
        return False
    p, q = sorted((x[1], y[1]), key=len)
    return p == q or (len(p) >= 6 and q.endswith(p))


def _lcs(a: list, b: list) -> list[tuple[int, int]]:
    """Index pairs of a longest common subsequence of ``a`` and ``b`` under :func:`_same`."""
    n, m = len(a), len(b)
    if not n or not m:
        return []
    L = [[0] * (m + 1) for _ in range(n + 1)]
    for i in range(n - 1, -1, -1):
        Li, Ln = L[i], L[i + 1]
        for j in range(m - 1, -1, -1):
            Li[j] = Ln[j + 1] + 1 if _same(a[i], b[j]) else max(Ln[j], Li[j + 1])
    out, i, j = [], 0, 0
    while i < n and j < m:
        if _same(a[i], b[j]) and L[i][j] == L[i + 1][j + 1] + 1:
            out.append((i, j))
            i, j = i + 1, j + 1
        elif L[i + 1][j] >= L[i][j + 1]:
            i += 1
        else:
            j += 1
    return out


def align(slots: list[Slot], embeds: list[Embed]) -> list[tuple[int, int]]:
    """Pairs (slot index, embed index)."""
    pairs: list[tuple[int, int]] = []
    # pop-ups: by file name, in order
    used_e: set[int] = set()
    for si, s in enumerate(slots):
        if s.form != "popup":
            continue
        for ei, e in enumerate(embeds):
            if ei not in used_e and e.form == "popup" and s.name and e.name == s.name:
                pairs.append((si, ei))
                used_e.add(ei)
                break
    cs = [i for i, s in enumerate(slots) if s.form == "container"]
    ce = [i for i, e in enumerate(embeds) if e.form == "container"]
    a = [(slots[i].width, slots[i].context) for i in cs]
    b = [(embeds[i].width, embeds[i].context) for i in ce]
    anchors = _lcs(a, b)
    # fill the runs between anchors when they have equal length and widths
    filled = list(anchors)
    prev = (-1, -1)
    for nxt in anchors + [(len(a), len(b))]:
        ga, gb = range(prev[0] + 1, nxt[0]), range(prev[1] + 1, nxt[1])
        if len(ga) == len(gb) and all(a[i][0] == b[j][0] for i, j in zip(ga, gb)):
            filled += list(zip(ga, gb))
        prev = nxt
    pairs += [(cs[i], ce[j]) for i, j in filled]
    return sorted(pairs)


# --------------------------------------------------------------------------- choosing files


def choose_sources(e: Embed, transcodes: tuple[str, ...]) -> list[Source]:
    """The sources a player keeps, in the order the browser tries them.

    Audio: the original when browsers can play it, then the wanted transcodes
    (``mp3`` by default); for an unplayable original (MIDI) the Ogg transcode.

    Video: the largest WebM transcode first, then the original, then any other
    wanted transcodes. An MP4's markup does not say what it holds: UESP labels
    HEVC files as H.264, and Chromium builds without proprietary codecs (Qt
    WebEngine in Kiwix desktop among them) play neither, so the royalty-free
    WebM goes first and the original stays as the fallback.
    """
    orig = [s for s in e.sources if s.transcode is None]
    keep: list[Source] = []

    def push(s: Source) -> None:
        if s not in keep:
            keep.append(s)

    if e.kind == "video":
        webm = [s for s in e.sources if s.transcode and s.mimetype == "video/webm"]
        for s in sorted(webm, key=lambda s: s.bandwidth or 0)[-1:]:
            push(s)
    if orig and orig[0].mimetype in PLAYABLE:
        push(orig[0])
    for s in e.sources:
        if s.transcode and s.transcode in transcodes:
            push(s)
    if e.kind == "audio" and (not keep or (orig and orig[0].mimetype not in PLAYABLE)):
        for s in e.sources:
            if s.transcode == "ogg":
                push(s)
    if not keep:
        keep = e.sources[:1]
    return keep


def entry_name(url: str) -> str:
    name = unquote(posixpath.basename(urlsplit(url).path)) or hashlib.sha1(url.encode()).hexdigest()
    return name.replace(" ", "_")


# --------------------------------------------------------------------------- the run


@dataclass
class PageWork:
    path: str
    title: str
    slots: list[Slot]
    links: list[str] = field(default_factory=list)
    revid: int | None = None
    embeds: list[Embed] = field(default_factory=list)
    pairs: list[tuple[int, int]] = field(default_factory=list)
    error: str | None = None


def page_title(path: str) -> str:
    return unquote(path[2:] if path.startswith("A/") else path).replace(" ", "_")


def _link_target(href: str, scheme: str) -> str | None:
    href = html.unescape(href.strip())
    if href.startswith("//"):
        href = f"{scheme}:{href}"
    if not href.startswith(("http://", "https://")):
        return None
    ext = posixpath.splitext(urlsplit(href).path)[1].lstrip(".").lower()
    return href if ext in LINK_EXTENSIONS else None


def scan_zim(archive, pages: set[str] | None = None, scheme: str = "https") -> list[PageWork]:
    """Pages with player slots or links to media files."""
    front = front_paths(archive)
    out = []
    for e in iter_entries(archive):
        if e.is_redirect:
            continue
        if pages is not None:
            if page_title(e.path) not in pages:
                continue
        elif front and e.path not in front:
            continue
        it = e.get_item()
        if not it.mimetype.startswith("text/html"):
            continue
        doc = bytes(it.content).decode("utf-8", "replace")
        slots = zim_slots(doc)
        # a pop-up's own "Play media" link goes with its player, so it is not a link to rewrite
        links = [t for h in _HREF.finditer(doc)
                 if not any(s.start <= h.start() < s.end for s in slots)
                 and (t := _link_target(h.group(3), scheme))]
        if slots or links:
            out.append(PageWork(e.path, page_title(e.path), slots, sorted(set(links))))
    out.sort(key=lambda w: w.path)
    return out


def _cache_key(s: str) -> str:
    return hashlib.sha1(s.encode("utf-8")).hexdigest()


def fetch_live(work: list[PageWork], client: WikiClient, cache: Path, *, at: str | None,
               scheme: str, log=print) -> None:
    """Parse each page with slots on the wiki, caching the HTML."""
    todo = [w for w in work if w.slots]
    store = cache / "parse"
    store.mkdir(parents=True, exist_ok=True)
    for n, w in enumerate(todo, 1):
        f = store / f"{_cache_key((at or 'latest') + '|' + w.title)}.json"
        if f.exists():
            d = json.loads(f.read_text(encoding="utf-8"))
        else:
            try:
                params = {"action": "parse", "prop": "text|revid", "disableeditsection": "1"}
                oldid = None
                if at:
                    q = client.api({"action": "query", "prop": "revisions", "titles": w.title,
                                    "rvlimit": "1", "rvdir": "older", "rvprop": "ids",
                                    "rvstart": at, "redirects": "1"})
                    for pg in q.get("query", {}).get("pages", []):
                        for r in pg.get("revisions", []):
                            oldid = r.get("revid")
                if oldid:
                    params["oldid"] = str(oldid)
                else:
                    params["page"] = w.title
                    params["redirects"] = "1"
                p = client.api(params)["parse"]
                d = {"revid": p.get("revid"), "html": p.get("text", "")}
            except ZimRoseError as e:
                w.error = str(e)
                continue
            tmp = f.with_suffix(".part")
            tmp.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
            tmp.replace(f)
        w.revid = d.get("revid")
        w.embeds = live_embeds(d.get("html", ""), scheme)
        w.pairs = align(w.slots, w.embeds)
        if n % 25 == 0 or n == len(todo):
            log(f"  {n}/{len(todo)} pages parsed")


@dataclass
class FileJob:
    url: str
    path: str                  # entry path in the new ZIM
    mimetype: str
    name: str | None = None    # wiki file name, for originals
    expect_size: int | None = None
    sha1: str | None = None
    estimate: int = 0
    cached: Path | None = None
    error: str | None = None
    sha1_differs: bool = False


def plan_files(work: list[PageWork], transcodes: tuple[str, ...], prefix: str,
               file_hosts: set[str], links: bool) -> tuple[dict[str, FileJob], dict]:
    """Every file to fetch, keyed by URL, and the per-page choice of sources."""
    jobs: dict[str, FileJob] = {}
    taken: dict[str, str] = {}

    def job(url: str, mimetype: str, name: str | None = None, estimate: int = 0) -> FileJob:
        if url in jobs:
            return jobs[url]
        base = entry_name(url)
        path = prefix + base
        if taken.get(path, url) != url:
            path = f"{prefix}{_cache_key(url)[:8]}-{base}"
        taken[path] = url
        jobs[url] = FileJob(url, path, mimetype, name, estimate=estimate)
        return jobs[url]

    chosen: dict[tuple[str, int], list[Source]] = {}
    for w in work:
        for ei, e in enumerate(w.embeds):
            keep = choose_sources(e, transcodes)
            chosen[(w.path, ei)] = keep
            for s in keep:
                est = int((s.bandwidth or 0) * (e.duration or 0) / 8)
                job(s.url, s.mimetype, e.name if s.transcode is None else None, est)
                file_hosts.add(urlsplit(s.url).hostname or "")
            if e.kind == "video" and e.poster and e.form == "container":
                job(e.poster, mime_of("", e.poster))
    if links:
        for w in work:
            w.links = [u for u in w.links if (urlsplit(u).hostname or "") in file_hosts]
            for u in w.links:
                job(u, mime_of("", u), entry_name(u))
    else:
        for w in work:
            w.links = []
    return jobs, {"chosen": chosen}


def lookup_originals(jobs: dict[str, FileJob], client: WikiClient, cache: Path) -> None:
    """Fill in the wiki's size and SHA-1 for originals, caching the answers."""
    store = cache / "imageinfo.json"
    known: dict[str, dict | None] = json.loads(store.read_text(encoding="utf-8")) if store.exists() else {}
    want = sorted({j.name for j in jobs.values() if j.name and j.name not in known})
    for i in range(0, len(want), 50):
        chunk = want[i:i + 50]
        found = client.imageinfo(chunk)
        for n in chunk:
            known[n] = found.get(n)
        tmp = store.with_suffix(".part")
        tmp.write_text(json.dumps(known, ensure_ascii=False), encoding="utf-8")
        tmp.replace(store)
    for j in jobs.values():
        ii = known.get(j.name) if j.name else None
        if not ii:
            continue
        live = ii.get("url", "")
        if live.startswith("//"):
            live = "https:" + live
        # only the original itself carries the wiki's size and checksum
        if urlsplit(live).path == urlsplit(j.url).path:
            j.expect_size, j.sha1 = ii.get("size"), ii.get("sha1")
            j.estimate = j.expect_size or j.estimate
            if ii.get("mime"):
                j.mimetype = ii["mime"]


def file_path(cache: Path, j: FileJob) -> Path:
    return cache / "files" / _cache_key(j.url)


def budget(jobs: dict[str, FileJob], cache: Path) -> dict:
    """What the download costs: files already cached, and the bytes still to fetch."""
    pend = {u: pending_bytes(file_path(cache, j), j.estimate, j.expect_size) for u, j in jobs.items()}
    cached = [u for u, j in jobs.items()
              if pend[u] == 0 and file_path(cache, j).exists()]
    return {"cached_files": len(cached), "new_files": len(jobs) - len(cached),
            "new_bytes": sum(pend.values())}


def download_all(jobs: dict[str, FileJob], client: WikiClient, cache: Path, *,
                 max_bytes: int | None, log=print) -> None:
    b = budget(jobs, cache)
    if max_bytes is not None and b["new_bytes"] > max_bytes:
        raise ZimRoseError(f"the files not yet in the cache add up to about "
                           f"{b['new_bytes'] / 1e6:.1f} MB, over the --max-mb limit of "
                           f"{max_bytes / 1e6:.1f} MB")
    log(f"{len(jobs)} files: {b['cached_files']} already in the cache, {b['new_files']} to "
        f"download (about {b['new_bytes'] / 1e6:.1f} MB)")
    for n, j in enumerate(sorted(jobs.values(), key=lambda j: j.url), 1):
        dest = file_path(cache, j)
        try:
            client.download(j.url, dest, expect_size=j.expect_size)
        except (ZimRoseError, OSError) as e:  # one bad file never stops the run
            j.error = str(e)
            continue
        data = dest.read_bytes()
        if not data:
            j.error = "empty file"
        elif data[:256].lstrip().lower().startswith((b"<!doctype html", b"<html")):
            j.error = "the server answered with a web page"
        elif j.expect_size is not None and len(data) != j.expect_size:
            j.error = f"{len(data)} bytes, the wiki says {j.expect_size}"
        else:
            j.cached = dest
            if j.sha1 and hashlib.sha1(data).hexdigest() != j.sha1:
                j.sha1_differs = True
        if n % 25 == 0 or n == len(jobs):
            log(f"  {n}/{len(jobs)} files, {sum(1 for x in jobs.values() if x.error)} failed, "
                f"{client.retried} retries so far")


def _player(e: Embed, srcs: list[tuple[str, str]], width: int | None, poster: str | None,
            page: str) -> str:
    style = f"width:{width}px" if width else ""
    if e.kind == "video":
        h = _px(e.style, _HEIGHT)
        if h and not width:
            style += f";height:{h}px"
        elif width:
            style += ";height:auto"
    attrs_ = ['controls=""', 'preload="none"']
    if style:
        attrs_.append(f'style="{html.escape(style.strip(";"))}"')
    if poster:
        attrs_.append(f'poster="{html.escape(poster)}"')
    attrs_.append(f'data-mwtitle="{html.escape(e.name)}"')
    sources = "".join(f'<source src="{html.escape(relative_href(page, p))}" type="{html.escape(t)}"/>'
                      for p, t in srcs)
    fallback = (f'<a href="{html.escape(relative_href(page, srcs[0][0]))}">'
                f'{html.escape(e.name.replace("_", " "))}</a>')
    return f"<{e.kind} {' '.join(attrs_)}>{sources}{fallback}</{e.kind}>"


def _fallback_at(doc: str) -> int:
    m = _CONTENT_OPEN.search(doc)
    if m:
        end = element_end(doc, m.start(), "div")
        if end > 0:
            return end - len("</div>")
    i = doc.lower().rfind("</body>")
    return i if i >= 0 else len(doc)


def rewrite_page(doc: str, w: PageWork, chosen, jobs: dict[str, FileJob],
                 scheme: str = "https") -> tuple[str, Counter, set[str]]:
    """The page with players put back, its counts, and the entry paths it now uses."""
    st = Counter()
    used: set[str] = set()
    edits: list[tuple[int, int, str]] = []
    paired_e = {ei for _, ei in w.pairs}

    def srcs_for(ei: int) -> list[tuple[str, str]]:
        out = []
        for s in chosen[(w.path, ei)]:
            j = jobs.get(s.url)
            if j and j.cached:
                out.append((j.path, j.mimetype if j.mimetype in PLAYABLE else s.mimetype))
                used.add(j.path)
        return out

    for si, ei in w.pairs:
        s, e = w.slots[si], w.embeds[ei]
        srcs = srcs_for(ei)
        if not srcs:
            st["players_without_files"] += 1
            continue
        if s.form == "container":
            poster = None
            if e.poster and jobs.get(e.poster) and jobs[e.poster].cached:
                poster = relative_href(w.path, jobs[e.poster].path)
                used.add(jobs[e.poster].path)
            player = _player(e, srcs, s.width or e.width, poster, w.path)
            close = "</span>" if s.open_tag.lower().startswith("<span") else "</div>"
            edits.append((s.start, s.end, s.open_tag + player + close))
        else:
            # the ZIM's own poster image, its src already relative to this page
            player = _player(e, srcs, s.width, s.poster_src, w.path)
            edits.append((s.start, s.end,
                          f'<div class="mediaContainer" style="width:{s.width}px">{player}</div>'
                          if s.width else f'<div class="mediaContainer">{player}</div>'))
        st["inserted"] += 1
    extra = []
    for ei, e in enumerate(w.embeds):
        if ei in paired_e:
            continue
        srcs = srcs_for(ei)
        if not srcs:
            st["players_without_files"] += 1
            continue
        extra.append(f'<li><div class="mediaContainer">{_player(e, srcs, e.width, None, w.path)}'
                     f'</div></li>')
        st["fallback"] += 1
    spans = [(w.slots[si].start, w.slots[si].end) for si, _ in w.pairs]
    linked: set[str] = set()
    for h in _HREF.finditer(doc):
        if any(a <= h.start() < b for a, b in spans):
            continue  # inside a player being replaced
        t = _link_target(h.group(3), scheme)
        if t is None or t not in w.links:
            continue
        j = jobs.get(t)
        if j and j.cached:
            edits.append((h.start(3), h.end(3), html.escape(relative_href(w.path, j.path))))
            used.add(j.path)
            linked.add(t)
    # counted per linked file, as w.links (and the plan's media_links) are
    st["links"] = len(linked)
    st["links_without_files"] = len(set(w.links) - linked)
    if extra:
        at = _fallback_at(doc)
        edits.append((at, at, '<h2 id="zimrose-media">Media</h2><ul class="zimrose-media">'
                      + "".join(extra) + "</ul>"))
    for start, end, new in sorted(edits, key=lambda t: t[0], reverse=True):
        doc = doc[:start] + new + doc[end:]
    return doc, st, used


def zim_date(archive) -> str | None:
    d = metadata_text(archive, "Date").strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", d):
        return d + "T23:59:59Z"
    return None


def hydrate_media(base, out, *, api: str, user_agent: str, cache: Path, delay: float = 1.0,
                  at: str = "zim-date", transcodes: tuple[str, ...] = ("mp3",),
                  prefix: str = "_assets_/media/", file_hosts: tuple[str, ...] = (),
                  links: bool = True, pages: set[str] | None = None, plan: bool = False,
                  max_mb: float | None = None, manifest=None, report: Path | None = None,
                  client: WikiClient | None = None, log=print) -> Manifest | dict:
    client = client or WikiClient(api, user_agent, delay=delay, log=log)
    scheme = urlsplit(api).scheme or "https"
    cache = Path(cache)
    cache.mkdir(parents=True, exist_ok=True)
    archive = open_archive(base)
    when = zim_date(archive) if at == "zim-date" else (None if at == "latest" else at)
    if at == "zim-date" and when is None:
        log("the ZIM has no Date metadata; parsing the current revisions")
    work = scan_zim(archive, pages, scheme)
    log(f"{sum(len(w.slots) for w in work)} player slots on "
        f"{sum(1 for w in work if w.slots)} pages")
    fetch_live(work, client, cache, at=when, scheme=scheme, log=log)
    hosts = {h.lower() for h in file_hosts}
    jobs, ch = plan_files(work, transcodes, prefix, hosts, links)
    log(f"{sum(len(w.links) for w in work)} links to media files on the file hosts, on "
        f"{sum(1 for w in work if w.links)} pages")
    lookup_originals(jobs, client, cache)
    cost = budget(jobs, cache)
    summary = {
        "pages_with_slots": sum(1 for w in work if w.slots),
        "slots": sum(len(w.slots) for w in work),
        "live_players": sum(len(w.embeds) for w in work),
        "paired": sum(len(w.pairs) for w in work),
        "to_fallback": sum(len(w.embeds) - len(w.pairs) for w in work),
        "slots_left_empty": sum(len(w.slots) - len(w.pairs) for w in work),
        "pages_failed": sum(1 for w in work if w.error),
        "media_links": sum(len(w.links) for w in work),
        "files": len(jobs),
        "estimated_mb": round(sum(j.estimate for j in jobs.values()) / 1e6, 1),
        "cached_files": cost["cached_files"],
        "estimated_new_mb": round(cost["new_bytes"] / 1e6, 1),
        "parsed_at": when or "latest",
    }
    if report:
        report.write_text(json.dumps({
            "summary": summary,
            "pages": [{"path": w.path, "revid": w.revid, "error": w.error,
                       "slots": [asdict(s) for s in w.slots],
                       "embeds": [asdict(e) for e in w.embeds], "pairs": w.pairs,
                       "links": w.links} for w in work],
            "files": [asdict(j) | {"cached": str(j.cached) if j.cached else None}
                      for j in jobs.values()]}, indent=1, default=str), encoding="utf-8")
    if plan:
        return summary
    del archive
    download_all(jobs, client, cache,
                 max_bytes=int(max_mb * 1e6) if max_mb is not None else None, log=log)
    totals = Counter()
    per_page = {}
    with CopyPass(base, out, manifest=manifest) as p:
        used: set[str] = set()
        for w in work:
            if not (w.embeds or w.links):
                if w.slots:
                    per_page[w.path] = {"slots": len(w.slots), "live": 0, "inserted": 0,
                                        "fallback": 0, "left_empty": len(w.slots),
                                        **({"error": w.error} if w.error else {})}
                continue
            doc = bytes(p.archive.get_entry_by_path(w.path).get_item().content).decode("utf-8", "replace")
            new, st, uses = rewrite_page(doc, w, ch["chosen"], jobs, scheme)
            if new != doc:
                p.replace(w.path, new.encode("utf-8"))
                used |= uses
            totals.update(st)
            per_page[w.path] = {"slots": len(w.slots), "live": len(w.embeds),
                                "inserted": st["inserted"], "fallback": st["fallback"],
                                "left_empty": len(w.slots) - st["inserted"],
                                "links": st["links"], "revid": w.revid}
        added = 0
        videos = any(j.mimetype.startswith("video/") and j.path in used and j.cached
                     for j in jobs.values())
        for j in sorted(jobs.values(), key=lambda j: j.path):
            if not j.cached:
                continue
            if j.path not in used:  # only files a changed page now refers to go in
                continue
            if p.has(j.path):
                continue
            p.add(j.path, j.cached, j.mimetype)
            added += 1
        if added or used:
            p.mark_hydrated(videos=videos)
        p.notes["hydrate_media"] = {
            **summary, "files_added": added, "inserted": totals["inserted"],
            "fallback": totals["fallback"], "links_rewritten": totals["links"],
            "links_without_files": totals["links_without_files"],
            "players_without_files": totals["players_without_files"],
            "failed_downloads": [{"url": j.url, "error": j.error} for j in jobs.values() if j.error],
            "sha1_differs": [j.url for j in jobs.values() if j.sha1_differs],
            "transcodes": list(transcodes), "pages": per_page}
    log(f"media: {totals['inserted']} players put back, {totals['fallback']} in a Media "
        f"section, {totals['links']} links rewritten, {added} files added"
        + (f", {sum(1 for j in jobs.values() if j.error)} downloads failed"
           if any(j.error for j in jobs.values()) else ""))
    return p.manifest


# --------------------------------------------------------------------------- CLI


def add_arguments(p: argparse.ArgumentParser) -> None:
    p.add_argument("base", help="the ZIM to read")
    p.add_argument("out", nargs="?", help="the ZIM to write (not needed with --plan)")
    p.add_argument("--api", required=True, help="the wiki's api.php address")
    p.add_argument("--user-agent", required=True,
                   help="identifies you to the wiki; must include an e-mail address or URL")
    p.add_argument("--cache", required=True, type=Path,
                   help="folder for parsed pages and downloaded files; reruns resume from it")
    p.add_argument("--at", default="zim-date",
                   help="which revision to parse: zim-date (default), latest, or an ISO time")
    p.add_argument("--transcodes", default="mp3",
                   help="transcode keys to keep beside the original, comma-separated "
                   "(default mp3; '' for none; e.g. mp3,ogg,480p.webm)")
    p.add_argument("--prefix", default="_assets_/media/",
                   help="where the files go (default _assets_/media/)")
    p.add_argument("--file-host", action="append", default=[], metavar="HOST",
                   help="host whose media and PDF links are fetched (repeatable; the hosts "
                   "of the players' files are added on their own)")
    p.add_argument("--no-links", action="store_true", help="leave links to media files alone")
    p.add_argument("--page", action="append", metavar="TITLE",
                   help="only this page (repeatable), for a pilot")
    p.add_argument("--delay", type=float, default=1.0, help="seconds between requests (default 1.0)")
    p.add_argument("--max-mb", type=float, help="refuse to start if the files not yet in the cache add up to more than this")
    p.add_argument("--plan", action="store_true",
                   help="parse and report, without downloading files or writing")
    p.add_argument("--report", type=Path, help="write the per-page and per-file table as JSON here")
    p.add_argument("--manifest", help="where to write the manifest (default: OUT.manifest.json)")


def run(args: argparse.Namespace) -> int:
    def log(msg: str) -> None:
        print(msg, file=sys.stderr)

    if not args.plan and not args.out:
        raise ZimRoseError("give an output ZIM, or --plan to only report")
    tc = tuple(t.strip() for t in args.transcodes.split(",") if t.strip())
    pages = {t.replace(" ", "_") for t in args.page} if args.page else None
    res = hydrate_media(args.base, args.out, api=args.api, user_agent=args.user_agent,
                        cache=args.cache, delay=args.delay, at=args.at, transcodes=tc,
                        prefix=args.prefix, file_hosts=tuple(args.file_host),
                        links=not args.no_links, pages=pages, plan=args.plan,
                        max_mb=args.max_mb, manifest=args.manifest, report=args.report, log=log)
    if args.plan:
        print(json.dumps(res, indent=1))
        return 0
    log(f"wrote {args.out}")
    return 0

"""``zimrose hydrate warc-images``: add images recovered from WARC files.

The reading and the pass here also serve ``zimrose hydrate warc``, which
recovers any file type (audio, video, PDF, fonts...); ``warc-images`` is that
command limited to ``image/`` types, kept under its 0.2 name.

For a ZIM built from a crawl (zimit/warc2zim, or a copy made from WARCs) that
is missing images the crawl did fetch: say the conversion was run on part of
the WARCs, or a WARC was damaged when the crawler stopped. Each WARC is read
leniently: a ``.warc.gz`` is read one gzip member at a time, and a damaged
member is skipped by resynchronising on the next member, so one bad write
does not lose the rest of the file.

Kept are HTTP 200 responses (or a 206 that holds the whole file) with an
``image/`` content type whose payload is complete (the length matches; chunked and gzip transfer encodings are
decoded). A revisit record reuses the payload of the response it points to.
Each image goes to the path warc2zim gives a URL: the URL without its scheme
and port (``www.example.org/images/a.png``, query kept). An entry that already
exists is left alone.

``--match`` limits it to URLs a regular expression finds. With
``--referenced-only``, an image is added only if some page or style sheet in
the ZIM refers to its path, so no file goes in that nothing uses.

The base and the WARCs are only read. The manifest lists the entries added;
its notes count what was found and why responses were skipped.
"""

from __future__ import annotations

import argparse
import html
import mmap
import os
import re
import sys
import tempfile
import zlib
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from zimrose.zimio import (CopyPass, Manifest, ZimRoseError, iter_entries, resolve_href,
                           zimit_marker)

GZIP_MAGIC = b"\x1f\x8b\x08"
_CHUNK = 1 << 20
_WARC_HEAD = re.compile(rb"WARC/1\.[01]\r\n(.*?)\r\n\r\n", re.S)


# --------------------------------------------------------------------------- reading WARCs


@dataclass
class ReadStats:
    records: int = 0
    damaged_members: int = 0
    skipped_bytes: int = 0


def gzip_members(path: str | os.PathLike, stats: ReadStats | None = None):
    """Decompressed gzip members of ``path``, skipping damaged ones."""
    stats = stats or ReadStats()
    with open(path, "rb") as f:
        if os.fstat(f.fileno()).st_size == 0:
            return
        with mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as mm:
            n, pos = len(mm), 0
            while pos < n:
                if mm[pos:pos + 3] != GZIP_MAGIC:
                    nxt = mm.find(GZIP_MAGIC, pos + 1)
                    stats.skipped_bytes += (nxt if nxt >= 0 else n) - pos
                    if nxt < 0:
                        return
                    pos = nxt
                    continue
                do = zlib.decompressobj(31)
                parts, p, ok = [], pos, True
                try:
                    while not do.eof and p < n:
                        chunk = mm[p:p + _CHUNK]
                        parts.append(do.decompress(chunk))
                        p += len(chunk)
                except zlib.error:
                    ok = False
                if ok and do.eof:
                    yield b"".join(parts)
                    pos = p - len(do.unused_data)
                else:
                    stats.damaged_members += 1
                    nxt = mm.find(GZIP_MAGIC, pos + 1)
                    if nxt < 0:
                        return
                    stats.skipped_bytes += nxt - pos
                    pos = nxt


def split_records(buf) -> Iterator[bytes]:
    """Raw records in ``buf``, which holds one or more uncompressed WARC records."""
    pos, n = 0, len(buf)
    while pos < n:
        start = buf.find(b"WARC/1.", pos)
        if start < 0:
            return
        end = buf.find(b"\r\n\r\n", start)
        if end < 0:
            return
        m = re.search(rb"(?im)^content-length:[ \t]*(\d+)", buf[start:end])
        if not m:
            pos = start + 1
            continue
        stop = end + 4 + int(m.group(1))
        yield bytes(buf[start:stop])
        pos = stop


def warc_records(path: str | os.PathLike, stats: ReadStats | None = None):
    """Raw records of a WARC, compressed or not, read leniently."""
    stats = stats or ReadStats()
    path = Path(path)
    if path.name.endswith(".gz"):
        for member in gzip_members(path, stats):
            yield from split_records(member)
        return
    with open(path, "rb") as f:
        if os.fstat(f.fileno()).st_size == 0:
            return
        with mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as mm:
            yield from split_records(mm)


def parse_record(rec: bytes) -> tuple[dict | None, bytes | None]:
    """WARC headers (lower-case keys) and block of one record."""
    m = _WARC_HEAD.match(rec)
    if not m:
        return None, None
    h = {}
    for line in m.group(1).split(b"\r\n"):
        k, _, v = line.partition(b":")
        h[k.strip().lower().decode("ascii", "replace")] = v.strip().decode("utf-8", "replace")
    try:
        n = int(h.get("content-length", "-1"))
    except ValueError:
        n = -1
    body = rec[m.end():]
    return h, (body[:n] if n >= 0 else body)


def _dechunk(data: bytes) -> bytes | None:
    out, pos = [], 0
    while True:
        eol = data.find(b"\r\n", pos)
        if eol < 0:
            return None
        try:
            size = int(data[pos:eol].split(b";", 1)[0].strip(), 16)
        except ValueError:
            return None
        if size == 0:
            return b"".join(out)
        start = eol + 2
        if start + size > len(data):
            return None
        out.append(data[start:start + size])
        pos = start + size + 2


def split_http(body: bytes) -> tuple[int | None, dict, bytes]:
    """Status, headers (lower-case keys) and payload of an HTTP response block."""
    i = body.find(b"\r\n\r\n")
    if i < 0 or not body.startswith(b"HTTP/"):
        return None, {}, b""
    head = body[:i].decode("latin-1")
    try:
        status = int(head.split(" ", 2)[1])
    except (IndexError, ValueError):
        return None, {}, b""
    hdrs = {}
    for line in head.split("\r\n")[1:]:
        if ":" in line:
            k, v = line.split(":", 1)
            hdrs[k.strip().lower()] = v.strip()
    return status, hdrs, body[i + 4:]


def decode_payload(hdrs: dict, payload: bytes) -> tuple[bytes | None, str]:
    """The image bytes, or None and the reason they cannot be used."""
    te = hdrs.get("transfer-encoding", "").lower()
    if te:
        if te != "chunked":
            return None, f"transfer-encoding {te}"
        payload = _dechunk(payload)
        if payload is None:
            return None, "broken chunked payload"
    elif "content-length" in hdrs:
        try:
            if int(hdrs["content-length"]) != len(payload):
                return None, "length mismatch"
        except ValueError:
            pass
    ce = hdrs.get("content-encoding", "").lower()
    if ce in ("gzip", "x-gzip", "deflate"):
        try:
            payload = zlib.decompress(payload, 47 if "gzip" in ce else 15)
        except zlib.error:
            try:
                payload = zlib.decompress(payload, -15)
            except zlib.error:
                return None, f"broken {ce} payload"
    elif ce and ce != "identity":
        return None, f"content-encoding {ce}"
    return payload, ""


def zim_path_for_url(url: str, marker: str = "") -> str:
    """The entry path warc2zim gives ``url``: no scheme, no port, query kept,
    after the replay ``marker`` the ZIM uses (``-/`` from warc2zim 2.4 on)."""
    u = urlsplit(url)
    host = (u.hostname or "")
    path = marker + host + (u.path or "/")
    if u.query:
        path += "?" + u.query
    return path


# --------------------------------------------------------------------------- the pass


@dataclass
class Found:
    mimetype: str
    file: Path
    size: int


@dataclass
class Harvest:
    found: dict[str, Found] = field(default_factory=dict)
    skipped: Counter = field(default_factory=Counter)
    read: ReadStats = field(default_factory=ReadStats)


def warc_files(items) -> list[Path]:
    out = []
    for w in items:
        w = Path(w)
        if w.is_dir():
            out += sorted(x for x in w.rglob("*") if x.name.endswith((".warc", ".warc.gz")))
        elif w.is_file():
            out.append(w)
        else:
            raise ZimRoseError(f"no such WARC: {w}")
    if not out:
        raise ZimRoseError("no WARC files given")
    return out


IMAGES = ("image/",)
MEDIA = ("image/", "audio/", "video/", "application/ogg", "application/pdf", "font/",
         "application/font-woff", "application/x-font-woff")
"""The default of ``hydrate warc``: files warc2zim stores as they are. Pages,
style sheets and scripts are left out because warc2zim rewrites them for
replay, and a raw copy from the WARC would not work in the ZIM."""


def mime_wanted(ctype: str, mimes: tuple[str, ...] | None) -> bool:
    """Whether ``ctype`` is one of ``mimes`` (prefixes such as ``audio/`` or whole
    types such as ``application/pdf``); None means every type."""
    if mimes is None:
        return True
    return any(ctype == m or (m.endswith("/") and ctype.startswith(m)) for m in mimes)


_RANGE = re.compile(r"bytes\s+0-(\d+)/(\d+)", re.I)


def whole_range(hdrs: dict) -> bool:
    """A 206 answer that nonetheless holds the whole file (``bytes 0-N/N+1``), as
    crawlers often record for audio and video."""
    m = _RANGE.match(hdrs.get("content-range", "").strip())
    return bool(m) and int(m.group(1)) + 1 == int(m.group(2))


def harvest(files: list[Path], spool: Path, match: re.Pattern | None = None,
            mimes: tuple[str, ...] | None = IMAGES) -> Harvest:
    """Payloads of the wanted types found in ``files``, written to ``spool``."""
    h = Harvest()
    by_digest: dict[str, Found] = {}
    revisits: list[tuple[str, str]] = []
    n = 0
    for f in files:
        for rec in warc_records(f, h.read):
            hd, body = parse_record(rec)
            if not hd:
                continue
            h.read.records += 1
            kind, uri = hd.get("warc-type"), hd.get("warc-target-uri", "")
            if uri.startswith("<") and uri.endswith(">"):
                uri = uri[1:-1]
            if not uri.startswith(("http://", "https://")):
                continue
            if match is not None and not match.search(uri):
                continue
            if kind == "revisit":
                revisits.append((uri, hd.get("warc-payload-digest", "")))
                continue
            if kind != "response":
                continue
            status, hdrs, payload = split_http(body)
            ctype = hdrs.get("content-type", "").split(";")[0].strip().lower()
            if status is None:
                h.skipped["not an HTTP response"] += 1
                continue
            if not mime_wanted(ctype, mimes):
                continue
            if status != 200 and not (status == 206 and whole_range(hdrs)):
                h.skipped[f"HTTP {status}"] += 1
                continue
            data, why = decode_payload(hdrs, payload)
            if data is None:
                h.skipped[why] += 1
                continue
            if not data:
                h.skipped["empty"] += 1
                continue
            if uri in h.found:
                continue
            n += 1
            dest = spool / f"{n}.bin"
            dest.write_bytes(data)
            h.found[uri] = Found(ctype, dest, len(data))
            digest = hd.get("warc-payload-digest")
            if digest:
                by_digest.setdefault(digest, h.found[uri])
    for uri, digest in revisits:
        ref = by_digest.get(digest)
        if ref and uri not in h.found:
            h.found[uri] = ref
    return h


_REFS = re.compile(r"""(?:\b(?:src|href|poster|data-src|data)\s*=\s*(["'])(.*?)\1)"""
                   r"""|(?:url\(\s*(["']?)([^"')]+)\3\s*\))""", re.I | re.S)
_SRCSET = re.compile(r"""\bsrcset\s*=\s*(["'])(.*?)\1""", re.I | re.S)


def referenced_paths(archive) -> set[str]:
    """Entry paths that pages and style sheets refer to."""
    out = set()
    for e in iter_entries(archive):
        if e.is_redirect:
            continue
        it = e.get_item()
        if not it.mimetype.startswith(("text/html", "text/css")):
            continue
        text = bytes(it.content).decode("utf-8", "replace")
        refs = [m.group(2) if m.group(2) is not None else m.group(4) for m in _REFS.finditer(text)]
        for m in _SRCSET.finditer(text):
            refs += [c.strip().split(" ")[0] for c in m.group(2).split(",")]
        for r in refs:
            p = resolve_href(e.path, html.unescape(r or "").strip())
            if p:
                out.add(p)
    return out


def hydrate_warc(base, out, warcs, *, mimes: tuple[str, ...] | None = MEDIA,
                 match: str | None = None, referenced_only: bool = False, manifest=None,
                 note: str = "hydrate_warc", label: str = "warc", log=print) -> Manifest:
    """Add the files of the wanted types that the WARCs hold and the ZIM lacks."""
    try:
        rx = re.compile(match) if match else None
    except re.error as e:
        raise ZimRoseError(f"bad regular expression {match!r}: {e}") from None
    files = warc_files(warcs)
    with tempfile.TemporaryDirectory(prefix="zimrose-warc-") as spool:
        h = harvest(files, Path(spool), rx, mimes)
        p = CopyPass(base, out, manifest=manifest)
        refs = referenced_paths(p.archive) if referenced_only else None
        marker = zimit_marker(p.archive)
        st = Counter()
        by_type = Counter()
        added_bytes = 0
        for uri, f in sorted(h.found.items()):
            path = zim_path_for_url(uri, marker)
            if p.has(path):
                st["already in the ZIM"] += 1
                continue
            if refs is not None and path not in refs:
                st["not referenced"] += 1
                continue
            p.add(path, f.file, f.mimetype, title="")
            st["added"] += 1
            by_type[f.mimetype.split("/")[0]] += 1
            added_bytes += f.size
        if st["added"]:
            p.mark_hydrated(pictures=bool(by_type["image"]), videos=bool(by_type["video"]))
        p.notes[note] = {
            "mime": list(mimes) if mimes is not None else "all",
            "warcs": len(files), "records": h.read.records,
            "damaged_gzip_members": h.read.damaged_members,
            "skipped_bytes": h.read.skipped_bytes, "files_found": len(h.found),
            "added_bytes": added_bytes, "added_by_type": dict(by_type), **dict(st),
            "responses_skipped": dict(h.skipped)}
        if note == "hydrate_warc_images":
            p.notes[note]["images_found"] = len(h.found)
        m = p.run()
    what = "images" if mimes == IMAGES else "files"
    log(f"{label}: {len(h.found)} {what} found in {len(files)} WARCs, "
        f"{st['added']} added, {st['already in the ZIM']} already in the ZIM"
        + (f", {st['not referenced']} not referenced" if referenced_only else "")
        + (f"; {h.read.damaged_members} damaged gzip members skipped"
           if h.read.damaged_members else ""))
    return m


def hydrate_warc_images(base, out, warcs, *, match: str | None = None,
                        referenced_only: bool = False, manifest=None, log=print) -> Manifest:
    """``hydrate warc-images``: :func:`hydrate_warc` limited to images."""
    return hydrate_warc(base, out, warcs, mimes=IMAGES, match=match,
                        referenced_only=referenced_only, manifest=manifest,
                        note="hydrate_warc_images", label="warc-images", log=log)


def add_arguments(sp: argparse.ArgumentParser) -> None:
    sp.add_argument("base", help="the ZIM to read")
    sp.add_argument("out", help="the ZIM to write")
    sp.add_argument("warcs", nargs="+", help="WARC files (.warc or .warc.gz) or folders of them")
    sp.add_argument("--manifest", help="where to write the manifest (default: OUT.manifest.json)")
    sp.add_argument("--match", metavar="REGEX", help="only URLs this regular expression finds")
    sp.add_argument("--referenced-only", action="store_true",
                    help="add only files that a page or style sheet in the ZIM refers to")


def run(args: argparse.Namespace) -> int:
    hydrate_warc_images(args.base, args.out, args.warcs, match=args.match,
                        referenced_only=args.referenced_only, manifest=args.manifest,
                        log=lambda s: print(s, file=sys.stderr))
    print(f"wrote {args.out}", file=sys.stderr)
    return 0

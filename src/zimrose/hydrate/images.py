"""``zimrose hydrate images``: bring in the wiki's original images.

Scrapers store a thumbnail of most images, often recompressed. This command
finds the images whose original on the wiki is larger, fetches the originals
politely into a cache, and writes a new ZIM in one of two ways:

``--mode replace``
    The original replaces the thumbnail at the same path, so pages show it
    as they are. The page's own width and height attributes keep the layout.
    Only raster originals whose dimensions match the wiki's are used.

``--mode full``
    The thumbnail stays and the original is added under ``_assets_/full/``
    (``--full-prefix``), for the full-size viewer page that
    ``zimrose graft viewer`` adds. Vector originals (SVG) are kept too.

The run has three stages, each resumable from the cache folder:

1. scan the ZIM's images and look up each one's live file information
   (``imageinfo.json`` in the cache);
2. download every original that is larger than the ZIM's copy
   (``originals/<sha1>``);
3. write the new ZIM and its manifest.

``--plan`` stops after the first stage and prints what would be fetched.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import re
import sys
from dataclasses import asdict, dataclass
from pathlib import Path

from zimrose.wiki import WikiClient, file_name_candidates
from zimrose.zimio import CopyPass, Manifest, ZimRoseError, iter_entries, open_archive

RASTER = ("image/jpeg", "image/png", "image/gif", "image/webp", "image/avif", "image/bmp",
          "image/tiff")


@dataclass
class ImageRow:
    path: str
    mimetype: str
    size: int
    width: int | None
    height: int | None
    candidates: list[str]
    name: str | None = None          # the wiki's file name, once resolved
    url: str | None = None
    orig_width: int | None = None
    orig_height: int | None = None
    orig_size: int | None = None
    orig_mime: str | None = None
    sha1: str | None = None

    @property
    def larger(self) -> bool:
        if not self.url or not self.orig_width or not self.orig_height:
            return False
        if self.orig_mime == "image/svg+xml":
            return True  # vector: always more than its raster thumbnail
        if not self.width or not self.height:
            return False
        return self.orig_width * self.orig_height > self.width * self.height


def image_size(data: bytes) -> tuple[int, int] | None:
    from PIL import Image

    try:
        with Image.open(io.BytesIO(data)) as im:
            return im.size
    except Exception:
        return None


def scan(archive, prefix: str = "_assets_/", exclude: str | None = None) -> list[ImageRow]:
    """Every raster image under ``prefix``, with its stored dimensions."""
    skip = re.compile(exclude) if exclude else None
    rows = []
    for e in iter_entries(archive):
        if e.is_redirect or not e.path.startswith(prefix):
            continue
        if skip and skip.search(e.path):
            continue
        it = e.get_item()
        if it.mimetype not in RASTER:
            continue
        data = bytes(it.content)
        wh = image_size(data)
        rows.append(ImageRow(e.path, it.mimetype, len(data), *(wh or (None, None)),
                             candidates=file_name_candidates(e.path)))
    rows.sort(key=lambda r: r.path)
    return rows


def resolve(rows: list[ImageRow], client: WikiClient, cache: Path, log=print) -> None:
    """Fill in each row's live file information, caching the API answers."""
    store = cache / "imageinfo.json"
    known: dict[str, dict | None] = {}
    if store.exists():
        known = json.loads(store.read_text(encoding="utf-8"))
    want = [n for r in rows for n in r.candidates if n not in known]
    want = list(dict.fromkeys(want))
    if want:
        log(f"looking up {len(want)} file names on {client.api_url}")
        for i in range(0, len(want), 500):
            chunk = want[i:i + 500]
            found = client.imageinfo(chunk)
            for n in chunk:
                known[n] = found.get(n)
            cache.mkdir(parents=True, exist_ok=True)
            tmp = store.with_suffix(".part")
            tmp.write_text(json.dumps(known, ensure_ascii=False), encoding="utf-8")
            tmp.replace(store)
    for r in rows:
        for n in r.candidates:
            ii = known.get(n)
            if ii:
                r.name, r.url = n, ii.get("url")
                r.orig_width, r.orig_height = ii.get("width"), ii.get("height")
                r.orig_size, r.orig_mime, r.sha1 = ii.get("size"), ii.get("mime"), ii.get("sha1")
                break


def original_path(cache: Path, row: ImageRow) -> Path:
    key = row.sha1 or hashlib.sha1(row.url.encode()).hexdigest()
    return cache / "originals" / key


def usable(r: ImageRow, mode: str) -> bool:
    """Whether the row's original is worth fetching for ``mode``."""
    return r.larger and (mode == "full" or r.orig_mime in RASTER)


def fetch(rows: list[ImageRow], client: WikiClient, cache: Path, *, mode: str = "replace",
          max_bytes: int | None = None, log=print) -> dict:
    """Download the larger originals. Returns ``{"ok": [...], "failed": [...]}``."""
    todo: dict[str, ImageRow] = {}
    for r in rows:
        if usable(r, mode):
            todo.setdefault(str(original_path(cache, r)), r)
    total = sum(r.orig_size or 0 for r in todo.values())
    if max_bytes is not None and total > max_bytes:
        raise ZimRoseError(f"the originals add up to {total / 1e6:.1f} MB, over the "
                           f"--max-mb limit of {max_bytes / 1e6:.1f} MB")
    ok, failed = [], []
    for n, (dest, r) in enumerate(sorted(todo.items()), 1):
        try:
            client.download(r.url, dest, expect_size=r.orig_size)
            ok.append(dest)
        except ZimRoseError as e:
            failed.append({"name": r.name, "url": r.url, "error": str(e)})
        if n % 50 == 0 or n == len(todo):
            log(f"  {n}/{len(todo)} originals, {len(failed)} failed")
    return {"ok": ok, "failed": failed}


def _check_original(data: bytes, r: ImageRow) -> str | None:
    """Why the downloaded original cannot be used, or None if it can."""
    if r.orig_mime == "image/svg+xml":
        return None if b"<svg" in data[:4096] else "not an SVG document"
    wh = image_size(data)
    if wh is None:
        return "unreadable image"
    if wh != (r.orig_width, r.orig_height):
        return f"size {wh} differs from the wiki's {r.orig_width}x{r.orig_height}"
    return None


def full_name(row: ImageRow) -> str:
    return (row.name or row.candidates[0]).replace(" ", "_")


def build(base, out, rows: list[ImageRow], cache: Path, *, mode: str = "replace",
          full_prefix: str = "_assets_/full/", manifest=None, log=print) -> Manifest:
    if mode not in ("replace", "full"):
        raise ZimRoseError(f"unknown mode {mode!r}")
    stats = {"replaced": 0, "added": 0, "skipped": [], "served_differs": []}
    with CopyPass(base, out, manifest=manifest) as p:
        seen_full: dict[str, str] = {}
        for r in rows:
            if not r.larger:
                continue
            if mode == "replace" and r.orig_mime not in RASTER:
                stats["skipped"].append({"path": r.path, "why": f"original is {r.orig_mime}"})
                continue
            src = original_path(cache, r)
            if not src.exists():
                continue
            data = src.read_bytes()
            why = _check_original(data, r)
            if why:
                stats["skipped"].append({"path": r.path, "why": why})
                continue
            if r.sha1 and hashlib.sha1(data).hexdigest() != r.sha1:
                stats["served_differs"].append(r.path)  # a CDN may re-encode; size checked above
            if mode == "replace":
                p.replace(r.path, src, mimetype=r.orig_mime)
                stats["replaced"] += 1
            else:
                fp = full_prefix + full_name(r)
                if fp in seen_full:
                    continue
                if p.archive.has_entry_by_path(fp):
                    stats["skipped"].append({"path": r.path, "why": f"{fp} already in the ZIM"})
                    continue
                seen_full[fp] = r.path
                p.add(fp, src, r.orig_mime)
                stats["added"] += 1
        p.notes["hydrate_images"] = {"mode": mode, **stats}
    log(f"{mode}: {stats['replaced'] or stats['added']} originals written, "
        f"{len(stats['skipped'])} skipped, {len(stats['served_differs'])} served bytes differ "
        "from the wiki's SHA-1 (same dimensions)")
    return p.manifest


def summarise(rows: list[ImageRow]) -> dict:
    larger = [r for r in rows if r.larger]
    names = {r.name: r for r in larger}
    return {
        "images": len(rows),
        "matched": sum(1 for r in rows if r.url),
        "unmatched": sum(1 for r in rows if not r.url),
        "larger_original": len(larger),
        "distinct_files": len(names),
        "download_mb": round(sum((r.orig_size or 0) for r in names.values()) / 1e6, 1),
        "zim_mb_of_those": round(sum(r.size for r in larger) / 1e6, 1),
        "vector_originals": sum(1 for r in names.values() if r.orig_mime == "image/svg+xml"),
    }


# --------------------------------------------------------------------------- CLI


def add_arguments(p: argparse.ArgumentParser) -> None:
    p.add_argument("base", help="the ZIM to read")
    p.add_argument("out", nargs="?", help="the ZIM to write (not needed with --plan)")
    p.add_argument("--api", required=True, help="the wiki's api.php address, e.g. "
                   "https://wiki.example.org/w/api.php")
    p.add_argument("--user-agent", required=True,
                   help="identifies you to the wiki; must include an e-mail address or URL")
    p.add_argument("--cache", required=True, type=Path,
                   help="folder for API answers and downloaded originals; reruns resume from it")
    p.add_argument("--mode", choices=("replace", "full"), default="replace",
                   help="replace thumbnails in place, or add originals for the viewer "
                   "(default: replace)")
    p.add_argument("--manifest", help="where to write the manifest (default: OUT.manifest.json)")
    p.add_argument("--delay", type=float, default=1.0,
                   help="seconds between requests (default 1.0)")
    p.add_argument("--prefix", default="_assets_/",
                   help="only images whose path starts with this (default _assets_/)")
    p.add_argument("--exclude", help="regular expression of image paths to leave alone")
    p.add_argument("--full-prefix", default="_assets_/full/",
                   help="where --mode full puts originals (default _assets_/full/)")
    p.add_argument("--max-mb", type=float, help="stop before downloading more than this")
    p.add_argument("--plan", action="store_true",
                   help="look up the originals and report, without downloading or writing")
    p.add_argument("--report", type=Path, help="write the per-image table as JSON here")


def run(args: argparse.Namespace) -> int:
    def log(msg: str) -> None:
        print(msg, file=sys.stderr)

    if not args.plan and not args.out:
        raise ZimRoseError("give an output ZIM, or --plan to only report")
    client = WikiClient(args.api, args.user_agent, delay=args.delay)
    archive = open_archive(args.base)
    rows = scan(archive, args.prefix, args.exclude)
    log(f"{len(rows)} raster images under {args.prefix}")
    resolve(rows, client, args.cache, log)
    summary = summarise(rows)
    if args.report:
        args.report.write_text(json.dumps([asdict(r) for r in rows], indent=0), encoding="utf-8")
    print(json.dumps(summary, indent=1))
    if args.plan:
        return 0
    del archive
    res = fetch(rows, client, args.cache, mode=args.mode,
                max_bytes=int(args.max_mb * 1e6) if args.max_mb is not None else None, log=log)
    if res["failed"]:
        log(f"{len(res['failed'])} downloads failed; those images keep the ZIM's copy. "
            "Run again to retry them.")
    m = build(args.base, args.out, rows, args.cache, mode=args.mode,
              full_prefix=args.full_prefix, manifest=args.manifest, log=log)
    m.notes.setdefault("hydrate_images", {})["failed_downloads"] = res["failed"]
    m.save(args.manifest or Manifest.default_path(args.out))
    log(f"wrote {args.out}")
    return 0

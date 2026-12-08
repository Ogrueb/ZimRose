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

``--plan`` stops after the first stage and prints what would be fetched,
counting what the cache already holds. ``--max-mb`` caps the new downloads of
one run (cached originals cost nothing); ``--cache-only`` makes no requests at
all and builds from what the cache holds.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import re
import sys
import time
import warnings
from dataclasses import asdict, dataclass
from pathlib import Path

from zimrose.wiki import (WikiClient, cap_downloads, file_name_candidates, is_cached,
                          pending_bytes)
from zimrose.zimio import (CopyPass, Manifest, ZimRoseError, image_scope, iter_entries,
                           open_archive)

RASTER = ("image/jpeg", "image/png", "image/gif", "image/webp", "image/avif", "image/bmp",
          "image/tiff")


@dataclass(slots=True)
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
    """The image's (width, height) from its header, or None if unreadable.

    Only the header is parsed, never the pixels, so Pillow's decompression
    bomb guard does not apply: a 111-megapixel original is measured without
    a warning, and one over its error limit is measured too.
    """
    from PIL import Image

    saved = Image.MAX_IMAGE_PIXELS
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", Image.DecompressionBombWarning)
            Image.MAX_IMAGE_PIXELS = None
            with Image.open(io.BytesIO(data)) as im:
                return im.size
    except Exception:
        return None
    finally:
        Image.MAX_IMAGE_PIXELS = saved


_HEAD = 1 << 16


def stored_size(item) -> tuple[int, int] | None:
    """Dimensions of a ZIM item's image, reading only its first 64 KiB when
    that holds the header (it nearly always does)."""
    blob = item.content
    if item.size > _HEAD:
        wh = image_size(bytes(memoryview(blob)[:_HEAD]))
        if wh is not None:
            return wh
    return image_size(bytes(blob))


def scan(archive, prefix: str | None = "_assets_/", exclude: str | None = None,
         full_prefix: str = "_assets_/full/", log=None) -> list[ImageRow]:
    """Every raster image under ``prefix``, with its stored dimensions.

    ``prefix=None`` finds the images where the scraper keeps them: under
    ``_assets_/`` in an mwoffliner ZIM, on every captured host in a zimit one
    (see :func:`zimrose.zimio.image_scope`). Originals a previous ``--mode
    full`` run added under ``full_prefix`` are left out.
    """
    skips = [re.compile(exclude)] if exclude else []
    if prefix is None:
        prefix, auto = image_scope(archive)
        if auto:
            skips.append(re.compile(auto))
    rows = []
    seen = 0
    for e in iter_entries(archive):
        seen += 1
        if log and seen % 100_000 == 0:
            log(f"  scanned {seen}/{archive.entry_count} entries, {len(rows)} images")
        if e.is_redirect or not e.path.startswith(prefix) or e.path.startswith(full_prefix):
            continue
        if any(rx.search(e.path) for rx in skips):
            continue
        it = e.get_item()
        if it.mimetype not in RASTER:
            continue
        wh = stored_size(it)
        rows.append(ImageRow(e.path, it.mimetype, it.size, *(wh or (None, None)),
                             candidates=file_name_candidates(e.path)))
    rows.sort(key=lambda r: r.path)
    return rows


_KEEP = ("url", "size", "width", "height", "mime", "sha1")


class InfoStore:
    """The wiki's imageinfo answers, kept in the cache folder.

    Answers are appended to ``imageinfo.jsonl``, one ``[name, info]`` line
    each (``info`` is null for a name the wiki does not know), so a long
    lookup writes only what is new instead of rewriting a growing file. An
    ``imageinfo.json`` left by an earlier version is read first. A line cut
    off by an interrupted run is ignored and looked up again.
    """

    def __init__(self, cache: Path) -> None:
        self.cache = Path(cache)
        self.path = self.cache / "imageinfo.jsonl"
        self.known: dict[str, dict | None] = {}
        legacy = self.cache / "imageinfo.json"
        if legacy.exists():
            for n, ii in json.loads(legacy.read_text(encoding="utf-8")).items():
                self.known[n] = _trim(ii)
        self._torn = False
        if self.path.exists():
            with open(self.path, "rb") as f:
                for line in f:
                    try:
                        n, ii = json.loads(line)
                    except ValueError:
                        continue
                    self.known[n] = ii
                self._torn = bool(line) and not line.endswith(b"\n")

    def add(self, answers: dict[str, dict | None]) -> None:
        self.cache.mkdir(parents=True, exist_ok=True)
        with open(self.path, "a", encoding="utf-8", newline="\n") as f:
            if self._torn:  # finish the cut-off line so the next one parses
                f.write("\n")
                self._torn = False
            for n, ii in answers.items():
                ii = _trim(ii)
                self.known[n] = ii
                f.write(json.dumps([n, ii], ensure_ascii=False) + "\n")


def _trim(ii: dict | None) -> dict | None:
    return {k: ii[k] for k in _KEEP if k in ii} if ii else None


def resolve(rows: list[ImageRow], client: WikiClient | None, cache: Path, log=print, *,
            lookup: bool = True, progress_every: float = 30.0) -> None:
    """Fill in each row's live file information, caching the API answers.

    Names are looked up in rounds: first every row's most likely name, then
    the next candidate only for rows still without a match, so the usual
    case costs one name per image. ``lookup=False`` uses the cached answers
    only. Progress is logged every ``progress_every`` seconds.
    """
    store = InfoStore(cache)
    known = store.known
    depth = max((len(r.candidates) for r in rows), default=0)
    for k in range(depth if lookup else 0):
        want: dict[str, None] = {}
        for r in rows:
            if k >= len(r.candidates) or any(known.get(n) for n in r.candidates[:k]):
                continue
            n = r.candidates[k]
            if n not in known:
                want[n] = None
        if not want:
            continue
        names = list(want)
        log(f"looking up {len(names)} file names on {client.api_url}"
            + (f" (other spellings, round {k + 1})" if k else ""))
        found_n, last = 0, time.monotonic()
        for i in range(0, len(names), 500):
            chunk = names[i:i + 500]
            found = client.imageinfo(chunk)
            store.add({n: found.get(n) for n in chunk})
            found_n += sum(1 for n in chunk if found.get(n))
            done = i + len(chunk)
            if done == len(names) or time.monotonic() - last >= progress_every:
                last = time.monotonic()
                log(f"  {done}/{len(names)} names looked up, {found_n} found")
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


@dataclass
class DownloadPlan:
    """The originals a run wants, split by what the cache already holds."""

    cached: list[tuple[str, ImageRow]]
    take: list[tuple[str, ImageRow]]        # to download in this run
    over_cap: list[tuple[str, ImageRow]]    # left for a later run by --max-mb
    pending: dict[str, int]                 # bytes still to fetch, by cache path

    def mb(self, part: list[tuple[str, ImageRow]], *, new: bool = True) -> float:
        if new:
            return round(sum(self.pending[d] for d, _ in part) / 1e6, 1)
        return round(sum(r.orig_size or 0 for _, r in part) / 1e6, 1)

    def summary(self) -> dict:
        return {"cached_files": len(self.cached), "cached_mb": self.mb(self.cached, new=False),
                "to_download_files": len(self.take), "to_download_mb": self.mb(self.take),
                "over_cap_files": len(self.over_cap), "over_cap_mb": self.mb(self.over_cap)}


def download_plan(rows: list[ImageRow], cache: Path, *, mode: str = "replace",
                  max_bytes: int | None = None) -> DownloadPlan:
    """Which originals to fetch. Cached ones cost nothing; ``max_bytes``
    caps the rest, taken in a stable order, so a rerun with the same cap
    fetches the next batch."""
    todo: dict[str, ImageRow] = {}
    for r in rows:
        if usable(r, mode):
            todo.setdefault(str(original_path(cache, r)), r)
    cached, new, pending = [], [], {}
    for dest, r in sorted(todo.items()):
        if is_cached(dest, r.orig_size):
            cached.append((dest, r))
        else:
            pending[dest] = pending_bytes(dest, r.orig_size, r.orig_size)
            new.append((dest, r))
    take_keys, over_keys = cap_downloads([(d, pending[d]) for d, _ in new], max_bytes)
    take_set = set(take_keys)
    return DownloadPlan(cached, [x for x in new if x[0] in take_set],
                        [x for x in new if x[0] not in take_set], pending)


def fetch(rows: list[ImageRow], client: WikiClient, cache: Path, *, mode: str = "replace",
          max_bytes: int | None = None, log=print) -> dict:
    """Download the larger originals the cache lacks, within ``max_bytes``
    of new downloads. Returns ``{"ok": [...], "failed": [...], "over_cap": [...]}``."""
    plan = download_plan(rows, cache, mode=mode, max_bytes=max_bytes)
    log(f"{len(plan.cached)} originals already cached; downloading {len(plan.take)} "
        f"({plan.mb(plan.take)} MB)"
        + (f"; {len(plan.over_cap)} ({plan.mb(plan.over_cap)} MB) left for a later run "
           "by --max-mb" if plan.over_cap else ""))
    ok, failed = [], []
    for n, (dest, r) in enumerate(plan.take, 1):
        try:
            client.download(r.url, dest, expect_size=r.orig_size)
            ok.append(dest)
        except ZimRoseError as e:
            failed.append({"name": r.name, "url": r.url, "error": str(e)})
        if n % 50 == 0 or n == len(plan.take):
            log(f"  {n}/{len(plan.take)} originals, {len(failed)} failed")
    return {"ok": ok, "failed": failed, "over_cap": [r.name for _, r in plan.over_cap]}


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
        if stats["replaced"] or stats["added"]:
            p.mark_hydrated(pictures=True)
        p.notes["hydrate_images"] = {"mode": mode, **stats}
    log(f"{mode}: {stats['replaced'] or stats['added']} originals written, "
        f"{len(stats['skipped'])} skipped, {len(stats['served_differs'])} served bytes differ "
        "from the wiki's SHA-1 (same dimensions)")
    return p.manifest


def summarise(rows: list[ImageRow], plan: DownloadPlan | None = None) -> dict:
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
        **(plan.summary() if plan else {}),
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
    p.add_argument("--prefix", default=None,
                   help="only images whose path starts with this (default: _assets_/ for "
                   "mwoffliner, every captured host for zimit)")
    p.add_argument("--exclude", help="regular expression of image paths to leave alone")
    p.add_argument("--full-prefix", default="_assets_/full/",
                   help="where --mode full puts originals (default _assets_/full/)")
    p.add_argument("--max-mb", type=float,
                   help="download at most this many MB of new originals in this run; cached "
                   "ones do not count, and the rest keep the ZIM's copy until a later run")
    p.add_argument("--cache-only", action="store_true",
                   help="make no requests: use the cached answers and originals only")
    p.add_argument("--plan", action="store_true",
                   help="look up the originals and report, without downloading or writing")
    p.add_argument("--report", type=Path, help="write the per-image table as JSON here")


def run(args: argparse.Namespace) -> int:
    def log(msg: str) -> None:
        print(msg, file=sys.stderr)

    if not args.plan and not args.out:
        raise ZimRoseError("give an output ZIM, or --plan to only report")
    client = WikiClient(args.api, args.user_agent, delay=args.delay, log=log)
    archive = open_archive(args.base)
    rows = scan(archive, args.prefix, args.exclude, args.full_prefix, log=log)
    log(f"{len(rows)} raster images" + (f" under {args.prefix}" if args.prefix else ""))
    resolve(rows, client, args.cache, log, lookup=not args.cache_only)
    max_bytes = 0 if args.cache_only else (
        int(args.max_mb * 1e6) if args.max_mb is not None else None)
    summary = summarise(rows, download_plan(rows, args.cache, mode=args.mode,
                                            max_bytes=max_bytes))
    if args.report:
        with open(args.report, "w", encoding="utf-8") as f:  # row by row: it can be large
            f.write("[")
            for i, r in enumerate(rows):
                f.write(("," if i else "") + "\n" + json.dumps(asdict(r)))
            f.write("\n]\n")
    print(json.dumps(summary, indent=1))
    if args.plan:
        return 0
    del archive
    if args.cache_only:
        over = download_plan(rows, args.cache, mode=args.mode).take
        log(f"--cache-only: {len(over)} larger originals are not in the cache and keep the "
            "ZIM's copy")
        res = {"ok": [], "failed": [], "over_cap": [r.name for _, r in over]}
    else:
        res = fetch(rows, client, args.cache, mode=args.mode, max_bytes=max_bytes, log=log)
    if res["failed"]:
        log(f"{len(res['failed'])} downloads failed; those images keep the ZIM's copy. "
            "Run again to retry them.")
    m = build(args.base, args.out, rows, args.cache, mode=args.mode,
              full_prefix=args.full_prefix, manifest=args.manifest, log=log)
    m.notes.setdefault("hydrate_images", {})["failed_downloads"] = res["failed"]
    m.notes["hydrate_images"]["not_downloaded_over_cap"] = res["over_cap"]
    m.save(args.manifest or Manifest.default_path(args.out))
    log(f"wrote {args.out}")
    return 0

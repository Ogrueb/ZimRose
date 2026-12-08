"""``zimrose inspect links``: every internal reference resolves to an entry.

Reads every HTML entry and follows ``href``, ``src``, ``poster``, ``data``
and every ``srcset`` candidate, plus the ``url(...)`` references in CSS
entries and in ``style`` attributes and elements. A reference that is not
external (no scheme or host) must resolve, relative to the page, to an entry
of the ZIM. Fragments and query strings are ignored for the lookup.

Exit status 0 when every reference resolves, 1 otherwise. ``--ignore``
takes a file of known breakages (one ``page<TAB>reference`` or one bare
reference per line), for links that are broken on the live site too:
archives mirror the source, so those stay.

Pages are read by several worker processes (``--jobs``) and progress lines go
to stderr. ``--skip-viewer`` leaves out the viewer pages ``graft viewer``
added and ``--exclude`` any other pages; links to those pages from the pages
that are checked must still resolve.
"""

from __future__ import annotations

import argparse
import json
import os
import re
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path

from zimrose.progress import Progress, quiet
from zimrose.zimio import iter_entries, open_archive, resolve_href

_CSS_URL = re.compile(r"""url\(\s*(?:"([^"]*)"|'([^']*)'|([^)\s]*))\s*\)""", re.I)
_CSS_IMPORT = re.compile(r"""@import\s+(?:"([^"]*)"|'([^']*)')""", re.I)
_REF_ATTRS = {"href", "src", "poster", "data"}
_SKIP_REL = {"dns-prefetch", "preconnect", "canonical", "alternate"}


def css_refs(text: str) -> list[str]:
    out = []
    for m in _CSS_URL.finditer(text):
        out.append(next(g for g in m.groups() if g is not None))
    for m in _CSS_IMPORT.finditer(text):
        out.append(m.group(1) or m.group(2))
    return [u for u in out if u]


class _Refs(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.refs: list[tuple[str, str]] = []
        self._style = False

    def handle_starttag(self, tag, attrs):
        if tag == "link":
            rel = set((dict(attrs).get("rel") or "").lower().split())
            if rel & _SKIP_REL:
                return
        for k, v in attrs:
            if not v:
                continue
            if k in _REF_ATTRS:
                self.refs.append((f"{tag}/{k}", v))
            elif k == "srcset":
                for cand in v.split(","):
                    cand = cand.strip()
                    if cand:
                        self.refs.append((f"{tag}/srcset", cand.split()[0]))
            elif k == "style":
                self.refs += [(f"{tag}/style", u) for u in css_refs(v)]
        if tag == "style":
            self._style = True

    def handle_endtag(self, tag):
        if tag == "style":
            self._style = False

    def handle_data(self, data):
        if self._style:
            self.refs += [("style", u) for u in css_refs(data)]


@dataclass
class LinkReport:
    pages: int = 0
    stylesheets: int = 0
    internal: int = 0
    external: int = 0
    ignored: int = 0
    skipped: int = 0
    unresolved: list[tuple[str, str, str]] = field(default_factory=list)
    unparsable: list[tuple[str, str]] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.unresolved and not self.unparsable


def load_ignore(path: str | Path | None) -> tuple[set[tuple[str, str]], set[str]]:
    pairs, bare = set(), set()
    if not path:
        return pairs, bare
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        if "\t" in line:
            page, ref = line.split("\t", 1)
            pairs.add((page, ref.strip()))
        else:
            bare.add(line.strip())
    return pairs, bare


VIEWER_PREFIX = "_viewer_/"
"""Where ``graft viewer`` puts its viewer pages (its ``--viewer-prefix`` default)."""

_CHUNK = 200  # pages handed to a worker at a time
_W: dict = {}  # per-process state: the archive, the path set and a resolve cache


def _init_worker(zim: str, paths: frozenset | None) -> None:
    _W.clear()
    _W.update(archive=open_archive(zim), paths=paths, cache={})


def _target(page: str, ref: str) -> tuple[str | None, bool]:
    """(entry path, exists) for ``ref`` on ``page``; the path is None for external refs."""
    cache = _W["cache"]
    d = page.rpartition("/")[0]
    key = (d, ref)
    got = cache.get(key)
    if got is None:
        target = resolve_href(page, ref)
        if target is None:
            got = (None, False)
        else:
            paths = _W["paths"]
            got = (target, target in paths if paths is not None
                   else _W["archive"].has_entry_by_path(target))
        if len(cache) > 500_000:
            cache.clear()
        cache[key] = got
    return got


def _check(batch: list[tuple[int, str]]) -> dict:
    """Check the pages and stylesheets of one batch of (entry index, kind)."""
    a = _W["archive"]
    out = {"pages": 0, "stylesheets": 0, "internal": 0, "external": 0,
           "unresolved": [], "unparsable": []}
    for index, kind in batch:
        e = a.get_entry_by_id(index)
        content = bytes(e.get_item().content)
        if kind == "html":
            out["pages"] += 1
            p = _Refs()
            try:
                p.feed(content.decode("utf-8"))
                p.close()
            except Exception as x:  # noqa: BLE001 - report and go on
                out["unparsable"].append((e.path, str(x)))
                continue
            refs = p.refs
        else:
            out["stylesheets"] += 1
            refs = [("css", u) for u in css_refs(content.decode("utf-8", "replace"))]
        for how, ref in refs:
            target, exists = _target(e.path, ref)
            if target is None:
                if not ref.startswith(("#", "data:", "javascript:")):
                    out["external"] += 1
                continue
            out["internal"] += 1
            if not exists:
                out["unresolved"].append((e.path, how, ref, target))
    return out


def default_jobs() -> int:
    return max(1, min(os.cpu_count() or 1, 8))


def walk(zim, *, ignore: str | Path | None = None, pages: str | None = None,
         exclude: list[str] | tuple[str, ...] = (), skip_viewer: bool = False,
         viewer_prefix: str = VIEWER_PREFIX, jobs: int = 1,
         progress: Progress | None = None) -> LinkReport:
    """Check every internal reference of the ZIM's pages and stylesheets.

    One pass lists the entries (in cluster order) and every entry path; the
    pages are then read by ``jobs`` worker processes, each with its own
    handle on the ZIM, and references are looked up in the path list rather
    than in the ZIM, which on a large ZIM saves a dozen reads per reference.
    ``exclude`` (expressions) and ``skip_viewer`` leave pages out of the
    check; references to them from other pages are still checked.
    """
    a = open_archive(zim)
    pairs, bare = load_ignore(ignore)
    only = re.compile(pages) if pages else None
    skip = [re.compile(x) for x in exclude]
    r = LinkReport()
    log = progress._log if progress else None

    # Pass 1: every path, and the pages and stylesheets to read.
    new_scheme = a.has_new_namespace_scheme
    paths: set[str] = set()
    todo: list[tuple[int, str]] = []
    listing = Progress("listing entries", a.entry_count, unit="entries", log=log,
                       every=progress.every if progress else -1)
    for n, e in enumerate(iter_entries(a), 1):
        path = e.path
        paths.add(path)
        if n % 1000 == 0:
            listing.update(n)
        if e.is_redirect:
            continue
        if only and not only.search(path):
            continue
        if skip_viewer and path.startswith(viewer_prefix):
            r.skipped += 1
            continue
        if skip and any(x.search(path) for x in skip):
            r.skipped += 1
            continue
        mime = e.get_item().mimetype.lower()
        if mime.startswith("text/html"):
            todo.append((e._index, "html"))
        elif mime.startswith("text/css"):
            todo.append((e._index, "css"))
    listing.finish()
    frozen = frozenset(paths) if new_scheme else None
    del paths

    # Pass 2: the pages, in batches, in order.
    batches = [todo[i:i + _CHUNK] for i in range(0, len(todo), _CHUNK)]
    jobs = max(1, min(jobs, len(batches)))
    prog = progress or quiet("checking")
    prog.total = len(todo)
    prog.unit = "pages and stylesheets"

    def collect(results) -> None:
        for got in results:
            r.pages += got["pages"]
            r.stylesheets += got["stylesheets"]
            r.internal += got["internal"]
            r.external += got["external"]
            r.unparsable += got["unparsable"]
            for page, how, ref, target in got["unresolved"]:
                if (page, ref) in pairs or ref in bare or target in bare:
                    r.ignored += 1
                else:
                    r.unresolved.append((page, how, ref))
            prog.update(add=got["pages"] + got["stylesheets"],
                        extra=lambda: f"{r.internal:,} internal refs, {len(r.unresolved):,} unresolved")

    if jobs == 1:
        saved = dict(_W)
        _init_worker(str(zim), frozen)
        try:
            collect(map(_check, batches))
        finally:
            _W.clear()
            _W.update(saved)
    else:
        with ProcessPoolExecutor(jobs, initializer=_init_worker,
                                 initargs=(str(zim), frozen)) as pool:
            collect(pool.map(_check, batches))
    prog.finish(f"{r.internal:,} internal refs, {len(r.unresolved):,} unresolved")
    return r


def add_arguments(sp: argparse.ArgumentParser) -> None:
    sp.add_argument("zim")
    sp.add_argument("--ignore", type=Path,
                    help="file of known breakages: 'page<TAB>reference' or a bare reference "
                    "per line")
    sp.add_argument("--pages", help="only check entries whose path matches this expression")
    sp.add_argument("--exclude", action="append", default=[], metavar="EXPR",
                    help="leave out entries whose path matches this expression (repeatable); "
                    "references to them are still checked")
    sp.add_argument("--skip-viewer", nargs="?", const=VIEWER_PREFIX, default=None,
                    metavar="PREFIX",
                    help=f"leave out the viewer pages 'graft viewer' added (paths starting "
                    f"with PREFIX, default {VIEWER_PREFIX}); links to them are still checked")
    sp.add_argument("--jobs", "-j", type=int, default=default_jobs(),
                    help="worker processes reading pages (default: CPU count, at most 8)")
    sp.add_argument("--progress", type=float, default=15.0, metavar="SECONDS",
                    help="seconds between progress lines on stderr (default 15; 0 for every "
                    "batch)")
    sp.add_argument("--quiet", "-q", action="store_true", help="no progress lines")
    sp.add_argument("--report", type=Path, help="write every unresolved reference here (TSV)")
    sp.add_argument("--json", action="store_true", help="print the summary as JSON")
    sp.add_argument("--max", type=int, default=30, help="unresolved references to print")


def run(args: argparse.Namespace) -> int:
    prog = Progress("checking", every=-1 if args.quiet else args.progress)
    r = walk(args.zim, ignore=args.ignore, pages=args.pages, exclude=args.exclude,
             skip_viewer=args.skip_viewer is not None,
             viewer_prefix=args.skip_viewer or VIEWER_PREFIX, jobs=max(1, args.jobs),
             progress=prog)
    if args.report:
        args.report.write_text("".join("\t".join(u) + "\n" for u in r.unresolved),
                               encoding="utf-8")
    top = Counter(ref for _, _, ref in r.unresolved).most_common(10)
    summary = {"html_pages": r.pages, "stylesheets": r.stylesheets,
               "internal_refs": r.internal, "external_refs": r.external,
               "ignored": r.ignored, "skipped_pages": r.skipped, "unresolved": len(r.unresolved),
               "unparsable_pages": len(r.unparsable), "ok": r.ok}
    if args.json:
        summary["most_common_unresolved"] = top
        print(json.dumps(summary, indent=1))
    else:
        print(", ".join(f"{k.replace('_', ' ')} {v}" for k, v in summary.items() if k != "ok"))
        for page, kind, ref in r.unresolved[:args.max]:
            print(f"  {page}  {kind}  {ref}")
        if len(r.unresolved) > args.max:
            print(f"  ... and {len(r.unresolved) - args.max} more"
                  + (f" (all in {args.report})" if args.report else ""))
        for page, err in r.unparsable[:args.max]:
            print(f"  unparsable {page}: {err}")
        print("PASS" if r.ok else "FAIL")
    return 0 if r.ok else 1

"""``zimrose inspect info``: metadata, counts and structure of a ZIM."""

from __future__ import annotations

import argparse
import json
from collections import Counter

from zimrose.progress import Progress, quiet
from zimrose.zimio import iter_by_path, main_path, metadata, open_archive


def info(zim, *, count_mimetypes: bool = True, progress: Progress | None = None) -> dict:
    a = open_archive(zim)
    meta = {k: v.decode("utf-8", "replace") for k, v in metadata(a).items()}
    out = {
        "file": str(zim),
        "size_bytes": a.filesize,
        "uuid": str(a.uuid),
        "entries": a.entry_count,
        "front_articles": a.article_count,
        "media": a.media_count,
        "main_page": main_path(a),
        "fulltext_index": a.has_fulltext_index,
        "title_index": a.has_title_index,
        "new_namespace_scheme": a.has_new_namespace_scheme,
        "checksum": a.checksum if a.has_checksum else None,
        "illustrations": [f"{i.width}x{i.height}@{i.scale:g}" for i in a.get_illustrations_info()]
        if hasattr(a, "get_illustrations_info") else sorted(a.get_illustration_sizes()),
        "metadata": meta,
    }
    if count_mimetypes:
        mimes, redirects, tops = Counter(), 0, Counter()
        prog = progress or quiet("counting")
        prog.total, prog.unit = a.entry_count, "entries"
        for n, e in enumerate(iter_by_path(a), 1):
            if n % 1000 == 0:
                prog.update(n)
            top = e.path.split("/", 1)[0] + "/" if "/" in e.path else "(root)"
            tops[top] += 1
            if e.is_redirect:
                redirects += 1
            else:
                mimes[e.get_item().mimetype] += 1
        prog.update(a.entry_count)
        prog.finish()
        out["redirects"] = redirects
        out["mimetypes"] = dict(mimes.most_common())
        out["top_folders"] = dict(tops.most_common(15))
    return out


def add_arguments(sp: argparse.ArgumentParser) -> None:
    sp.add_argument("zim")
    sp.add_argument("--json", action="store_true", help="print as JSON")
    sp.add_argument("--quick", action="store_true",
                    help="skip the pass over every entry (no mimetype counts)")
    sp.add_argument("--quiet", "-q", action="store_true",
                    help="no progress lines on stderr during the pass over every entry")


def run(args: argparse.Namespace) -> int:
    d = info(args.zim, count_mimetypes=not args.quick,
             progress=Progress("counting", every=-1 if args.quiet else 15.0))
    if args.json:
        print(json.dumps(d, indent=1, ensure_ascii=False))
        return 0
    meta = d.pop("metadata")
    mimes = d.pop("mimetypes", {})
    tops = d.pop("top_folders", {})
    for k, v in d.items():
        print(f"{k.replace('_', ' '):<22}{v}")
    print("metadata")
    for k, v in meta.items():
        v = v if len(v) <= 160 else v[:157] + "..."
        print(f"  {k:<20}{v}")
    if mimes:
        print("mimetypes")
        for k, v in mimes.items():
            print(f"  {v:>8}  {k}")
        print("top-level folders")
        for k, v in tops.items():
            print(f"  {v:>8}  {k}")
    return 0

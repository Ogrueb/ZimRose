"""``zimrose hydrate warc``: add files of any type recovered from WARC files.

For a ZIM built from a crawl that lacks files the crawl did fetch: audio and
video, PDFs, fonts and images. It reads WARCs exactly as ``hydrate
warc-images`` does (leniently, one gzip member at a time, damaged members
skipped) and adds each file at the path warc2zim gives its URL.

``--mime`` chooses the types: a prefix ending in ``/`` (``audio/``) or a whole
type (``application/pdf``), repeated or comma-separated. The default is
images, audio, video, Ogg, PDF and fonts: the files warc2zim stores as they
are. ``--mime all`` takes every type, but pages, style sheets and scripts
copied raw from a WARC miss warc2zim's replay rewriting and will not work.

Kept are HTTP 200 responses, and 206 responses that hold the whole file
(``Content-Range: bytes 0-N/N+1``), which crawlers often record for media.
Partial 206 responses are skipped and counted.

An entry that already exists is left alone. ``--match`` and
``--referenced-only`` work as in ``warc-images``. The manifest lists the
entries added; its notes count them by type and say why responses were
skipped.
"""

from __future__ import annotations

import argparse
import sys

from zimrose.hydrate.warc_images import MEDIA, hydrate_warc
from zimrose.zimio import ZimRoseError


def parse_mimes(values: list[str] | None) -> tuple[str, ...] | None:
    if not values:
        return MEDIA
    out: list[str] = []
    for v in values:
        out += [x.strip().lower() for x in v.split(",") if x.strip()]
    if "all" in out or "*" in out:
        return None
    for m in out:
        if "/" not in m:
            raise ZimRoseError(f"--mime {m!r}: give a type such as application/pdf, "
                               "a prefix such as audio/, or all")
    return tuple(dict.fromkeys(out))


def add_arguments(sp: argparse.ArgumentParser) -> None:
    sp.add_argument("base", help="the ZIM to read")
    sp.add_argument("out", help="the ZIM to write")
    sp.add_argument("warcs", nargs="+", help="WARC files (.warc or .warc.gz) or folders of them")
    sp.add_argument("--mime", action="append", metavar="TYPE",
                    help="types to recover: audio/, video/, application/pdf, ... or all "
                    "(repeatable; default: images, audio, video, Ogg, PDF and fonts)")
    sp.add_argument("--manifest", help="where to write the manifest (default: OUT.manifest.json)")
    sp.add_argument("--match", metavar="REGEX", help="only URLs this regular expression finds")
    sp.add_argument("--referenced-only", action="store_true",
                    help="add only files that a page or style sheet in the ZIM refers to")


def run(args: argparse.Namespace) -> int:
    hydrate_warc(args.base, args.out, args.warcs, mimes=parse_mimes(args.mime),
                 match=args.match, referenced_only=args.referenced_only,
                 manifest=args.manifest, log=lambda s: print(s, file=sys.stderr))
    print(f"wrote {args.out}", file=sys.stderr)
    return 0

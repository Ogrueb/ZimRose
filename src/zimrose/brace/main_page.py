"""``zimrose brace main-page``: move a zimit main page off a query-string path.

warc2zim bakes the length of the page's own path into the replay bootstrap
of every page (``current_url.substring(0, current_url.length -
("<path>".length))``, or from warc2zim 2.4 on a ``path`` constant and
``current_url.length - path.length``). When the main page's entry path carries a query string
(``example.org/app/?sound=1``), a reader that shows that URL with a different
escaping (``%3Fsound=1`` or ``?sound=1``) works out a wrong prefix, and the
page's runtime requests go to the wrong place ("could not load ...").

This command copies the main page to the same path without the query
(``example.org/app/``) and makes that the main page. In the copy, the prefix
expression becomes ``current_url.substring(0, current_url.indexOf("<new
path>"))`` (plus the length of the ``-/`` replay marker from warc2zim 2.4
on, so the prefix still ends after it), which no escaping can upset; nothing else in the page changes,
and the replay still reports the original URL, query included, to the page.
The old path becomes a redirect to the new entry, and redirects that pointed
at it are pointed at the new entry.

``--new-path`` picks another path for the copy. A page whose bootstrap does
not have exactly one prefix expression is refused.
"""

from __future__ import annotations

import argparse
import re
import sys

from zimrose.zimio import (REPLAY_MARKER, CopyPass, Manifest, ZimRoseError, iter_entries, main_path,
                           open_archive)

PREFIX_RX = re.compile(
    r'current_url\.substring\(0,\s*current_url\.length\s*-\s*\("(?:[^"\\]|\\.)*"\.length\)\)')
"""warc2zim before 2.4."""

PREFIX_RX_24 = re.compile(r'current_url\.substring\(0,\s*current_url\.length\s*-\s*path\.length\s*\)')
"""warc2zim 2.4 and later, where ``path`` is the page's path without the replay marker."""


def without_query(path: str) -> str:
    for sep in ("?", "%3F", "%3f"):
        if sep in path:
            return path.split(sep, 1)[0]
    return path


def brace_main_page(base, out, *, new_path: str | None = None, manifest=None,
                    log=print) -> Manifest:
    a = open_archive(base)
    old = main_path(a)
    if not old:
        raise ZimRoseError("the ZIM has no main page")
    new = new_path or without_query(old)
    if new == old:
        raise ZimRoseError(f"the main page {old} has no query string; nothing to do "
                           "(or give --new-path)")
    if a.has_entry_by_path(new):
        raise ZimRoseError(f"{new} already exists; give --new-path")
    entry = a.get_entry_by_path(old)
    item = entry.get_item()
    text = bytes(item.content).decode("utf-8")
    quoted = new.replace("\\", "\\\\").replace('"', '\\"')
    hits, hits24 = PREFIX_RX.findall(text), PREFIX_RX_24.findall(text)
    if len(hits) + len(hits24) != 1:
        raise ZimRoseError(f"expected one warc2zim prefix expression in {old}, found "
                           f"{len(hits) + len(hits24)}; is this a zimit ZIM?")
    if hits:
        text = PREFIX_RX.sub(
            lambda m: f'current_url.substring(0, current_url.indexOf("{quoted}"))', text)
    else:
        keep = len(REPLAY_MARKER) if new.startswith(REPLAY_MARKER) else 0
        text = PREFIX_RX_24.sub(
            lambda m: f'current_url.substring(0, current_url.indexOf("{quoted}") + {keep})', text)
    with CopyPass(base, out, manifest=manifest) as p:
        front = p.is_front(old)
        p.add(new, text.encode("utf-8"), item.mimetype, entry.title, front)
        p.add_redirect(old, new, entry.title, False)
        moved = []
        for e in iter_entries(a):
            if e.is_redirect and e.path != old and e.get_redirect_entry().path == old:
                p.add_redirect(e.path, new, e.title, p.is_front(e.path))
                moved.append(e.path)
        p.set_main_path(new)
        p.notes["brace_main_page"] = {"from": old, "to": new, "redirects_repointed": moved}
    log(f"main page {old} -> {new}")
    return p.manifest


def add_arguments(sp: argparse.ArgumentParser) -> None:
    sp.add_argument("base", help="the ZIM to read")
    sp.add_argument("out", help="the ZIM to write")
    sp.add_argument("--manifest", help="where to write the manifest (default: OUT.manifest.json)")
    sp.add_argument("--new-path", help="path for the moved page (default: the old path "
                    "without its query string)")


def run(args: argparse.Namespace) -> int:
    brace_main_page(args.base, args.out, new_path=args.new_path, manifest=args.manifest,
                    log=lambda s: print(s, file=sys.stderr))
    print(f"wrote {args.out}", file=sys.stderr)
    return 0

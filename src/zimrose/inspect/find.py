"""``zimrose inspect find``: look things up in a ZIM.

::

    zimrose inspect find ZIM search "bud union"      full-text search
    zimrose inspect find ZIM title "Gra"             titles starting with the text
    zimrose inspect find ZIM page Grafting           page text (--html for the HTML)
    zimrose inspect find ZIM images Grafting         images a page uses, with sizes
    zimrose inspect find ZIM used-by Rose.jpg        pages that use an image
    zimrose inspect find ZIM path _assets_/          entry paths containing the text
    zimrose inspect find ZIM extract PATH OUT        save one entry to a file

``used-by`` first narrows with the full-text index, when the ZIM has one,
and checks each page's HTML; if that finds nothing, or with ``--scan``, it
reads every page.
"""

from __future__ import annotations

import argparse
import html as H
import re
import sys
from pathlib import Path
from urllib.parse import unquote

from zimrose.zimio import ZimRoseError, iter_entries, open_archive, resolve_href

_IMG = re.compile(r"<img\b[^>]*?\bsrc=[\"']([^\"']+)[\"']", re.I)


def strip_html(h: str) -> str:
    h = re.sub(r"(?is)<(script|style)\b.*?</\1>", "", h)
    h = re.sub(r"(?s)<[^>]+>", " ", h)
    return re.sub(r"\s+", " ", H.unescape(h)).strip()


def find_entry(a, ref: str):
    """The entry for a path or title, following redirects."""
    for p in (ref, ref.replace(" ", "_"), "A/" + ref.replace(" ", "_")):
        if a.has_entry_by_path(p):
            e = a.get_entry_by_path(p)
            return e.get_redirect_entry() if e.is_redirect else e
    if a.has_entry_by_title(ref):
        e = a.get_entry_by_title(ref)
        return e.get_redirect_entry() if e.is_redirect else e
    return None


def search(a, query: str, n: int):
    from libzim.search import Query, Searcher

    if not a.has_fulltext_index:
        raise ZimRoseError("this ZIM has no full-text index")
    s = Searcher(a).search(Query().set_query(query))
    paths = [getattr(r, "path", r) for r in _call(s, "get_results", 0, n)]
    return _call(s, "get_estimated_matches"), paths


def _call(obj, name, *args):
    """python-libzim 4 uses snake_case; 3 used camelCase."""
    fn = getattr(obj, name, None)
    if fn is None:
        head, *rest = name.split("_")
        fn = getattr(obj, head + "".join(w.title() for w in rest))
    return fn(*args)


def titles(a, prefix: str, n: int):
    from libzim.suggestion import SuggestionSearcher

    return list(_call(SuggestionSearcher(a).suggest(prefix), "get_results", 0, n))


def page_images(a, ref: str):
    e = find_entry(a, ref)
    if e is None:
        raise ZimRoseError(f"no entry {ref!r}")
    text = bytes(e.get_item().content).decode("utf-8", "replace")
    out = []
    for src in dict.fromkeys(_IMG.findall(text)):
        target = resolve_href(e.path, H.unescape(src))
        if target is None:
            out.append((src, "external", None))
        elif a.has_entry_by_path(target):
            out.append((target, "ok", a.get_entry_by_path(target).get_item().size))
        else:
            out.append((target, "MISSING", None))
    return out


def used_by(a, image: str, n: int, scan: bool = False):
    """Pages whose HTML references an image, given by path or file name."""
    name = unquote(image.rsplit("/", 1)[-1]).replace(" ", "_")
    needle = name.lower()

    def uses(path: str, text: str) -> bool:
        if needle not in unquote(unquote(text)).lower().replace(" ", "_"):
            return False
        for src in _IMG.findall(text):
            t = resolve_href(path, H.unescape(src)) or ""
            if unquote(t.rsplit("/", 1)[-1]).replace(" ", "_").lower() == needle:
                return True
        return False

    found = []
    if not scan and a.has_fulltext_index:
        words = re.sub(r"\.[A-Za-z0-9]+$", "", name).replace("_", " ")
        _, paths = search(a, words, 500)
        for p in paths:
            e = a.get_entry_by_path(p)
            if e.is_redirect:
                continue
            it = e.get_item()
            if it.mimetype.startswith("text/html") and uses(p, bytes(it.content).decode("utf-8", "replace")):
                found.append(p)
                if len(found) >= n:
                    break
        if found:
            return found
    for e in iter_entries(a):
        if e.is_redirect:
            continue
        it = e.get_item()
        if it.mimetype.startswith("text/html") and uses(e.path, bytes(it.content).decode("utf-8", "replace")):
            found.append(e.path)
            if len(found) >= n:
                break
    return found


def add_arguments(sp: argparse.ArgumentParser) -> None:
    sp.add_argument("zim")
    sp.add_argument("what", choices=("search", "title", "page", "images", "used-by", "path",
                                     "extract"))
    sp.add_argument("query", help="the search text, title, path or image name")
    sp.add_argument("dest", nargs="?", help="for extract: the file to write")
    sp.add_argument("-n", type=int, default=20, help="results to show (default 20)")
    sp.add_argument("--html", action="store_true", help="page: print the HTML, not the text")
    sp.add_argument("--scan", action="store_true",
                    help="used-by: read every page without trying the search index first")


def run(args: argparse.Namespace) -> int:
    a = open_archive(args.zim)
    w, q, n = args.what, args.query, args.n

    def title_of(p):
        return a.get_entry_by_path(p).title

    if w == "search":
        total, paths = search(a, q, n)
        print(f"{total} matches")
        for p in paths:
            print(f"{p} | {title_of(p)}")
    elif w == "title":
        for p in titles(a, q, n):
            print(f"{p} | {title_of(p)}")
    elif w == "page":
        e = find_entry(a, q)
        if e is None:
            raise ZimRoseError(f"no entry {q!r}")
        t = bytes(e.get_item().content).decode("utf-8", "replace")
        print(t if args.html else strip_html(t))
    elif w == "images":
        for path, state, size in page_images(a, q):
            print(f"{path}\t{state}\t{size if size is not None else ''}")
    elif w == "used-by":
        found = used_by(a, q, n, args.scan)
        for p in found:
            print(f"{p} | {title_of(p)}")
        if not found:
            print("no pages found", file=sys.stderr)
            return 1
    elif w == "path":
        c = 0
        for e in iter_entries(a):
            if q in e.path:
                print(e.path + (" -> " + e.get_redirect_entry().path if e.is_redirect else ""))
                c += 1
                if c >= n:
                    break
    elif w == "extract":
        if not args.dest:
            raise ZimRoseError("extract needs a destination file")
        e = find_entry(a, q)
        if e is None:
            raise ZimRoseError(f"no entry {q!r}")
        Path(args.dest).write_bytes(bytes(e.get_item().content))
        print(f"wrote {args.dest} ({e.get_item().mimetype})", file=sys.stderr)
    return 0

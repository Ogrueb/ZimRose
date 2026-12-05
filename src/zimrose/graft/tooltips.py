"""``zimrose graft tooltips``: script tooltips in place of native hover titles.

The Kiwix desktop reader shows the tooltip cursor over an element with a
``title`` attribute but never shows the tooltip. This graft adds a small
script and style sheet (``data/tooltip.js``, ``data/tooltip.css``) that show
the title in a tooltip of their own, and links them from the article pages
that have such titles. Links, images and iframes are left to the reader.

``--css`` swaps in a style sheet of your own, for a wiki's look; it styles
``#title-tooltip`` and ``#title-tooltip.on``. ``--scan`` only counts the
elements that would get a tooltip, and writes nothing.

Running the command again refreshes the files and tags no page twice.
"""

from __future__ import annotations

import argparse
import re
import sys
from importlib import resources
from pathlib import Path

from zimrose.graft._inject import Asset, add_assets, any_page_needs, compile_rx, is_page
from zimrose.graft._inject import tag_pages
from zimrose.zimio import CopyPass, Manifest, ZimRoseError, iter_entries, open_archive

TOOLTIP_JS = resources.files("zimrose").joinpath("data/tooltip.js").read_bytes()
TOOLTIP_CSS = resources.files("zimrose").joinpath("data/tooltip.css").read_bytes()
JS_PATH = "_res_/title-tooltip.js"
CSS_PATH = "_res_/title-tooltip.css"

_TITLED = re.compile(r"""<([a-zA-Z][a-zA-Z0-9-]*)\b[^>]*?\stitle\s*=\s*(["'])(.*?)\2""", re.S)
_NATIVE = {"a", "img", "iframe", "link", "html", "head", "title", "meta", "style", "script",
           "abbr_skip"}
_BODY = re.compile(r"<body\b", re.I)


def titled_elements(text: str) -> list[tuple[str, str]]:
    """(tag, title) of the body elements whose title the script would show."""
    m = _BODY.search(text)
    body = text[m.start():] if m else text
    return [(t.group(1).lower(), t.group(3)) for t in _TITLED.finditer(body)
            if t.group(1).lower() not in _NATIVE and t.group(3).strip()]


def scan(zim, pages: str = r"^[^_]", sample: int = 5) -> dict:
    """Count the elements and pages that would get a tooltip."""
    rx = compile_rx(pages, "--pages")
    a = open_archive(zim)
    n = npages = 0
    examples = []
    for e in iter_entries(a):
        if e.is_redirect:
            continue
        it = e.get_item()
        if not is_page(e.path, it.mimetype, rx):
            continue
        hits = titled_elements(bytes(it.content).decode("utf-8", "replace"))
        if hits:
            npages += 1
            n += len(hits)
            if len(examples) < sample:
                examples.append({"page": e.path, "tag": hits[0][0], "title": hits[0][1][:60]})
    return {"elements": n, "pages": npages, "examples": examples}


def graft_tooltips(base, out, *, css: bytes | None = None, js_path: str = JS_PATH,
                   css_path: str = CSS_PATH, pages: str = r"^[^_]", all_pages: bool = False,
                   manifest=None, log=print) -> Manifest:
    pages_rx = compile_rx(pages, "--pages")
    p = CopyPass(base, out, manifest=manifest)
    assets = [Asset(css_path, css if css is not None else TOOLTIP_CSS, "text/css", "head"),
              Asset(js_path, TOOLTIP_JS, "text/javascript", "body")]
    wants = None if all_pages else (lambda t: bool(titled_elements(t)))
    if not any_page_needs(p.archive, pages_rx, wants):
        raise ZimRoseError("no page has an element with a hover title; nothing to graft "
                           "(--all-pages tags every page anyway)")
    done = add_assets(p, assets)
    stats = tag_pages(p, assets, pages_rx, wants)
    p.notes["graft_tooltips"] = notes = {"assets": done}
    m = p.run()
    notes.update(stats)
    m.notes["graft_tooltips"] = notes
    m.save(p.manifest_path)
    log(f"tooltips: {stats['pages_tagged']} pages tagged, "
        f"{stats['pages_already_tagged']} already tagged")
    return m


def add_arguments(sp: argparse.ArgumentParser) -> None:
    sp.add_argument("base", help="the ZIM to read")
    sp.add_argument("out", nargs="?", help="the ZIM to write (not with --scan)")
    sp.add_argument("--manifest", help="where to write the manifest (default: OUT.manifest.json)")
    sp.add_argument("--scan", action="store_true",
                    help="only count the elements that would get a tooltip; write nothing")
    sp.add_argument("--css", type=Path, help="a style sheet of your own for #title-tooltip")
    sp.add_argument("--js-path", default=JS_PATH, help=f"entry path for the script (default: {JS_PATH})")
    sp.add_argument("--css-path", default=CSS_PATH,
                    help=f"entry path for the style sheet (default: {CSS_PATH})")
    sp.add_argument("--pages", default=r"^[^_]",
                    help="regular expression of article paths to process (default: paths "
                    "not starting with _)")
    sp.add_argument("--all-pages", action="store_true",
                    help="tag every article page, not only those with titled elements")


def run(args: argparse.Namespace) -> int:
    from zimrose.zimio import ZimRoseError

    if args.scan:
        import json

        print(json.dumps(scan(args.base, args.pages), indent=1, ensure_ascii=False))
        return 0
    if not args.out:
        raise ZimRoseError("give an output ZIM, or --scan to only count")
    css = args.css.read_bytes() if args.css else None
    graft_tooltips(args.base, args.out, css=css, js_path=args.js_path, css_path=args.css_path,
                   pages=args.pages, all_pages=args.all_pages, manifest=args.manifest,
                   log=lambda s: print(s, file=sys.stderr))
    print(f"wrote {args.out}", file=sys.stderr)
    return 0

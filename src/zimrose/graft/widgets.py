"""``zimrose graft widgets``: offline collapsibles, infobox tabs and sortable tables.

For ZIMs that carry no MediaWiki JavaScript, such as zimit captures, local
copies and hand-built ZIMs. Adds one small script (``data/widgets.js``) and
links it from every article page that has a widget to drive:

* collapsibles (``.mw-collapsible`` tables and blocks), starting in the live
  site's default state, with MediaWiki's own toggle markup and classes;
* PortableInfobox media tabs (``.pi-media-collection``);
* sortable tables (``table.sortable``) with MediaWiki's header classes.

The script needs no network and no library. A reader that runs no script
shows everything expanded, as before. mwoffliner ZIMs ship MediaWiki's own
modules for these and do not need it; the command refuses a ZIM that already
carries them unless ``--force`` is given, and the script leaves alone any
element MediaWiki's code has already set up.

Running the command again refreshes the script and tags no page twice.
"""

from __future__ import annotations

import argparse
import re
import sys
from importlib import resources

from zimrose.graft._inject import Asset, add_assets, any_page_needs, compile_rx, tag_pages
from zimrose.zimio import CopyPass, Manifest, ZimRoseError, iter_entries

WIDGETS_JS = resources.files("zimrose").joinpath("data/widgets.js").read_bytes()
"""The widget script."""

ASSET_PATH = "_res_/offline-widgets.js"

WIDGET_MARKERS = re.compile(r"""class\s*=\s*["'][^"']*\b(?:mw-collapsible|sortable|pi-media-collection)\b""")
"""A page needs the script when an element carries one of these classes."""

_MW_MODULES = re.compile(r"(?i)makecollapsible|tablesorter")


def mediawiki_modules(archive) -> list[str]:
    """Entries that look like MediaWiki's own collapsible or sortable modules."""
    out = []
    for e in iter_entries(archive):
        if not e.is_redirect and _MW_MODULES.search(e.path):
            out.append(e.path)
    return out


def graft_widgets(base, out, *, asset_path: str = ASSET_PATH, pages: str = r"^[^_]",
                  all_pages: bool = False, force: bool = False, manifest=None,
                  log=print) -> Manifest:
    pages_rx = compile_rx(pages, "--pages")
    p = CopyPass(base, out, manifest=manifest)
    mods = mediawiki_modules(p.archive)
    if mods and not force:
        raise ZimRoseError(
            f"the ZIM already carries MediaWiki's widget modules ({', '.join(mods[:3])}); "
            "it does not need this graft. Pass --force to add it anyway.")
    wants = None if all_pages else (lambda t: bool(WIDGET_MARKERS.search(t)))
    if not any_page_needs(p.archive, pages_rx, wants):
        raise ZimRoseError("no page has a collapsible, infobox tabs or a sortable table; "
                           "nothing to graft (--all-pages tags every page anyway)")
    asset = Asset(asset_path, WIDGETS_JS, "text/javascript", "body", defer=True)
    assets = add_assets(p, [asset])
    stats = tag_pages(p, [asset], pages_rx, wants)
    p.notes["graft_widgets"] = notes = {"assets": assets, "mediawiki_modules": mods[:10]}
    m = p.run()
    notes.update(stats)
    m.notes["graft_widgets"] = notes
    m.save(p.manifest_path)
    log(f"widgets: {stats['pages_tagged']} pages tagged, "
        f"{stats['pages_already_tagged']} already tagged; script {assets[asset_path]}")
    if stats["pages_without_head_or_body"]:
        log(f"widgets: pages with no </body>, left alone: {stats['pages_without_head_or_body']}")
    return m


def add_arguments(sp: argparse.ArgumentParser) -> None:
    sp.add_argument("base", help="the ZIM to read")
    sp.add_argument("out", help="the ZIM to write")
    sp.add_argument("--manifest", help="where to write the manifest (default: OUT.manifest.json)")
    sp.add_argument("--asset-path", default=ASSET_PATH,
                    help=f"entry path for the script (default: {ASSET_PATH})")
    sp.add_argument("--pages", default=r"^[^_]",
                    help="regular expression of article paths to process (default: paths "
                    "not starting with _)")
    sp.add_argument("--all-pages", action="store_true",
                    help="tag every article page, not only those with a widget in their HTML")
    sp.add_argument("--force", action="store_true",
                    help="add the script even if the ZIM carries MediaWiki's own modules")


def run(args: argparse.Namespace) -> int:
    graft_widgets(args.base, args.out, asset_path=args.asset_path, pages=args.pages,
                  all_pages=args.all_pages, force=args.force, manifest=args.manifest,
                  log=lambda s: print(s, file=sys.stderr))
    print(f"wrote {args.out}", file=sys.stderr)
    return 0

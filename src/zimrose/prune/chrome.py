"""``zimrose prune chrome``: strip a site's navigation, header and service footer.

For builds that do not come from mwoffliner (zimit captures, local copies,
custom builds), which keep the live site's chrome: side and top navigation
bars, the logo header, and the host's own footer links (terms of service,
privacy policy, support and status links). mwoffliner never captures these,
so they go, and so does the room they took: no padding or margin is left
where they were.

What counts as chrome is site-specific, so it comes from a rules file of
your own, one per wiki or wiki host. Each line is a keyword and its value::

    # wiki.gg chrome
    remove  #mw-navigation, #mw-head, .wikigg-header
    remove  #footer-places, #footer-icons
    style   #content { margin-left: 0 !important; }

* ``remove SELECTOR[, SELECTOR...]``: elements to cut from every page. The
  selectors are CSS: type, ``#id``, ``.class``, attribute tests and the
  descendant and child combinators (no pseudo-classes);
* ``style CSS``: a rule that closes the gap the chrome leaves, such as the
  content column's left margin.

Lines starting with ``#`` and blank lines are ignored. ``--remove`` and
``--style`` add rules from the command line.

Every removed selector is also hidden with ``display: none`` in a small
``<style id="zimrose-chrome">`` in each page's head, together with the
``style`` rules, so chrome a script would add back at runtime stays hidden
too (``--no-hide`` leaves that out). The style is inline: no file is added.
Running the command again on its output replaces that style element and
finds nothing left to cut.

Content is left as it is: a broken link in an article is the site's own and
stays. The entries the chrome used (a logo image, a skin script) stay in the
ZIM; drop them with ``zimrose prune entries`` once ``inspect find`` shows no
page uses them. ``--dry-run`` counts the matches for each selector and writes
nothing.

A selector whose elements all sit inside chrome another selector cuts
(``#top-bar`` inside ``#header``) is reported as matching only inside
removed chrome, not as matching nothing: it is still worth keeping for the
``display: none`` rule, and it is not a typo.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

from zimrose import htmlcut
from zimrose.zimio import (
    CopyPass,
    EntryView,
    Manifest,
    ZimRoseError,
    iter_entries,
    open_archive,
)

STYLE_ID = "zimrose-chrome"
_STYLE_RX = re.compile(rf"""<style\b[^>]*\bid\s*=\s*["']?{STYLE_ID}["']?[^>]*>.*?</style\s*>""",
                       re.IGNORECASE | re.DOTALL)
_HEAD_END = re.compile(r"</head\s*>", re.IGNORECASE)


@dataclass
class ChromeRules:
    remove: list[str] = field(default_factory=list)  # selector groups, as written
    style: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.selectors: list[htmlcut.Selector] = []
        for group in self.remove:
            self.selectors.extend(htmlcut.parse(group))

    def empty(self) -> bool:
        return not self.selectors and not self.style

    def css(self, hide: bool = True) -> str:
        rules = []
        if hide and self.selectors:
            rules.append(",".join(s.text for s in self.selectors) + "{display:none!important}")
        rules.extend(s.strip() for s in self.style if s.strip())
        return "\n".join(rules)


def parse_rules(text: str, source: str = "rules") -> ChromeRules:
    remove, style = [], []
    for n, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        key, _, value = line.partition(" ")
        value = value.strip()
        if key == "remove" and value:
            remove.append(value)
        elif key == "style" and value:
            if "</" in value:
                raise ZimRoseError(f"{source}:{n}: a style rule cannot contain '</'")
            style.append(value)
        else:
            raise ZimRoseError(f"{source}:{n}: expected 'remove SELECTOR' or 'style CSS', "
                               f"got {line!r}")
    return ChromeRules(remove, style)


def load_rules(files=(), remove=(), style=()) -> ChromeRules:
    """Rules from files and from the command line, in that order."""
    rem, sty = [], []
    for f in files:
        path = Path(f)
        if not path.is_file():
            raise ZimRoseError(f"no such rules file: {path}")
        r = parse_rules(path.read_text(encoding="utf-8"), str(path))
        rem += r.remove
        sty += r.style
    for s in style:
        if "</" in s:
            raise ZimRoseError("a style rule cannot contain '</'")
    return ChromeRules(rem + list(remove), sty + list(style))


def strip_page(text: str, rules: ChromeRules, hide: bool = True,
               inside: dict[str, int] | None = None) -> tuple[str, dict[str, int]]:
    """``text`` without the chrome, with the chrome style in its head.

    Returns the new text and the number of elements cut per selector.
    A page without ``</head>`` gets no style element. When ``inside`` is
    given, it counts per selector the matches that went with an element
    another selector already cut (``#top-bar`` inside a cut ``#header``):
    those selectors did match, they just had nothing left to cut.
    """
    found = htmlcut.find(text, rules.selectors) if rules.selectors else []
    counts: dict[str, int] = {}
    outer = htmlcut.outermost(found)
    for e in outer:
        counts[e.selector] = counts.get(e.selector, 0) + 1
    if inside is not None and len(outer) < len(found):
        cut_ids = {id(e) for e in outer}
        for e in found:
            if id(e) not in cut_ids:
                inside[e.selector] = inside.get(e.selector, 0) + 1
    new = htmlcut.cut(text, found) if found else text
    css = rules.css(hide)
    new = _STYLE_RX.sub("", new)
    if css:
        m = _HEAD_END.search(new)
        if m:
            new = new[:m.start()] + f'<style id="{STYLE_ID}">{css}</style>' + new[m.start():]
    return new, counts


def _pages_rx(pages: str | None, exclude) -> tuple[re.Pattern | None, list[re.Pattern]]:
    def comp(rx, what):
        try:
            return re.compile(rx)
        except re.error as e:
            raise ZimRoseError(f"bad regular expression for {what} {rx!r}: {e}") from None
    return (comp(pages, "--pages") if pages else None), [comp(x, "--exclude") for x in exclude]


def _wanted(path, mimetype, pages, exclude) -> bool:
    return (mimetype.startswith("text/html") and (pages is None or bool(pages.search(path)))
            and not any(x.search(path) for x in exclude))


def scan(zim, rules: ChromeRules, pages: str | None = None, exclude=(), sample: int = 3) -> dict:
    """What a run would cut, per selector, without writing."""
    prx, exc = _pages_rx(pages, exclude)
    a = open_archive(zim)
    per: dict[str, dict] = {s.text: {"elements": 0, "pages": 0, "inside_removed": 0,
                                     "examples": []}
                            for s in rules.selectors}
    n = 0
    for e in iter_entries(a):
        if e.is_redirect:
            continue
        it = e.get_item()
        if not _wanted(e.path, it.mimetype, prx, exc):
            continue
        n += 1
        text = bytes(it.content).decode("utf-8", "surrogateescape")
        inside: dict[str, int] = {}
        _, counts = strip_page(text, rules, inside=inside)
        for sel, c in inside.items():
            per[sel]["inside_removed"] += c
        for sel, c in counts.items():
            per[sel]["elements"] += c
            per[sel]["pages"] += 1
            if len(per[sel]["examples"]) < sample:
                per[sel]["examples"].append(e.path)
    return {"html_pages": n, "selectors": per,
            "unmatched": [s for s, v in per.items()
                          if not v["elements"] and not v["inside_removed"]],
            "only_inside_removed": [s for s, v in per.items()
                                    if not v["elements"] and v["inside_removed"]]}


def prune_chrome(base, out, rules: ChromeRules, *, pages: str | None = None, exclude=(),
                 hide: bool = True, manifest=None, log=print) -> Manifest:
    if rules.empty():
        raise ZimRoseError("no chrome rules: give --rules FILE, --remove or --style")
    prx, exc = _pages_rx(pages, exclude)
    p = CopyPass(base, out, manifest=manifest)
    stats = {"html_pages": 0, "pages_changed": 0, "pages_without_head": 0,
             "removed": {s.text: 0 for s in rules.selectors},
             "inside_removed": {s.text: 0 for s in rules.selectors}}

    @p.transform
    def strip(e: EntryView):
        if not _wanted(e.path, e.mimetype, prx, exc):
            return None
        stats["html_pages"] += 1
        text = e.content.decode("utf-8", "surrogateescape")
        new, counts = strip_page(text, rules, hide, inside=stats["inside_removed"])
        for sel, c in counts.items():
            stats["removed"][sel] += c
        if new == text:
            return None
        if not _HEAD_END.search(new) and (hide or rules.style):
            stats["pages_without_head"] += 1
        stats["pages_changed"] += 1
        return new.encode("utf-8", "surrogateescape")

    p.notes["prune_chrome"] = notes = {"remove": rules.remove, "style": rules.style, "hide": hide}
    m = p.run()
    notes.update(stats)
    notes["unmatched"] = [s for s, c in stats["removed"].items()
                          if not c and not stats["inside_removed"][s]]
    notes["only_inside_removed"] = [s for s, c in stats["removed"].items()
                                    if not c and stats["inside_removed"][s]]
    m.notes["prune_chrome"] = notes
    m.save(p.manifest_path)
    total = sum(stats["removed"].values())
    log(f"chrome: {total} elements cut from {stats['pages_changed']} of "
        f"{stats['html_pages']} pages")
    for sel in notes["unmatched"]:
        log(f"chrome: selector matched nothing: {sel}")
    for sel in notes["only_inside_removed"]:
        log(f"chrome: selector matched only inside chrome already cut "
            f"({stats['inside_removed'][sel]} elements): {sel}")
    return m


def add_arguments(sp: argparse.ArgumentParser) -> None:
    sp.add_argument("base", help="the ZIM to read")
    sp.add_argument("out", nargs="?", help="the ZIM to write (not with --dry-run)")
    sp.add_argument("--manifest", help="where to write the manifest (default: OUT.manifest.json)")
    sp.add_argument("--rules", action="append", default=[], type=Path,
                    help="a chrome rules file (repeatable)")
    sp.add_argument("--remove", action="append", default=[],
                    help="a CSS selector of chrome to cut (repeatable)")
    sp.add_argument("--style", action="append", default=[],
                    help="a CSS rule to close the gap chrome leaves (repeatable)")
    sp.add_argument("--pages", help="only HTML entries whose path matches this expression "
                    "(default: every HTML entry)")
    sp.add_argument("--exclude", action="append", default=[],
                    help="regular expression of entry paths to leave alone (repeatable)")
    sp.add_argument("--no-hide", dest="hide", action="store_false",
                    help="do not also hide the removed selectors with CSS")
    sp.add_argument("--dry-run", action="store_true",
                    help="count the matches for each selector; write nothing")


def run(args: argparse.Namespace) -> int:
    rules = load_rules(args.rules, args.remove, args.style)
    if args.dry_run:
        print(json.dumps(scan(args.base, rules, args.pages, args.exclude), indent=1,
                         ensure_ascii=False))
        return 0
    if not args.out:
        raise ZimRoseError("give an output ZIM, or --dry-run to only count")
    prune_chrome(args.base, args.out, rules, pages=args.pages, exclude=args.exclude,
                 hide=args.hide, manifest=args.manifest, log=lambda s: print(s, file=sys.stderr))
    print(f"wrote {args.out}", file=sys.stderr)
    return 0

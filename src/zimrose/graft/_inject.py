"""Shared plumbing for grafts that add a script or stylesheet to article pages.

A graft of this kind adds one or more asset entries (a script, a style
sheet) and puts a tag for each into the pages that need it. Running it again
on its own output refreshes the assets and tags nothing twice.
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass

from zimrose.zimio import (CopyPass, EntryView, ZimRoseError, iter_entries, relative_href,
                           resolve_href)

_HEAD_END = re.compile(r"</head\s*>", re.I)
_BODY_END = re.compile(r"</body\s*>", re.I)
_REF = re.compile(r"""<(?:script|link)\b[^>]*?\b(?:src|href)\s*=\s*(["'])(.*?)\1""", re.I | re.S)


@dataclass(frozen=True)
class Asset:
    path: str
    content: bytes
    mimetype: str
    place: str  # "head" (a stylesheet link) or "body" (a script before </body>)
    defer: bool = False

    def tag(self, page: str) -> str:
        href = html.escape(relative_href(page, self.path))
        if self.mimetype == "text/css":
            return f'<link rel="stylesheet" type="text/css" href="{href}">'
        return f'<script src="{href}"{" defer" if self.defer else ""}></script>'


def referenced(page: str, text: str) -> set[str]:
    """Entry paths the page's script and link tags point to."""
    out = set()
    for m in _REF.finditer(text):
        p = resolve_href(page, html.unescape(m.group(2)))
        if p:
            out.add(p)
    return out


def inject(page: str, text: str, assets: list[Asset]) -> str | None:
    """``text`` with a tag for each asset the page does not reference yet.

    Returns the text unchanged when every asset is already referenced, and
    None when the page has no ``</head>`` or ``</body>`` to put a tag before.
    """
    have = referenced(page, text)
    todo = [a for a in assets if a.path not in have]
    if not todo:
        return text
    head = "".join(a.tag(page) for a in todo if a.place == "head")
    body = "".join(a.tag(page) for a in todo if a.place == "body")
    if head:
        m = _HEAD_END.search(text)
        if not m:
            return None
        text = text[:m.start()] + head + text[m.start():]
    if body:
        ends = list(_BODY_END.finditer(text))
        if not ends:
            return None
        m = ends[-1]
        text = text[:m.start()] + body + text[m.start():]
    return text


def is_page(path: str, mimetype: str, pages: re.Pattern) -> bool:
    return mimetype.startswith("text/html") and bool(pages.search(path))


def compile_rx(rx: str, what: str) -> re.Pattern:
    try:
        return re.compile(rx)
    except re.error as e:
        raise ZimRoseError(f"bad regular expression for {what} {rx!r}: {e}") from None


def any_page_needs(archive, pages: re.Pattern, wants=None) -> bool:
    """True when at least one page matching ``pages`` passes ``wants(text)``.

    Stops at the first such page. A graft checks this first, so it adds no
    asset that no page would use.
    """
    for e in iter_entries(archive):
        if e.is_redirect:
            continue
        it = e.get_item()
        if not is_page(e.path, it.mimetype, pages):
            continue
        if wants is None or wants(bytes(it.content).decode("utf-8", "replace")):
            return True
    return False


def add_assets(p: CopyPass, assets: list[Asset]) -> dict[str, str]:
    """Add or refresh the asset entries; returns what happened to each."""
    out = {}
    for a in assets:
        if p.archive.has_entry_by_path(a.path):
            e = p.archive.get_entry_by_path(a.path)
            if e.is_redirect:
                raise ZimRoseError(f"{a.path} is a redirect in the base; choose another path")
            p.replace(a.path, a.content, a.mimetype)
            same = bytes(e.get_item().content) == a.content
            out[a.path] = "unchanged" if same else "refreshed"
        else:
            p.add(a.path, a.content, a.mimetype)
            out[a.path] = "added"
    return out


def tag_pages(p: CopyPass, assets: list[Asset], pages: re.Pattern, wants=None) -> dict:
    """Register a transform that tags every page matching ``pages``.

    ``wants(text)`` can narrow it further: pages it returns False for are
    left alone. Returns the counters, filled in as the pass runs.
    """
    stats = {"pages_tagged": 0, "pages_already_tagged": 0, "pages_skipped": 0,
             "pages_without_head_or_body": []}

    @p.transform
    def tag(e: EntryView):
        if not is_page(e.path, e.mimetype, pages):
            return None
        text = e.text()
        if wants is not None and not wants(text):
            stats["pages_skipped"] += 1
            return None
        new = inject(e.path, text, assets)
        if new is None:
            if len(stats["pages_without_head_or_body"]) < 20:
                stats["pages_without_head_or_body"].append(e.path)
            return None
        if new == text:
            stats["pages_already_tagged"] += 1
            return None
        stats["pages_tagged"] += 1
        return new.encode("utf-8")

    return stats

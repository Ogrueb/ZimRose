"""mwoffliner's per-article footer: build it, find it, relink it.

mwoffliner ends every article with one line naming the wiki the page comes
from, linking that page on the live wiki, and stating the text licence::

    This article is issued from <a href="https://wiki.example.org/wiki/Page">Example Wiki</a>.
    The text is licensed by <a href="https://...">CC BY-SA 4.0</a>.
    Additional terms may apply for the media files.

Builds that do not come straight from mwoffliner (zimit, local copies,
custom builders) get the same line from ``zimrose graft footer``, and the
helpers here are shared with the commands that check or rewrite it.

Two wordings exist. mwoffliner 1.x wrote "This article is issued from ...
The text is licensed by ...", which is what this project's archives carry
and the default here; mwoffliner 2.x writes "This page is issued from ...
The text is available under ... unless otherwise noted." Both are found by
:func:`find_footer`.
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass

from zimrose import htmlcut

FOOTER_CLASS = "zim-footer"
"""mwoffliner 2.x's class for the footer box; the grafted footer uses it too."""

# mwoffliner 2.x's res/footer.css, inline, so the footer needs no extra file.
FOOTER_STYLE = ("clear:both;border-top:dashed 2px #aaaaaa;padding:0.5em;margin-top:1em;"
                "direction:ltr")

WORDINGS = {
    # mwoffliner 1.x, the project standard
    "article": ("This article is issued from {creator}. The text is licensed by {license}. "
                "Additional terms may apply for the media files."),
    # mwoffliner 2.x (translation/en.json, DISCLAIMER)
    "page": ("This page is issued from {creator}. The text is available under {license} "
             "unless otherwise noted. Additional terms may apply for the media files."),
}
UNKNOWN_LICENCE = "an unknown license"
"""mwoffliner's words (LICENSE_UNKNOWN) when the wiki declares no licence."""

ISSUED_RX = re.compile(r"\bis\s+issued\s+from\b", re.IGNORECASE)
_FOOTER_SELECTORS = htmlcut.parse(f".{FOOTER_CLASS}, .mw-footer, div, footer, p")
_NOINDEX_OPEN = "<!--htdig_noindex-->"
_NOINDEX_CLOSE = "<!--/htdig_noindex-->"
_A_HREF = re.compile(r"""(<a\b[^>]*?\bhref\s*=\s*)(["'])(.*?)\2""", re.IGNORECASE | re.DOTALL)
_A = re.compile(r"""<a\b[^>]*>(.*?)</a\s*>""", re.IGNORECASE | re.DOTALL)


@dataclass(frozen=True)
class Licence:
    name: str = ""
    url: str = ""

    def html(self) -> str:
        label = html.escape(self.name or self.url or UNKNOWN_LICENCE, quote=False)
        if self.url:
            return f'<a class="external text" href="{html.escape(self.url)}">{label}</a>'
        return label


def footer_html(wiki_name: str, page_url: str, licence: Licence, *,
                wording: str = "article", noindex: bool = True) -> str:
    """The footer for one article, as mwoffliner would write it."""
    if wording not in WORDINGS:
        raise ValueError(f"unknown wording {wording!r}; one of {', '.join(WORDINGS)}")
    creator = (f'<a class="external text" href="{html.escape(page_url)}">'
               f"{html.escape(wiki_name, quote=False)}</a>")
    text = WORDINGS[wording].format(creator=creator, license=licence.html())
    box = f'<div class="{FOOTER_CLASS}" style="{FOOTER_STYLE}">{text}</div>'
    return f"{_NOINDEX_OPEN}{box}{_NOINDEX_CLOSE}" if noindex else box


def find_footer(text: str) -> htmlcut.Element | None:
    """The innermost element holding the "is issued from" line, or None.

    The element returned spans the footer box. When mwoffliner's
    ``htdig_noindex`` comments wrap it, ``start`` and ``end`` include them,
    so cutting or replacing the element leaves no empty comment pair.
    """
    m = None
    for m in ISSUED_RX.finditer(text):
        pass  # the footer is the last such line on the page
    if m is None:
        return None
    best = None
    for e in htmlcut.find(text, _FOOTER_SELECTORS):
        if e.inner_start <= m.start() < e.inner_end and (best is None or e.start >= best.start):
            best = e
    if best is None:
        return None
    if text.startswith(_NOINDEX_CLOSE, best.end) and text.endswith(_NOINDEX_OPEN, 0, best.start):
        best = htmlcut.Element(best.tag, best.attrs, best.start - len(_NOINDEX_OPEN),
                               best.inner_start, best.inner_end,
                               best.end + len(_NOINDEX_CLOSE), best.selector)
    return best


def has_footer(text: str) -> bool:
    return find_footer(text) is not None


def footer_link(text: str) -> tuple[str, str] | None:
    """(href, link text) of the footer's source link, or None."""
    f = find_footer(text)
    if f is None:
        return None
    inner = text[f.inner_start:f.inner_end]
    m = ISSUED_RX.search(inner)
    after = inner[m.end():] if m else inner
    a = _A.search(after)
    h = _A_HREF.search(after)
    if not a or not h:
        return None
    return html.unescape(h.group(3)), html.unescape(re.sub(r"<[^>]+>", "", a.group(1)))


def set_footer_link(text: str, url: str, link_text: str | None = None) -> str | None:
    """``text`` with the footer's source link pointed at ``url``.

    Only the first link after "is issued from" changes, and only its href
    (and its text, when ``link_text`` is given). Returns None when the page
    has no footer or the footer has no link.
    """
    f = find_footer(text)
    if f is None:
        return None
    inner = text[f.inner_start:f.inner_end]
    m = ISSUED_RX.search(inner)
    base = f.inner_start + (m.end() if m else 0)
    h = _A_HREF.search(text, base, f.inner_end)
    if not h:
        return None
    text = text[:h.start(3)] + html.escape(url) + text[h.end(3):]
    if link_text is not None:
        a = _A.search(text, h.start())
        if a:
            text = text[:a.start(1)] + html.escape(link_text, quote=False) + text[a.end(1):]
    return text


def replace_footer(text: str, new_footer: str) -> str | None:
    """``text`` with its footer replaced by ``new_footer``; None when it has none."""
    f = find_footer(text)
    if f is None:
        return None
    return text[:f.start] + new_footer + text[f.end:]

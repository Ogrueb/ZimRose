"""Find HTML elements by CSS selector and cut or edit them in place.

ZimRose edits captured pages as text, so that everything it does not touch
stays byte for byte as the scraper wrote it. This module locates elements
with Python's own HTML tokenizer and returns their character offsets; the
caller then cuts, wraps or appends at those offsets.

Supported selectors, enough for site chrome:

* type, ``#id``, ``.class`` and ``*``, combined (``div#footer.a.b``);
* attributes: ``[attr]``, ``[attr=v]``, ``[attr~=v]``, ``[attr^=v]``,
  ``[attr$=v]``, ``[attr*=v]`` (values bare or quoted);
* the descendant (space) and child (``>``) combinators;
* groups separated by commas.

Pseudo-classes and sibling combinators are not supported and are refused.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from html.parser import HTMLParser

from zimrose.zimio import ZimRoseError

VOID = frozenset(["area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"])
# An open element of these kinds is closed by the start of a sibling of the same kind.
_SELF_CLOSING_SIBLINGS = frozenset(["li", "p", "dt", "dd", "tr", "td", "th", "option"])
# The start of one of these closes an open <p>, as in a browser.
_P_CLOSERS = frozenset(["address", "article", "aside", "blockquote", "details", "dialog", "div", "dl", "fieldset", "figcaption", "figure", "footer", "form", "h1", "h2", "h3", "h4", "h5", "h6", "header", "hgroup", "hr", "main", "menu", "nav", "ol", "p", "pre", "section", "table", "ul"])

_COMPOUND = re.compile(
    r"""(?P<tag>\*|[a-zA-Z][\w-]*)?(?P<rest>(?:\#[\w-]+|\.[\w-]+|\[[^\]]+\])*)""")
_PART = re.compile(r"""\#([\w-]+)|\.([\w-]+)|\[\s*([\w:-]+)\s*(?:([~^$*]?=)\s*("[^"]*"|'[^']*'|[^\]\s]*)\s*)?\]""")


@dataclass(frozen=True)
class Compound:
    tag: str | None = None
    id: str | None = None
    classes: tuple[str, ...] = ()
    attrs: tuple[tuple[str, str | None, str | None], ...] = ()

    def matches(self, tag: str, attrs: dict[str, str]) -> bool:
        if self.tag and self.tag != tag:
            return False
        if self.id is not None and attrs.get("id") != self.id:
            return False
        if self.classes:
            have = set((attrs.get("class") or "").split())
            if not have.issuperset(self.classes):
                return False
        for name, op, val in self.attrs:
            if name not in attrs:
                return False
            v = attrs[name] or ""
            if op is None:
                continue
            if op == "=" and v != val:
                return False
            if op == "~=" and val not in v.split():
                return False
            if op == "^=" and not (val and v.startswith(val)):
                return False
            if op == "$=" and not (val and v.endswith(val)):
                return False
            if op == "*=" and not (val and val in v):
                return False
        return True


@dataclass(frozen=True)
class Selector:
    """One selector of a group: compounds joined by combinators, left to right."""

    text: str
    parts: tuple[Compound, ...]
    combinators: tuple[str, ...]  # between parts: " " or ">"

    def matches(self, tag: str, attrs: dict, ancestors: list[tuple[str, dict]]) -> bool:
        if not self.parts[-1].matches(tag, attrs):
            return False
        return _match_up(self.parts[:-1], self.combinators, ancestors)


def _match_up(parts, combs, ancestors) -> bool:
    if not parts:
        return True
    want, comb = parts[-1], combs[-1]
    for i in range(len(ancestors) - 1, -1, -1):
        tag, attrs = ancestors[i]
        if want.matches(tag, attrs) and _match_up(parts[:-1], combs[:-1], ancestors[:i]):
            return True
        if comb == ">":
            return False
    return False


def _parse_compound(text: str, whole: str) -> Compound:
    m = _COMPOUND.fullmatch(text)
    if not m or not text:
        raise ZimRoseError(f"unsupported selector {whole!r} (at {text!r})")
    tag = m.group("tag")
    ident, classes, attrs = None, [], []
    rest = m.group("rest")
    pos = 0
    for p in _PART.finditer(rest):
        if p.start() != pos:
            raise ZimRoseError(f"unsupported selector {whole!r} (at {rest[pos:]!r})")
        pos = p.end()
        if p.group(1):
            ident = p.group(1)
        elif p.group(2):
            classes.append(p.group(2))
        else:
            val = p.group(5)
            if val is not None and val[:1] in "\"'":
                val = val[1:-1]
            attrs.append((p.group(3).lower(), p.group(4), val))
    if pos != len(rest):
        raise ZimRoseError(f"unsupported selector {whole!r} (at {rest[pos:]!r})")
    return Compound(None if tag in (None, "*") else tag.lower(), ident, tuple(classes),
                    tuple(attrs))


def parse(group: str) -> list[Selector]:
    """Parse a selector group (``a, b > c``) into selectors."""
    out = [_parse_one(raw.strip()) for raw in _split_outside_brackets(group, ",") if raw.strip()]
    if not out:
        raise ZimRoseError(f"empty selector {group!r}")
    return out


def _parse_one(s: str) -> Selector:
    if re.search(r"[+~](?![^\[]*\])|:(?![^\[]*\])", s):
        raise ZimRoseError(f"unsupported selector {s!r}: pseudo-classes and sibling "
                           "combinators are not supported")
    tokens = re.findall(r"\[[^\]]*\]|>|\s+|[^\s>\[]+", s)
    if "".join(tokens) != s:
        raise ZimRoseError(f"unsupported selector {s!r}")
    parts: list[Compound] = []
    combs: list[str] = []
    comb, buf = None, ""
    for t in tokens + [" "]:
        if t == ">" or t.isspace():
            if buf:
                if parts:
                    combs.append(comb or " ")
                elif comb == ">":
                    raise ZimRoseError(f"unsupported selector {s!r}: starts with >")
                parts.append(_parse_compound(buf, s))
                buf, comb = "", None
            if t == ">":
                if comb == ">":
                    raise ZimRoseError(f"unsupported selector {s!r}")
                comb = ">"
            else:
                comb = comb or " "
        else:
            buf += t
    if comb == ">" or not parts:
        raise ZimRoseError(f"unsupported selector {s!r}")
    return Selector(s, tuple(parts), tuple(combs))


def _split_outside_brackets(s: str, sep: str) -> list[str]:
    out, depth, cur = [], 0, ""
    for ch in s:
        if ch == "[":
            depth += 1
        elif ch == "]":
            depth = max(0, depth - 1)
        if ch == sep and depth == 0:
            out.append(cur)
            cur = ""
        else:
            cur += ch
    out.append(cur)
    return out


@dataclass
class Element:
    """A located element: ``text[start:end]`` is all of it, ``text[inner_start:inner_end]``
    its content (empty for void elements)."""

    tag: str
    attrs: dict
    start: int
    inner_start: int
    inner_end: int
    end: int
    selector: str = ""


@dataclass
class _Open:
    tag: str
    attrs: dict
    start: int
    inner_start: int
    hits: list = field(default_factory=list)


class _Finder(HTMLParser):
    def __init__(self, text: str, selectors: list[Selector]) -> None:
        super().__init__(convert_charrefs=False)
        self.text = text
        self.selectors = selectors
        self.found: list[Element] = []
        self.stack: list[_Open] = []
        self._lines = [0]
        for m in re.finditer("\n", text):
            self._lines.append(m.end())

    def _offset(self) -> int:
        line, col = self.getpos()
        return self._lines[line - 1] + col

    def _hits(self, tag, attrs) -> list[str]:
        anc = [(o.tag, o.attrs) for o in self.stack]
        return [s.text for s in self.selectors if s.matches(tag, attrs, anc)]

    def _close(self, o: _Open, inner_end: int, end: int) -> None:
        for s in o.hits:
            self.found.append(Element(o.tag, o.attrs, o.start, o.inner_start, inner_end, end, s))

    def handle_starttag(self, tag, attrs_list):
        start = self._offset()
        raw = self.get_starttag_text() or ""
        after = start + len(raw)
        attrs = {k.lower(): (v if v is not None else "") for k, v in attrs_list}
        if self.stack and ((tag in _SELF_CLOSING_SIBLINGS and self.stack[-1].tag == tag)
                           or (tag in _P_CLOSERS and self.stack[-1].tag == "p")):
            self._close(self.stack.pop(), start, start)
        hits = self._hits(tag, attrs)
        if tag in VOID:
            for s in hits:
                self.found.append(Element(tag, attrs, start, after, after, after, s))
            return
        self.stack.append(_Open(tag, attrs, start, after, hits))

    def handle_startendtag(self, tag, attrs_list):
        start = self._offset()
        after = start + len(self.get_starttag_text() or "")
        attrs = {k.lower(): (v if v is not None else "") for k, v in attrs_list}
        for s in self._hits(tag, attrs):
            self.found.append(Element(tag, attrs, start, after, after, after, s))

    def handle_endtag(self, tag):
        start = self._offset()
        gt = self.text.find(">", start)
        end = len(self.text) if gt < 0 else gt + 1
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i].tag == tag:
                break
        else:
            return
        while len(self.stack) > i + 1:
            self._close(self.stack.pop(), start, start)
        self._close(self.stack.pop(), start, end)

    def finish(self) -> list[Element]:
        self.close()
        n = len(self.text)
        while self.stack:
            self._close(self.stack.pop(), n, n)
        self.found.sort(key=lambda e: (e.start, -e.end))
        return self.found


def find(text: str, selectors: list[Selector] | str) -> list[Element]:
    """Every element matching any of ``selectors``, in document order."""
    if isinstance(selectors, str):
        selectors = parse(selectors)
    if not selectors:
        return []
    f = _Finder(text, selectors)
    f.feed(text)
    return f.finish()


def outermost(elements: list[Element]) -> list[Element]:
    """The elements not inside another one of the list."""
    out: list[Element] = []
    for e in sorted(elements, key=lambda e: (e.start, -e.end)):
        if out and e.start < out[-1].end:
            continue
        out.append(e)
    return out


def cut(text: str, elements: list[Element]) -> str:
    """``text`` without the given elements (nested ones are cut once)."""
    keep, pos = [], 0
    for e in outermost(elements):
        keep.append(text[pos:e.start])
        pos = e.end
    keep.append(text[pos:])
    return "".join(keep)

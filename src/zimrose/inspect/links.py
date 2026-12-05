"""``zimrose inspect links``: every internal reference resolves to an entry.

Reads every HTML entry and follows ``href``, ``src``, ``poster``, ``data``
and every ``srcset`` candidate, plus the ``url(...)`` references in CSS
entries and in ``style`` attributes and elements. A reference that is not
external (no scheme or host) must resolve, relative to the page, to an entry
of the ZIM. Fragments and query strings are ignored for the lookup.

Exit status 0 when every reference resolves, 1 otherwise. ``--ignore``
takes a file of known breakages (one ``page<TAB>reference`` or one bare
reference per line), for links that are broken on the live site too:
archives mirror the source, so those stay.
"""

from __future__ import annotations

import argparse
import json
import re
from collections import Counter
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path

from zimrose.zimio import iter_entries, open_archive, resolve_href

_CSS_URL = re.compile(r"""url\(\s*(?:"([^"]*)"|'([^']*)'|([^)\s]*))\s*\)""", re.I)
_CSS_IMPORT = re.compile(r"""@import\s+(?:"([^"]*)"|'([^']*)')""", re.I)
_REF_ATTRS = {"href", "src", "poster", "data"}
_SKIP_REL = {"dns-prefetch", "preconnect", "canonical", "alternate"}


def css_refs(text: str) -> list[str]:
    out = []
    for m in _CSS_URL.finditer(text):
        out.append(next(g for g in m.groups() if g is not None))
    for m in _CSS_IMPORT.finditer(text):
        out.append(m.group(1) or m.group(2))
    return [u for u in out if u]


class _Refs(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.refs: list[tuple[str, str]] = []
        self._style = False

    def handle_starttag(self, tag, attrs):
        d = dict(attrs)
        rel = set((d.get("rel") or "").lower().split())
        if tag == "link" and rel & _SKIP_REL:
            return
        for k, v in attrs:
            if not v:
                continue
            if k in _REF_ATTRS:
                self.refs.append((f"{tag}/{k}", v))
            elif k == "srcset":
                for cand in v.split(","):
                    cand = cand.strip()
                    if cand:
                        self.refs.append((f"{tag}/srcset", cand.split()[0]))
            elif k == "style":
                self.refs += [(f"{tag}/style", u) for u in css_refs(v)]
        if tag == "style":
            self._style = True

    def handle_endtag(self, tag):
        if tag == "style":
            self._style = False

    def handle_data(self, data):
        if self._style:
            self.refs += [("style", u) for u in css_refs(data)]


@dataclass
class LinkReport:
    pages: int = 0
    stylesheets: int = 0
    internal: int = 0
    external: int = 0
    ignored: int = 0
    unresolved: list[tuple[str, str, str]] = field(default_factory=list)
    unparsable: list[tuple[str, str]] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.unresolved and not self.unparsable


def load_ignore(path: str | Path | None) -> tuple[set[tuple[str, str]], set[str]]:
    pairs, bare = set(), set()
    if not path:
        return pairs, bare
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        if "\t" in line:
            page, ref = line.split("\t", 1)
            pairs.add((page, ref.strip()))
        else:
            bare.add(line.strip())
    return pairs, bare


def walk(zim, *, ignore: str | Path | None = None, pages: str | None = None) -> LinkReport:
    a = open_archive(zim)
    pairs, bare = load_ignore(ignore)
    only = re.compile(pages) if pages else None
    r = LinkReport()
    for e in iter_entries(a):
        if e.is_redirect:
            continue
        it = e.get_item()
        mime = it.mimetype.lower()
        if only and not only.search(e.path):
            continue
        if mime.startswith("text/html"):
            r.pages += 1
            p = _Refs()
            try:
                p.feed(bytes(it.content).decode("utf-8"))
                p.close()
            except Exception as x:  # noqa: BLE001 - report and go on
                r.unparsable.append((e.path, str(x)))
                continue
            refs = p.refs
        elif mime.startswith("text/css"):
            r.stylesheets += 1
            refs = [("css", u) for u in css_refs(bytes(it.content).decode("utf-8", "replace"))]
        else:
            continue
        for kind, ref in refs:
            target = resolve_href(e.path, ref)
            if target is None:
                if not ref.startswith(("#", "data:", "javascript:")):
                    r.external += 1
                continue
            r.internal += 1
            if a.has_entry_by_path(target):
                continue
            if (e.path, ref) in pairs or ref in bare or target in bare:
                r.ignored += 1
                continue
            r.unresolved.append((e.path, kind, ref))
    return r


def add_arguments(sp: argparse.ArgumentParser) -> None:
    sp.add_argument("zim")
    sp.add_argument("--ignore", type=Path,
                    help="file of known breakages: 'page<TAB>reference' or a bare reference "
                    "per line")
    sp.add_argument("--pages", help="only check entries whose path matches this expression")
    sp.add_argument("--report", type=Path, help="write every unresolved reference here (TSV)")
    sp.add_argument("--json", action="store_true", help="print the summary as JSON")
    sp.add_argument("--max", type=int, default=30, help="unresolved references to print")


def run(args: argparse.Namespace) -> int:
    r = walk(args.zim, ignore=args.ignore, pages=args.pages)
    if args.report:
        args.report.write_text("".join("\t".join(u) + "\n" for u in r.unresolved),
                               encoding="utf-8")
    top = Counter(ref for _, _, ref in r.unresolved).most_common(10)
    summary = {"html_pages": r.pages, "stylesheets": r.stylesheets,
               "internal_refs": r.internal, "external_refs": r.external,
               "ignored": r.ignored, "unresolved": len(r.unresolved),
               "unparsable_pages": len(r.unparsable), "ok": r.ok}
    if args.json:
        summary["most_common_unresolved"] = top
        print(json.dumps(summary, indent=1))
    else:
        print(", ".join(f"{k.replace('_', ' ')} {v}" for k, v in summary.items() if k != "ok"))
        for page, kind, ref in r.unresolved[:args.max]:
            print(f"  {page}  {kind}  {ref}")
        if len(r.unresolved) > args.max:
            print(f"  ... and {len(r.unresolved) - args.max} more"
                  + (f" (all in {args.report})" if args.report else ""))
        for page, err in r.unparsable[:args.max]:
            print(f"  unparsable {page}: {err}")
        print("PASS" if r.ok else "FAIL")
    return 0 if r.ok else 1

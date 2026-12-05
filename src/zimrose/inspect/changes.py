"""``zimrose inspect changes``: fail on any difference the manifest does not list.

Compares every entry of the base and the output: path, kind (item or
redirect), title, mimetype, content (by SHA-256) and redirect target; then
the main page, metadata, illustrations and the front-article count. A
difference is accepted only where the manifest declares it:

* ``added``, ``replaced``, ``removed``, ``redirected``: entry paths;
* ``metadata_edited``: metadata keys, illustrations as ``Illustration_48x48@1``;
* ``main_path``: the main page a pass moved on purpose;
* ``added_articles``: how many front articles the pass added (negative for
  removed).

Manifests written by older tools with the same keys are read too. Exit
status 0 means PASS, 1 FAIL.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from dataclasses import dataclass, field

from zimrose.zimio import Manifest, iter_entries, main_path, open_archive


def _entries(archive) -> dict[str, tuple]:
    d = {}
    for e in iter_entries(archive):
        if e.is_redirect:
            d[e.path] = ("redirect", e.title, e.get_redirect_entry().path)
        else:
            it = e.get_item()
            d[e.path] = ("item", e.title, it.mimetype, hashlib.sha256(bytes(it.content)).digest())
    return d


@dataclass
class ChangeReport:
    base_entries: int = 0
    out_entries: int = 0
    base_articles: int = 0
    out_articles: int = 0
    failures: list[str] = field(default_factory=list)
    unused: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.failures


def compare(base, out, manifest: Manifest) -> ChangeReport:
    A, B = open_archive(base), open_archive(out)
    a, b = _entries(A), _entries(B)
    r = ChangeReport(len(a), len(b), A.article_count, B.article_count)
    fails = r.failures
    listed = manifest.listed()
    edited = set(manifest.metadata_edited)

    for p, va in a.items():
        vb = b.get(p)
        if vb is None:
            if p not in listed:
                fails.append(f"missing {p}")
        elif va != vb and p not in listed:
            what = "redirect target" if va[0] == vb[0] == "redirect" else (
                "kind" if va[0] != vb[0] else "title" if va[1] != vb[1] else
                "mimetype" if va[2] != vb[2] else "content")
            fails.append(f"changed {p} ({what})")
    for p in b:
        if p not in a and p not in listed:
            fails.append(f"unlisted new {p}")
    for p in manifest.added:
        if p not in b:
            fails.append(f"listed as added but absent: {p}")
    for p in manifest.removed:
        if p in b:
            fails.append(f"listed as removed but present: {p}")
    for p in sorted(listed):
        if p in a and p in b and a[p] == b[p]:
            r.unused.append(p)

    want = manifest.main_path or main_path(A)
    if main_path(B) != want:
        fails.append(f"main page is {main_path(B)!r}, expected {want!r}")

    ka = {k for k in A.metadata_keys if k != "Counter"}
    kb = {k for k in B.metadata_keys if k != "Counter"}
    for k in sorted(ka | kb):
        if k in edited:
            continue
        if k not in kb:
            fails.append(f"metadata {k} missing")
        elif k not in ka:
            fails.append(f"metadata {k} added")
        elif bytes(A.get_metadata(k)) != bytes(B.get_metadata(k)):
            fails.append(f"metadata {k} differs")

    want_articles = A.article_count + int(manifest.added_articles or 0)
    if B.article_count != want_articles:
        fails.append(f"front articles {B.article_count}, expected {A.article_count}"
                     f"{int(manifest.added_articles or 0):+d} = {want_articles}")
    return r


def add_arguments(sp: argparse.ArgumentParser) -> None:
    sp.add_argument("base", help="the ZIM the pass read")
    sp.add_argument("out", help="the ZIM the pass wrote")
    sp.add_argument("manifest", nargs="?",
                    help="the pass's manifest (default: OUT.manifest.json); "
                    "use --none for an identity check")
    sp.add_argument("--none", action="store_true",
                    help="expect no differences at all (no manifest)")
    sp.add_argument("--json", action="store_true", help="print the report as JSON")
    sp.add_argument("--max", type=int, default=50, help="failures to print (default 50)")


def run(args: argparse.Namespace) -> int:
    if args.none:
        m = Manifest()
    else:
        m = Manifest.load(args.manifest or Manifest.default_path(args.out))
    r = compare(args.base, args.out, m)
    if args.json:
        print(json.dumps({"ok": r.ok, "base_entries": r.base_entries, "out_entries": r.out_entries,
                          "base_articles": r.base_articles, "out_articles": r.out_articles,
                          "failures": r.failures, "listed_but_unchanged": r.unused}, indent=1))
    else:
        print(f"entries {r.base_entries} -> {r.out_entries}, "
              f"front articles {r.base_articles} -> {r.out_articles}")
        if r.unused:
            print(f"note: {len(r.unused)} listed entries are unchanged")
        print("PASS" if r.ok else "FAIL")
        for f in r.failures[:args.max]:
            print("  " + f)
        if len(r.failures) > args.max:
            print(f"  ... and {len(r.failures) - args.max} more")
    return 0 if r.ok else 1

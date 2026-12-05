"""``zimrose prune entries``: drop entries matching given paths, patterns or hosts.

For what should not be in the ZIM at all: third-party files a zimit capture
saved (analytics, ads, social widgets), broken captures, a landing page a
merge carried in, or the overrun of a hydrate. Every rule is an argument or a
file of your own:

* ``--path PATH``: one exact entry path (repeatable);
* ``--paths-file FILE``: exact paths, one per line (``#`` starts a comment);
* ``--match REGEX``: entry paths the regular expression finds (``re.search``);
* ``--host HOST``: in a zimit ZIM, whose paths start with the host
  (``www.example.com/...``, or ``-/www.example.com/...`` from warc2zim 2.4
  on), every entry on that host or a subdomain of it;
* ``--keep REGEX``: never drop paths it finds, whatever matched them.

A redirect whose target is dropped is dropped with it. The main page is never
dropped: a rule that would drop it is an error. ``--dry-run`` lists what
would go, with entry counts and bytes for each rule, and writes nothing.

Nothing here decides on its own that an entry is unused: a page can build
paths at runtime, so "orphan" pruning is deliberately not offered.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

from zimrose.zimio import (CopyPass, Manifest, ZimRoseError, iter_entries, main_path,
                           open_archive, strip_marker)


@dataclass
class DropRules:
    paths: set[str] = field(default_factory=set)
    patterns: list[str] = field(default_factory=list)
    hosts: list[str] = field(default_factory=list)
    keep: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        def comp(rx):
            try:
                return re.compile(rx)
            except re.error as e:
                raise ZimRoseError(f"bad regular expression {rx!r}: {e}") from None
        self._patterns = [(rx, comp(rx)) for rx in self.patterns]
        self._keep = [comp(rx) for rx in self.keep]
        self.hosts = [h.lower().strip(".") for h in self.hosts]

    def empty(self) -> bool:
        return not (self.paths or self.patterns or self.hosts)

    def rule_for(self, path: str) -> str | None:
        """The first rule that drops ``path``, or None."""
        if any(k.search(path) for k in self._keep):
            return None
        if path in self.paths:
            return "path"
        for rx, c in self._patterns:
            if c.search(path):
                return f"match {rx}"
        if self.hosts:
            first = strip_marker(path).split("/", 1)[0].lower()
            for h in self.hosts:
                if first == h or first.endswith("." + h):
                    return f"host {h}"
        return None


def read_paths_file(path: str | Path) -> set[str]:
    out = set()
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        line = line.split("#", 1)[0].strip() if not line.lstrip().startswith("#") else ""
        if line:
            out.add(line)
    return out


def plan(archive, rules: DropRules) -> tuple[dict[str, str], dict[str, dict]]:
    """Entries to drop (path -> rule) and a summary per rule."""
    drop: dict[str, str] = {}
    summary: dict[str, dict] = {}
    redirects = []
    for e in iter_entries(archive):
        if e.is_redirect:
            redirects.append(e)
        rule = rules.rule_for(e.path)
        if rule is None:
            continue
        drop[e.path] = rule
        s = summary.setdefault(rule, {"entries": 0, "bytes": 0, "sample": []})
        s["entries"] += 1
        if not e.is_redirect:
            s["bytes"] += e.get_item().size
        if len(s["sample"]) < 5:
            s["sample"].append(e.path)
    # redirects into dropped entries go too (following chains)
    changed = True
    while changed:
        changed = False
        for e in redirects:
            if e.path in drop:
                continue
            target = e.get_redirect_entry().path
            if target in drop:
                drop[e.path] = "redirect to a dropped entry"
                s = summary.setdefault(drop[e.path], {"entries": 0, "bytes": 0, "sample": []})
                s["entries"] += 1
                if len(s["sample"]) < 5:
                    s["sample"].append(e.path)
                changed = True
    missing = sorted(p for p in rules.paths if not archive.has_entry_by_path(p))
    if missing:
        summary["not in the ZIM"] = {"entries": len(missing), "bytes": 0, "sample": missing[:5]}
    return drop, summary


def prune_entries(base, out, rules: DropRules, *, dry_run: bool = False, manifest=None,
                  log=print) -> tuple[Manifest | None, dict]:
    if rules.empty():
        raise ZimRoseError("nothing to drop: give --path, --paths-file, --match or --host")
    a = open_archive(base)
    drop, summary = plan(a, rules)
    mp = main_path(a)
    if mp and (mp in drop or (a.has_main_entry and a.main_entry.path in drop)):
        raise ZimRoseError(f"the rules would drop the main page {mp}; add --keep for it")
    for rule, s in summary.items():
        log(f"{rule}: {s['entries']} entries, {s['bytes']} bytes, e.g. {s['sample'][:3]}")
    if dry_run:
        return None, {"drop": drop, "summary": summary}
    with CopyPass(base, out, manifest=manifest) as p:
        for path in drop:
            p.remove(path)
        p.notes["prune_entries"] = {"rules": {"paths": len(rules.paths),
                                              "match": rules.patterns, "host": rules.hosts,
                                              "keep": rules.keep},
                                    "summary": summary}
    log(f"dropped {len(drop)} entries")
    return p.manifest, {"drop": drop, "summary": summary}


def add_arguments(sp: argparse.ArgumentParser) -> None:
    sp.add_argument("base", help="the ZIM to read")
    sp.add_argument("out", nargs="?", help="the ZIM to write (not with --dry-run)")
    sp.add_argument("--manifest", help="where to write the manifest (default: OUT.manifest.json)")
    sp.add_argument("--path", action="append", default=[], help="an exact entry path (repeatable)")
    sp.add_argument("--paths-file", action="append", default=[],
                    help="a file of exact entry paths, one per line (repeatable)")
    sp.add_argument("--match", action="append", default=[], metavar="REGEX",
                    help="drop entry paths this regular expression finds (repeatable)")
    sp.add_argument("--host", action="append", default=[],
                    help="drop entries whose first path segment is this host or a "
                    "subdomain of it, as in zimit ZIMs (repeatable)")
    sp.add_argument("--keep", action="append", default=[], metavar="REGEX",
                    help="never drop paths this regular expression finds (repeatable)")
    sp.add_argument("--dry-run", action="store_true", help="list what would go; write nothing")
    sp.add_argument("--report", help="also write the plan as JSON to this file")


def run(args: argparse.Namespace) -> int:
    paths = set(args.path)
    for f in args.paths_file:
        paths |= read_paths_file(f)
    rules = DropRules(paths=paths, patterns=args.match, hosts=args.host, keep=args.keep)
    if not args.dry_run and not args.out:
        raise ZimRoseError("give an output ZIM, or --dry-run to only list")
    log = lambda s: print(s, file=sys.stderr)  # noqa: E731
    _, report = prune_entries(args.base, args.out, rules, dry_run=args.dry_run,
                              manifest=args.manifest, log=log)
    if args.report:
        Path(args.report).write_text(json.dumps(report, indent=1, ensure_ascii=False) + "\n",
                                     encoding="utf-8")
    if not args.dry_run:
        print(f"wrote {args.out}", file=sys.stderr)
    return 0

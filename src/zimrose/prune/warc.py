"""``zimrose prune warc``: drop unwanted records from WARC files before they become a ZIM.

Copies each WARC to ``--out-dir``, leaving out every record (request,
response, revisit, metadata, resource) whose ``WARC-Target-URI`` matches a
``--drop`` regular expression or lies on a ``--host``. The input files are
only read, and the command refuses to write over one. A JSON report lists the
records and bytes dropped for each rule, per file.

Typical use: take third-party or broken captures out of a zimit crawl kept
with ``--keep``, then run warc2zim on the filtered copies.

Needs the ``warc`` extra (``pip install "zimrose[warc]"``), which the Docker
image includes.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path
from urllib.parse import urlsplit

from zimrose.zimio import ZimRoseError


class UriRules:
    def __init__(self, drop: list[str], hosts: list[str]) -> None:
        self.rules: list[tuple[str, object]] = []
        for rx in drop:
            try:
                self.rules.append((rx, re.compile(rx)))
            except re.error as e:
                raise ZimRoseError(f"bad regular expression {rx!r}: {e}") from None
        self.hosts = [h.lower().strip(".") for h in hosts]

    def rule_for(self, uri: str) -> str | None:
        if not uri:
            return None
        for rx, c in self.rules:
            if c.search(uri):
                return rx
        if self.hosts:
            host = (urlsplit(uri).hostname or "").lower()
            for h in self.hosts:
                if host == h or host.endswith("." + h):
                    return f"host {h}"
        return None

    def names(self) -> list[str]:
        return [rx for rx, _ in self.rules] + [f"host {h}" for h in self.hosts]


def filter_warc(src: Path, dst: Path, rules: UriRules) -> dict:
    try:
        from warcio.archiveiterator import ArchiveIterator
        from warcio.warcwriter import WARCWriter
    except ImportError:
        raise ZimRoseError('prune warc needs warcio: pip install "zimrose[warc]"') from None
    st = {"kept": 0, "dropped": {n: {"records": 0, "bytes": 0} for n in rules.names()}}
    part = dst.with_name(dst.name + ".part")
    gz = src.name.endswith(".gz")
    with open(src, "rb") as fi, open(part, "wb") as fo:
        w = WARCWriter(fo, gzip=gz)
        for r in ArchiveIterator(fi):
            hit = rules.rule_for(r.rec_headers.get_header("WARC-Target-URI") or "")
            if hit:
                d = st["dropped"][hit]
                d["records"] += 1
                d["bytes"] += int(r.rec_headers.get_header("Content-Length") or 0)
                r.content_stream().read()
                continue
            w.write_record(r)
            st["kept"] += 1
    os.replace(part, dst)
    return st


def prune_warc(warcs: list[str | Path], out_dir: str | Path, rules: UriRules, *,
               report: str | Path | None = None, log=print) -> dict:
    if not rules.names():
        raise ZimRoseError("nothing to drop: give --drop or --host")
    out_dir = Path(out_dir)
    files = []
    for w in warcs:
        w = Path(w)
        if w.is_dir():
            files += sorted(x for x in w.iterdir() if x.name.endswith((".warc", ".warc.gz")))
        elif w.is_file():
            files.append(w)
        else:
            raise ZimRoseError(f"no such WARC: {w}")
    if not files:
        raise ZimRoseError("no WARC files given")
    names = [f.name for f in files]
    dupes = {n for n in names if names.count(n) > 1}
    if dupes:
        raise ZimRoseError(f"two inputs share a file name, which would collide in "
                           f"--out-dir: {sorted(dupes)[:3]}")
    out_dir.mkdir(parents=True, exist_ok=True)
    rep = {"rules": rules.names(), "files": {}}
    for f in files:
        dst = out_dir / f.name
        if dst.resolve() == f.resolve():
            raise ZimRoseError(f"refusing to write over the input {f}; choose another --out-dir")
        st = filter_warc(f, dst, rules)
        rep["files"][str(f)] = st
        dropped = sum(d["records"] for d in st["dropped"].values())
        log(f"{f.name}: kept {st['kept']}, dropped {dropped}")
    if report:
        Path(report).write_text(json.dumps(rep, indent=1) + "\n", encoding="utf-8")
    return rep


def add_arguments(sp: argparse.ArgumentParser) -> None:
    sp.add_argument("warcs", nargs="+", help="WARC files (.warc or .warc.gz) or folders of them")
    sp.add_argument("--out-dir", required=True, help="where to write the filtered copies")
    sp.add_argument("--drop", action="append", default=[], metavar="REGEX",
                    help="drop records whose target URI this regular expression finds (repeatable)")
    sp.add_argument("--host", action="append", default=[],
                    help="drop records for this host and its subdomains (repeatable)")
    sp.add_argument("--report", help="write the JSON report here (default: OUT-DIR/prune-warc.json)")


def run(args: argparse.Namespace) -> int:
    rules = UriRules(args.drop, args.host)
    report = args.report or str(Path(args.out_dir) / "prune-warc.json")
    prune_warc(args.warcs, args.out_dir, rules, report=report,
               log=lambda s: print(s, file=sys.stderr))
    print(f"wrote {args.out_dir} and {report}", file=sys.stderr)
    return 0

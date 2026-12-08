"""``zimrose inspect leaks``: find traces of the machine a ZIM was built on.

Reads every entry path, title, redirect target, metadata value and the
content of every text entry (HTML, CSS, JavaScript, SVG, JSON, XML, plain
text) and reports:

``private-ip``
    10/8, 172.16/12, 192.168/16, 169.254/16 and 127/8 addresses
``local-host``
    localhost, host.docker.internal and hosts under .local, .lan,
    .internal, .localdomain or .home.arpa
``bare-host``
    an http(s) URL whose host has no dot, such as a container or LAN name
``fs-path``
    Windows drive paths, UNC paths, and Unix paths under /home, /Users,
    /mnt, /root, /var/www, /var/lib, /tmp, /data, /opt, /srv, /workspace, /app
``local-name``
    each ``--name`` you give, case-insensitive, as a whole word: the local
    copy's site name, database name, host, user name, project name...
``canonical-host``
    with ``--live-host``: a canonical link to any other host
``scraper-nonneutral``
    a Scraper metadata value that is not just tool names and versions
    (``mwoffliner 2.1.1``, ``zimit 3.1.3, warc2zim 2.3.1``)
``db-name``
    with ``--db-name``: MediaWiki configuration (wgDBname, wgWikiID, cookie
    prefix, module-store key) with any other value. Without it, the same
    configuration holding MediaWiki's installer default ``my_wiki``, which no
    live wiki is likely to use

The generic rules need no list, so unknown leaks are caught too.
``--ignore`` takes reviewed false positives: per line, the rule name (as the
report prints it in brackets, not the entry path), a TAB, then the exact
matched text. Blank lines and lines starting with ``#`` are skipped::

    # rule<TAB>exact match (shown here with <TAB>; write a real TAB)
    private-ip<TAB>192.168.1.1
    bare-host<TAB>http://http
    fs-path<TAB>C:\\Program

Any other line stops the command with its line number. Exit status 0 when
clean, 1 when anything is found.
"""

from __future__ import annotations

import argparse
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

from zimrose.zimio import ZimRoseError, iter_entries, open_archive

RULES = ("private-ip", "local-host", "bare-host", "fs-path", "local-name", "canonical-host",
         "scraper-nonneutral", "db-name")
# MediaWiki's installer suggests this database name; a live wiki rarely keeps it
INSTALLER_DB_NAMES = ("my_wiki",)

TEXT_MIMES = ("text/", "application/javascript", "application/json", "application/xml",
              "image/svg+xml", "application/x-javascript", "application/xhtml+xml",
              "application/ld+json", "application/manifest+json")

OCT = r"(?:25[0-5]|2[0-4]\d|1?\d?\d)"
IP_RX = re.compile(
    rf"(?<![\d.])(?:10\.{OCT}\.{OCT}\.{OCT}|192\.168\.{OCT}\.{OCT}|172\.(?:1[6-9]|2\d|3[01])\.{OCT}\.{OCT}"
    rf"|169\.254\.{OCT}\.{OCT}|127\.{OCT}\.{OCT}\.{OCT})(?![\d])")
HOST_RX = re.compile(
    r"(?<![\w.-])(?:localhost|host\.docker\.internal)(?![\w-])"
    # a name under a local-only suffix, only where it is used as a host: after
    # // or @, or before a port or path (so "obj.local" in a script is not one)
    r"|(?:(?<=//)|(?<=@))[\w-]+(?:\.[\w-]+)*\.(?:local|lan|internal|localdomain|home\.arpa)(?![\w-])"
    r"|(?<![\w.-])[\w-]+(?:\.[\w-]+)*\.(?:local|lan|internal|localdomain|home\.arpa)(?=:\d|/)",
    re.I)
BARE_URL_RX = re.compile(r"https?://([A-Za-z0-9_-]{2,})(?=[/:?#\"'<>\s)]|$)")
FS_RX = re.compile(
    r"(?<![\w\\])[A-Za-z]:[\\/](?![\\/])[^\s\"'<>]{0,80}"
    # \\server\share, but not a script's escaped "\\x20\\t" or "\\s\\d"
    r"|(?<![\\\[])\\\\(?![xX][0-9a-fA-F]{2}\\|[uU][0-9a-fA-F]{4}\\)[A-Za-z][\w.$-]+\\[\w$][^\s\"'<>]{0,80}"
    r"|(?<![\w.:/~-])/(?:home|Users|mnt|root|var/www|var/lib|tmp|data|opt|srv|workspace|app)"
    r"/[^\s\"'<>]{1,80}")
CANON_RX = re.compile(r"<link\b[^>]*\brel=[\"']canonical[\"'][^>]*>", re.I)
HREF_RX = re.compile(r"href=[\"']([^\"']*)[\"']", re.I)
_TOOL = r"[A-Za-z][\w.-]*[ /]v?\d[\w.+-]*"
_ENTRY = rf"{_TOOL}(?:\s*\(\s*{_TOOL}\s*\))?"
SCRAPER_RX = re.compile(rf"^{_ENTRY}(?:\s*(?:\+|,|;|/)\s*{_ENTRY})*$")
DBNAME_RX = re.compile(r"\b(wgDBname|wgWikiID)\\?[\"']?\s*[:=,]\s*\\?[\"']([^\"'\\]*)", re.I)
COOKIE_RX = re.compile(r"\b(wgCookiePrefix|cookiePrefix)\\?[\"']?\s*[:=,]\s*\\?[\"']([^\"'\\]*)", re.I)
COOKIEJS_RX = re.compile(r"[\"']prefix[\"']\s*:\s*[\"']([^\"']*)[\"']")
STORE_RX = re.compile(r"MediaWikiModuleStore:([^\"'\s\\]*)")
# Drawing programs record the author's own file paths in SVG attributes
# (sodipodi:docbase, inkscape:export-filename). They come from the source
# wiki, not from the build, so they are not reported.
SVG_EDITOR_ATTR = re.compile(r"""\b(?:sodipodi|inkscape):[\w-]+\s*=\s*(?:"[^"]*"|'[^']*')""")


class Scanner:
    """Collects hits; feed it with :meth:`scan_entry` and :meth:`scan_metadata`."""

    def __init__(self, names=(), live_hosts=(), ignore=(), examples=5,
                 db_name: str | None = None) -> None:
        self.names = [re.compile(rf"(?<![A-Za-z0-9]){re.escape(n)}(?![A-Za-z0-9])", re.I)
                      for n in names if n]
        self.live = {h.lower() for h in live_hosts}
        self.ignore = set(ignore)
        self.db_name = db_name
        self.max_examples = examples
        self.counts: Counter = Counter()
        self.examples: dict[str, list] = defaultdict(list)
        self.entries_with_hits: dict[str, set] = defaultdict(set)
        self.scanned: Counter = Counter()

    def _hit(self, rule, entry, field, text, start, end) -> None:
        match = text[start:end]
        if (rule, match) in self.ignore:
            return
        self.counts[(rule, field)] += 1
        self.entries_with_hits[rule].add(entry)
        ex = self.examples[rule]
        if len(ex) < self.max_examples:
            ex.append({"entry": entry, "field": field, "match": match[:120],
                       "context": text[max(0, start - 50):end + 50].replace("\n", " ")})

    def scan_text(self, entry: str, field: str, text: str) -> None:
        if not text:
            return
        for rx, rule in ((IP_RX, "private-ip"), (HOST_RX, "local-host"), (FS_RX, "fs-path"),
                         (BARE_URL_RX, "bare-host")):
            for m in rx.finditer(text):
                self._hit(rule, entry, field, text, m.start(), m.end())
        for rx in self.names:
            for m in rx.finditer(text):
                self._hit("local-name", entry, field, text, m.start(), m.end())
        if field != "content":
            return
        if "wg" in text or "ModuleStore" in text or "prefix" in text:
            checks = [(DBNAME_RX, 2), (COOKIE_RX, 2), (STORE_RX, 1)]
            if "cookie" in entry.lower():
                checks.append((COOKIEJS_RX, 1))
            for rx, g in checks:
                for m in rx.finditer(text):
                    if self._wrong_db_name(m.group(g)):
                        self._hit("db-name", entry, field, text, m.start(), m.end())
        if self.live:
            for cm in CANON_RX.finditer(text):
                h = HREF_RX.search(cm.group(0))
                host = re.match(r"https?://([^/:?#]+)", h.group(1) or "") if h else None
                if not host or host.group(1).lower() not in self.live:
                    self._hit("canonical-host", entry, field, text, cm.start(), cm.end())

    def _wrong_db_name(self, value: str) -> bool:
        if self.db_name is not None:
            return value != self.db_name
        return value.lower() in INSTALLER_DB_NAMES

    def scan_entry(self, path, title, mimetype, redirect_to, content: bytes | None) -> None:
        self.scanned["entries"] += 1
        self.scan_text(path, "path", path)
        self.scan_text(path, "title", title)
        if redirect_to is not None:
            self.scanned["redirects"] += 1
            self.scan_text(path, "redirect-target", redirect_to)
            return
        if content is not None and (mimetype or "").lower().startswith(TEXT_MIMES):
            self.scanned["text-content"] += 1
            text = content.decode("utf-8", "replace")
            if (mimetype or "").lower().startswith("image/svg"):
                text = SVG_EDITOR_ATTR.sub(lambda m: " " * len(m.group(0)), text)
            self.scan_text(path, "content", text)
        else:
            self.scanned["binary-skipped"] += 1

    def scan_metadata(self, key: str, value: str) -> None:
        self.scanned["metadata"] += 1
        self.scan_text("M/" + key, "metadata:" + key, value)
        if key == "Scraper" and not SCRAPER_RX.match((value or "").strip()):
            self._hit("scraper-nonneutral", "M/" + key, "metadata:" + key, value or "", 0,
                      len(value or ""))

    def result(self) -> dict:
        rules = sorted({r for r, _ in self.counts})
        return {"scanned": dict(self.scanned),
                "hits_by_rule": {r: sum(n for (rr, _), n in self.counts.items() if rr == r)
                                 for r in rules},
                "hits_by_rule_field": {f"{r}|{f}": n for (r, f), n in sorted(self.counts.items())},
                "entries_with_hits": {r: len(s) for r, s in self.entries_with_hits.items()},
                "examples": dict(self.examples),
                "clean": not self.counts}


def scan_zim(path, scanner: Scanner) -> dict:
    a = open_archive(path)
    for k in a.metadata_keys:
        if k.startswith("Illustration_"):
            continue
        scanner.scan_metadata(k, bytes(a.get_metadata(k)).decode("utf-8", "replace"))
    for e in iter_entries(a):
        if e.is_redirect:
            scanner.scan_entry(e.path, e.title, None, e.get_redirect_entry().path, None)
        else:
            it = e.get_item()
            text = it.mimetype.lower().startswith(TEXT_MIMES)
            scanner.scan_entry(e.path, e.title, it.mimetype, None,
                               bytes(it.content) if text else None)
    return scanner.result()


def load_ignore(path: str | Path | None) -> list[tuple[str, str]]:
    """Read ``rule<TAB>exact match`` lines; any line that is not one stops with its number."""
    if not path:
        return []
    path = Path(path)
    try:
        text = path.read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        raise ZimRoseError(f"--ignore file not found: {path}") from None
    except (OSError, UnicodeDecodeError) as e:
        raise ZimRoseError(f"cannot read --ignore file {path}: {e}") from None
    out, bad = [], []
    for n, line in enumerate(text.splitlines(), 1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if "\t" not in line:
            why = ("no TAB between the rule and the match (spaces do not count)"
                   if " " in line.strip() else "no TAB and no matched text")
        else:
            rule, match = line.split("\t", 1)
            if rule.strip() not in RULES:
                why = (f"{rule!r} is not a rule name; the first field is the rule shown in "
                       f"brackets in the report ({', '.join(RULES)}), not the entry path")
            elif not match:
                why = "nothing after the TAB: give the exact matched text"
            else:
                out.append((rule.strip(), match))
                continue
        bad.append(f"  line {n}: {why}: {line!r}")
    if bad:
        raise ZimRoseError(f"--ignore file {path} has lines that are not "
                           "'rule<TAB>exact match':\n" + "\n".join(bad[:10])
                           + (f"\n  ... and {len(bad) - 10} more" if len(bad) > 10 else ""))
    return out


def add_arguments(sp: argparse.ArgumentParser) -> None:
    sp.add_argument("zim")
    sp.add_argument("--name", action="append", default=[],
                    help="a local name that must not appear (repeatable)")
    sp.add_argument("--names-file", type=Path,
                    help="file of local names, one per line")
    sp.add_argument("--live-host", action="append", default=[],
                    help="the live site's host; canonical links must point to it (repeatable)")
    sp.add_argument("--db-name", help="MediaWiki database name the configuration must show "
                    "(for builds from a local copy of a wiki); without it, only the installer "
                    "default my_wiki is reported")
    sp.add_argument("--ignore", type=Path,
                    help="reviewed false positives: 'rule<TAB>exact match' per line")
    sp.add_argument("--report", type=Path, help="write the full result as JSON here")
    sp.add_argument("--examples", type=int, default=5, help="examples to keep per rule")


def run(args: argparse.Namespace) -> int:
    names = list(args.name)
    if args.names_file:
        try:
            lines = args.names_file.read_text(encoding="utf-8-sig").splitlines()
        except FileNotFoundError:
            raise ZimRoseError(f"--names-file not found: {args.names_file}") from None
        names += [n.strip() for n in lines if n.strip() and not n.startswith("#")]
    s = Scanner(names, args.live_host, load_ignore(args.ignore), args.examples, args.db_name)
    res = scan_zim(args.zim, s)
    res["zim"] = str(args.zim)
    if args.report:
        args.report.write_text(json.dumps(res, indent=1, ensure_ascii=False), encoding="utf-8")
    print(json.dumps({k: res[k] for k in ("scanned", "hits_by_rule", "entries_with_hits")},
                     indent=1))
    for rule, exs in res["examples"].items():
        for e in exs:
            print(f"  [{rule}] {e['entry']} ({e['field']}): {e['match']!r}  ...{e['context']}...")
    print("CLEAN" if res["clean"] else "FAIL: local traces found")
    return 0 if res["clean"] else 1

"""``zimrose brace local-names``: replace a local wiki copy's names with the live wiki's.

A ZIM that mwoffliner builds from a local copy of a wiki carries that copy's
host, site name and database name: in every page's canonical link, in the
footer's source link, in MediaWiki's configuration scripts, in Project-namespace
page names and in the metadata. ``zimrose inspect leaks`` finds them; this
command rewrites them to what the live wiki uses.

``--live-url`` is the live wiki's article URL: the address of a page without
its title (``https://wiki.example.org/`` or ``https://example.org/wiki/``; a
``$1`` marks where the title goes, if it is not at the end).
``--local-host`` names the copy's host (repeatable, a port is allowed).

What changes, in every text entry (HTML, CSS, JavaScript, JSON, SVG...):

canonical and other links to the local host
    a page URL (``http://local/index.php/Title``) becomes the live page by
    title; any other URL keeps its path on the live host
    (``http://local/load.php?...`` becomes ``https://live/load.php?...``).
    Protocol-relative and JSON-escaped (``http:\\/\\/local``) URLs are included.
footer source link
    mwoffliner's "This page is issued from" link to the local host plus
    ``oldid`` becomes the live page by title, without ``oldid``.
    ``--site-name`` also sets the link's text; the rest of the footer is left.
``wgServerName``
    the local host becomes the live one.
``--site-name``
    ``wgSiteName`` in MediaWiki's configuration scripts
    (``_mw_/mediawiki.base.js``) becomes the given name too. The manifest
    lists the names it replaced.
``--db-name``
    ``wgDBname``, ``wgWikiID``, the cookie prefix (``wgCookiePrefix``, and
    ``prefix`` in cookie scripts) and the module-store key
    (``MediaWikiModuleStore:<name>``) become the given name.
``--rename OLD=NEW``
    every whole-word, case-sensitive OLD becomes NEW (and OLD in lower case
    becomes NEW in lower case, as MediaWiki writes namespace keys): in
    content, entry paths, titles, redirect targets and metadata. Use it for the local site
    name (``--rename CopySite=SpiralKnights``), which names the Project
    namespace: ``CopySite:About`` moves to ``SpiralKnights:About`` and links
    and redirects follow it.

Metadata: ``Source`` that names a local host or name becomes the live wiki's
address; ``Tags`` loses any tag that names one; other values get the same
rewrites as content. ``--set KEY=VALUE`` gives a value outright. A value that
would still carry a local host or name (mwoffliner's ``Name`` and
``Creator`` come from the local host) stops the command before it writes
anything, and asks for ``--set``.

After writing, the output is scanned as ``zimrose inspect leaks`` would with
the local hosts, the OLD names, ``--name`` values and the replaced database
names as local names, the live host as the only canonical host and
``--db-name`` (without it, MediaWiki's installer default ``my_wiki`` is
reported). Exit status 1 when anything is left; ``--ignore`` takes the
same reviewed false positives as ``inspect leaks``. Content of the wiki
itself (a router address on a help page, a path in a FAQ) is not touched.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

from zimrose.inspect.leaks import (
    CANON_RX,
    COOKIE_RX,
    COOKIEJS_RX,
    DBNAME_RX,
    STORE_RX,
    TEXT_MIMES,
    Scanner,
    load_ignore,
    scan_zim,
)
from zimrose.zimio import (
    CopyPass,
    Manifest,
    ZimRoseError,
    iter_entries,
    main_path,
    open_archive,
)

_WFURL_SAFE = "-_.~;@$!*(),/:"


def wf_urlencode(title: str) -> str:
    """A page title as MediaWiki writes it in a URL (``wfUrlencode``), spaces as underscores."""
    return quote(title.replace(" ", "_"), safe=_WFURL_SAFE)


def live_title_url(article_base: str, title: str) -> str:
    """The live wiki's URL for ``title``; ``article_base`` ends where the title goes or holds ``$1``."""
    t = wf_urlencode(title)
    return article_base.replace("$1", t) if "$1" in article_base else article_base + t


def _word(name: str, flags: int = 0) -> re.Pattern:
    return re.compile(rf"(?<![A-Za-z0-9]){re.escape(name)}(?![A-Za-z0-9])", flags)


class LocalNames:
    """The rewrites for one local copy; :meth:`text` applies them to one entry's text."""

    def __init__(self, live_url: str, local_hosts, *, local_article_path: str = "/index.php/",
                 local_script: str = "/index.php", renames: dict[str, str] | None = None,
                 site_name: str | None = None, db_name: str | None = None) -> None:
        if not local_hosts:
            raise ZimRoseError("give at least one --local-host")
        u = urlsplit(live_url if "$1" in live_url or live_url.endswith("/") else live_url + "/")
        if u.scheme not in ("http", "https") or not u.netloc:
            raise ZimRoseError(f"--live-url must be an http(s) URL, got {live_url!r}")
        self.article_base = u.geturl()
        self.origin = f"{u.scheme}://{u.netloc}"
        self.live_host = u.hostname or u.netloc
        self.local_hosts = [h.strip().lower() for h in local_hosts if h.strip()]
        self.local_article_path = local_article_path
        self.local_script = local_script
        self.renames = {k: v for k, v in (renames or {}).items() if k}
        # MediaWiki keys namespaces in lower case too (wgNamespaceIds: "copysite": 4)
        for k, v in list(self.renames.items()):
            if k.lower() != k and k.lower() not in self.renames:
                self.renames[k.lower()] = v.lower()
        self.site_name = site_name
        self.db_name = db_name
        self.counts: Counter = Counter()
        self.old_db_names: set[str] = set()
        self.old_site_names: set[str] = set()

        hosts = "|".join(re.escape(h) for h in sorted(self.local_hosts, key=len, reverse=True))
        head = rf"(?:(?P<scheme>https?:)|(?<![\w/\\:.-]))//(?P<host>{hosts})(?::\d+)?(?![\w.-])"
        self.url_rx = re.compile(head + r"(?P<rest>[/?#][^\s\"'<>\\]*)?", re.I)
        self.esc_url_rx = re.compile(
            rf"(?P<scheme>https?:)\\/\\/(?P<host>{hosts})(?::\d+)?(?![\w.-])"
            r"(?P<rest>\\/[^\s\"'<>]*?)?(?=[\"'\s<>]|$)", re.I)
        self.footer_rx = re.compile(
            r"(<a\b[^>]*?\bhref=\")((?:https?:)?//(?:" + hosts + r")(?::\d+)?/[^\"]*?[?&](?:amp;)?"
            r"oldid=\d+[^\"]*)(\"[^>]*>)([^<]*)(</a>)", re.I)
        # "wgSiteName":"Local", \"wgSiteName\":\"Local\" or wgSiteName = 'Local'
        self.sitename_rx = re.compile(
            r"(\bwgSiteName(?P<e>\\?)[\"']?\s*[:=,]\s*(?P=e)(?P<q>[\"']))"
            r"(?P<v>(?:(?!(?P=e)(?P=q))[^\\\n]|\\.)*?)(?=(?P=e)(?P=q))")
        self.servername_rx = re.compile(
            r"(\bwgServerName\\?[\"']?\s*[:=,]\s*\\?[\"'])(?:" + hosts + r")(?=\\?[\"'])", re.I)
        self.rename_rx = ({old: _word(old) for old in self.renames})
        self.host_word_rx = [_word(h, re.I) for h in self.local_hosts]
        self.title_rx = re.compile(r"(?:^|&(?:amp;)?|\?)title=([^&#]*)")

    # -- URLs
    def _article(self, title_enc: str) -> str:
        return live_title_url(self.article_base, unquote(title_enc))

    def live_url(self, rest: str, protocol_relative: bool = False) -> str:
        """The live URL for path-and-query ``rest`` of a local URL."""
        url = self._live_url(rest)
        return "//" + url.split("//", 1)[1] if protocol_relative else url

    def _live_url(self, rest: str) -> str:
        if not rest:
            return self.origin
        path, hash_, frag = rest.partition("#")
        frag = hash_ + frag
        p, _, query = path.partition("?")
        ap = self.local_article_path
        if ap and p.startswith(ap) and len(p) > len(ap):
            return self._article(p[len(ap):]) + ("?" + query if query else "") + frag
        if p == self.local_script and query:
            names = {x.split("=", 1)[0] for x in re.split(r"&(?:amp;)?", query) if x}
            m = self.title_rx.search("?" + query)
            if m and "title" in names and names <= {"title", "oldid", "curid"}:
                return self._article(m.group(1)) + frag
        return self.origin + rest

    def _sub_urls(self, text: str) -> str:
        def plain(m):
            self.counts["host-url"] += 1
            return self.live_url(m.group("rest") or "", protocol_relative=not m.group("scheme"))

        text = self.url_rx.sub(plain, text)
        if "\\/" in text:
            def escaped(m):
                self.counts["host-url"] += 1
                rest = (m.group("rest") or "").replace("\\/", "/")
                return self.live_url(rest).replace("/", "\\/")
            text = self.esc_url_rx.sub(escaped, text)
        return text

    # -- one entry
    def text(self, path: str, text: str) -> str:
        if self.footer_rx.search(text):
            def footer(m):
                self.counts["footer-link"] += 1
                href = self.url_rx.sub(
                    lambda u: self.live_url(u.group("rest") or "", not u.group("scheme")), m.group(2))
                label = m.group(4) if self.site_name is None else _html_text(self.site_name)
                return m.group(1) + href + m.group(3) + label + m.group(5)
            text = self.footer_rx.sub(footer, text)
        if any(self.url_rx.search(c.group(0)) for c in CANON_RX.finditer(text)):
            self.counts["canonical-pages"] += 1
        text = self._sub_urls(text)
        text, n = self.servername_rx.subn(lambda m: m.group(1) + self.live_host, text)
        self.counts["server-name"] += n
        if self.db_name is not None:
            text = self._db(path, text)
        # before the renames, so the name replaced is the local one
        if self.site_name is not None and "wgSiteName" in text:
            text = self.sitename_rx.sub(self._site_name, text)
        for old, rx in self.rename_rx.items():
            new = self.renames[old]
            text, n = rx.subn(lambda _m, new=new: new, text)
            self.counts[f"rename:{old}"] += n
        return text

    def _site_name(self, m: re.Match) -> str:
        """Set one wgSiteName value, escaped for the quotes it sits in."""
        q, escaped = m.group("q"), bool(m.group("e"))
        old = _js_unescape(m.group("v"), q, escaped)
        if old == self.site_name:
            return m.group(0)
        if old:
            self.old_site_names.add(old)
        self.counts["site-name"] += 1
        return m.group(1) + _js_escape(self.site_name, q, escaped)

    def _db(self, path: str, text: str) -> str:
        if "wg" not in text and "ModuleStore" not in text and "prefix" not in text:
            return text

        def keep_or_set(m, g):
            if m.group(g) == self.db_name:
                return m.group(0)
            self.old_db_names.add(m.group(g))
            self.counts["db-config"] += 1
            s, e = m.span(g)
            return m.group(0)[:s - m.start()] + self.db_name + m.group(0)[e - m.start():]

        text = DBNAME_RX.sub(lambda m: keep_or_set(m, 2), text)
        text = COOKIE_RX.sub(lambda m: keep_or_set(m, 2), text)
        text = STORE_RX.sub(lambda m: keep_or_set(m, 1), text)
        if "cookie" in path.lower():
            text = COOKIEJS_RX.sub(lambda m: keep_or_set(m, 1), text)
        return text

    def name(self, s: str) -> str:
        """Renames only: for paths, titles and redirect targets."""
        for old, rx in self.rename_rx.items():
            new = self.renames[old]
            s = rx.sub(lambda _m, new=new: new, s)
        return s

    # -- metadata
    def local_words(self, extra=()) -> list[re.Pattern]:
        return self.host_word_rx + [_word(n, re.I) for n in list(self.renames) + list(extra) if n]

    def metadata(self, key: str, value: str, extra_names=()) -> str:
        words = self.local_words(extra_names)
        if key == "Source" and any(rx.search(value) for rx in words):
            return self.origin + "/"
        if key == "Tags":
            tags = [t for t in value.split(";") if not any(rx.search(t) for rx in words)]
            return ";".join(tags)
        v = self._sub_urls(value)
        return self.name(v)


def _js_escape(s: str, quote: str, escaped: bool) -> str:
    """``s`` as the inside of a ``quote``-quoted JS string; ``escaped`` when that
    string itself sits inside another string (``\\"wgSiteName\\":\\"...\\"``)."""
    v = json.dumps(s, ensure_ascii=False)[1:-1]
    if quote == "'":
        v = v.replace('\\"', '"').replace("'", "\\'")
    if escaped:
        v = v.replace("\\", "\\\\").replace(quote, "\\" + quote)
    return v


def _js_unescape(v: str, quote: str, escaped: bool) -> str:
    """Best effort, for the manifest: the value as written, if it does not decode."""
    if escaped:
        v = re.sub(r"\\(.)", r"\1", v)
    if quote == "'":
        v = re.sub(r"\\'", "'", v).replace('"', '\\"')
    try:
        return json.loads('"' + v + '"')
    except ValueError:
        return v


def _html_text(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _is_text(mime: str) -> bool:
    return (mime or "").lower().startswith(TEXT_MIMES)


def brace_local_names(base, out, ln: LocalNames, *, set_values: dict[str, str] | None = None,
                      extra_names=(), manifest=None, log=print) -> Manifest:
    set_values = set_values or {}
    a = open_archive(base)

    # metadata first: refuse before writing anything
    new_meta, left = {}, []
    words = ln.local_words(extra_names)
    for k in a.metadata_keys:
        if k == "Counter" or k.startswith("Illustration_"):
            continue
        old = bytes(a.get_metadata(k)).decode("utf-8", "replace")
        new = set_values[k] if k in set_values else ln.metadata(k, old, extra_names)
        if any(rx.search(new) for rx in words):
            left.append(f"{k}={new!r}")
        if new != old:
            new_meta[k] = new
    for k, v in set_values.items():
        new_meta.setdefault(k, v)
    if left:
        raise ZimRoseError("metadata would still name the local copy: " + ", ".join(left)
                           + "; give the live value with --set KEY=VALUE")

    # entries whose path, title or redirect target changes
    moved, retitled, retargeted = {}, [], []
    renames_of: dict[str, str] = {}
    entries = []
    for e in iter_entries(a):
        np = ln.name(e.path)
        if np != e.path:
            renames_of[e.path] = np
        entries.append(e)
    for old, new in renames_of.items():
        if a.has_entry_by_path(new) and new not in renames_of:
            raise ZimRoseError(f"cannot move {old} to {new}: {new} is already in the ZIM")

    with CopyPass(base, out, manifest=manifest) as p:
        for e in entries:
            path, title = e.path, e.title
            np, nt = renames_of.get(path, path), ln.name(title)
            front = p.is_front(path)
            if e.is_redirect:
                tgt = e.get_redirect_entry().path
                nTgt = renames_of.get(tgt, tgt)
                if np != path:
                    p.remove(path)
                    p.add_redirect(np, nTgt, nt, front)
                    moved[path] = np
                elif nt != title or nTgt != tgt:
                    p.add_redirect(path, nTgt, nt, front)
                    (retargeted if nTgt != tgt else retitled).append(path)
                continue
            if np == path and nt == title:
                continue
            it = e.get_item()
            data = bytes(it.content)
            if _is_text(it.mimetype):
                data = ln.text(np, data.decode("utf-8", "surrogateescape")).encode(
                    "utf-8", "surrogateescape")
            if np != path:
                p.remove(path)
                p.add(np, data, it.mimetype, nt, front)
                moved[path] = np
            else:
                p.replace(path, data, title=nt)
                retitled.append(path)

        @p.transform
        def rewrite(view):
            if not _is_text(view.mimetype):
                return None
            t = view.content.decode("utf-8", "surrogateescape")
            n = ln.text(view.path, t)
            return None if n == t else n.encode("utf-8", "surrogateescape")

        mp = main_path(a)
        if mp in renames_of:
            p.set_main_path(renames_of[mp])
        for k, v in new_meta.items():
            p.set_metadata(k, v)
        p.notes["brace_local_names"] = {
            "live_url": ln.article_base, "local_hosts": ln.local_hosts,
            "renames": ln.renames, "site_name": ln.site_name, "db_name": ln.db_name,
            "moved": moved, "retitled": retitled, "redirects_retargeted": retargeted,
        }
    m = p.manifest
    note = m.notes["brace_local_names"]
    note["counts"] = dict(sorted(ln.counts.items()))
    note["replaced_db_names"] = sorted(ln.old_db_names)
    note["replaced_site_names"] = sorted(ln.old_site_names)
    m.save(p.manifest_path)
    c = ln.counts
    log(f"rewrote {c['host-url']} local URLs ({c['canonical-pages']} pages with a canonical link, "
        f"{c['footer-link']} footer links), {c['server-name']} wgServerName, "
        f"{c['site-name']} wgSiteName, "
        f"{c['db-config']} database-name values; moved {len(moved)} entries; "
        f"metadata edited: {', '.join(sorted(new_meta)) or 'none'}")
    return m


def check_output(out, ln: LocalNames, extra_names=(), ignore=(), examples=5) -> dict:
    names = list(ln.local_hosts) + list(ln.renames) + list(extra_names) + sorted(
        n for n in ln.old_db_names if n and n != ln.db_name)
    s = Scanner(names, [ln.live_host], ignore, examples, ln.db_name)
    return scan_zim(out, s)


def _pairs(items: list[str], flag: str) -> dict[str, str]:
    out = {}
    for item in items:
        if "=" not in item:
            raise ZimRoseError(f"{flag} expects OLD=NEW or KEY=VALUE, got {item!r}")
        k, v = item.split("=", 1)
        if not k:
            raise ZimRoseError(f"{flag} needs something before '=' in {item!r}")
        out[k] = v
    return out


def add_arguments(sp: argparse.ArgumentParser) -> None:
    sp.add_argument("base", help="the ZIM to read")
    sp.add_argument("out", help="the ZIM to write")
    sp.add_argument("--live-url", required=True,
                    help="the live wiki's page URL without the title, e.g. https://wiki.example.org/")
    sp.add_argument("--local-host", action="append", default=[], required=True,
                    help="the local copy's host name, as mwoffliner saw it (repeatable)")
    sp.add_argument("--local-article-path", default="/index.php/",
                    help="the local copy's page path before the title (default /index.php/)")
    sp.add_argument("--local-script", default="/index.php",
                    help="the local copy's index.php path (default /index.php)")
    sp.add_argument("--rename", action="append", default=[], metavar="OLD=NEW",
                    help="replace a local name with the live one, e.g. the site name (repeatable)")
    sp.add_argument("--site-name", help="the live wiki's name: the footer source link's text "
                    "and wgSiteName in MediaWiki's configuration")
    sp.add_argument("--db-name", help="database name MediaWiki's configuration must show, "
                    "e.g. wikidb")
    sp.add_argument("--set", action="append", default=[], metavar="KEY=VALUE",
                    help="set a metadata value outright (repeatable)")
    sp.add_argument("--name", action="append", default=[],
                    help="another local name the output must not carry (checked, not rewritten)")
    sp.add_argument("--ignore", type=Path, help="reviewed false positives for the check, "
                    "as for inspect leaks")
    sp.add_argument("--report", type=Path, help="write the check's full result as JSON here")
    sp.add_argument("--no-check", action="store_true", help="skip the leak scan of the output")
    sp.add_argument("--manifest", help="where to write the manifest (default: OUT.manifest.json)")


def run(args: argparse.Namespace) -> int:
    ln = LocalNames(args.live_url, args.local_host, local_article_path=args.local_article_path,
                    local_script=args.local_script, renames=_pairs(args.rename, "--rename"),
                    site_name=args.site_name, db_name=args.db_name)
    say = lambda s: print(s, file=sys.stderr)
    ignore = load_ignore(args.ignore)  # a bad file stops the command before it writes
    brace_local_names(args.base, args.out, ln, set_values=_pairs(args.set, "--set"),
                      extra_names=args.name, manifest=args.manifest, log=say)
    say(f"wrote {args.out}")
    if args.no_check:
        return 0
    res = check_output(args.out, ln, args.name, ignore)
    res["zim"] = str(args.out)
    if args.report:
        args.report.write_text(json.dumps(res, indent=1, ensure_ascii=False), encoding="utf-8")
    for rule, exs in res["examples"].items():
        for e in exs:
            print(f"  [{rule}] {e['entry']} ({e['field']}): {e['match']!r}  ...{e['context']}...")
    if res["clean"]:
        print("CLEAN: no local names, hosts or paths left")
        return 0
    print("LEFT: " + json.dumps(res["hits_by_rule"]) + " (review; list wiki content that is "
          "really there on the live site with --ignore)")
    if "db-name" in res["hits_by_rule"] and args.db_name is None:
        print("  MediaWiki's installer default database name my_wiki is left: give the live "
              "wiki's with --db-name (wikidb, or what its pages' wgDBname shows)")
    return 1

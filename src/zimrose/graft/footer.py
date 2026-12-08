"""``zimrose graft footer``: mwoffliner's per-article footer on every article.

A ZIM that mwoffliner did not write (a zimit capture, a local copy, a custom
build) lacks the line mwoffliner ends every article with::

    This article is issued from <Wiki name>. The text is licensed by <licence>.
    Additional terms may apply for the media files.

This graft adds it, linking each article's own page on the live wiki and
stating the licence the live wiki declares. The footer is styled inline, so
no file is added.

Where the live page is:

* in a zimit ZIM, by default the captured URL itself: the entry path without
  the replay marker, after ``https://`` (``--scheme http`` for an http site);
* otherwise give ``--live-url``: a template with ``{path}`` (the entry path)
  or ``{title}`` (the entry title, MediaWiki style: spaces as underscores),
  or a plain prefix the entry path is appended to
  (``--live-url https://wiki.example.org/wiki/``).

The licence is required, because a footer must state what the live wiki
declares and nothing else: ``--licence "CC BY-SA 4.0"`` with
``--licence-url``, or ``--unknown-licence`` for a wiki that declares none
(mwoffliner then writes "an unknown license").

Articles are the front articles (the title index) that are HTML. In a
zimit capture only those on the main page's host count: the documents a
page framed or embedded from other hosts (iframes, sign-in relays, video
players) are in the title index too, but they are not the wiki's articles
(``--all-hosts`` takes them as well). ``--pages`` narrows the front
articles to the paths a regular expression matches, in place of the host
test; with ``--non-front`` it may also match HTML entries outside the title
index. ``--exclude`` drops paths from any of these. A page that already has a footer
is left alone, unless ``--refresh`` replaces it. The footer goes before
``</body>``, or at the end of the first element ``--into`` matches
(``--into "#mw-content-text"``, where mwoffliner puts it).
"""

from __future__ import annotations

import argparse
import re
import sys
from urllib.parse import quote

from zimrose import footer, htmlcut
from zimrose.zimio import (
    CopyPass,
    EntryView,
    Manifest,
    ZimRoseError,
    main_path,
    metadata_text,
    strip_marker,
    zimit_marker,
)

_BODY_END = re.compile(r"</body\s*>", re.IGNORECASE)


# --------------------------------------------------------------------------- shared


def decode(content: bytes) -> str:
    """Page text that encodes back to the very same bytes."""
    return content.decode("utf-8", "surrogateescape")


def encode(text: str) -> bytes:
    return text.encode("utf-8", "surrogateescape")


class ArticleFilter:
    """Which HTML entries count as articles.

    By default the front articles (the title index) that are HTML, and in a
    zimit capture only those on ``host``, the capture's main host: a zimit
    capture also lists the off-host documents a page framed or embedded
    (html-box iframes, sign-in relays, video players), and those are not
    the wiki's articles. ``pages`` narrows the front articles to the paths
    it matches instead of the host; ``non_front`` lets it match HTML entries
    outside the title index too. ``exclude`` drops paths from any of them.
    """

    def __init__(self, pages: str | None = None, exclude=(), *, host: str | None = None,
                 non_front: bool = False) -> None:
        self.pages = _rx(pages, "--pages") if pages else None
        self.exclude = [_rx(x, "--exclude") for x in exclude]
        self.host = host.lower() if host else None
        self.non_front = non_front
        if non_front and self.pages is None:
            raise ZimRoseError("--non-front needs --pages: say which other HTML entries "
                               "are articles")
        self.off_host = 0  # front HTML entries left out for being on another host

    def __call__(self, path: str, mimetype: str, front: bool) -> bool:
        if not mimetype.startswith("text/html"):
            return False
        if not front and not self.non_front:
            return False
        if self.pages is not None:
            if not self.pages.search(path):
                return False
        elif self.host is not None and entry_host(path) != self.host:
            self.off_host += 1
            return False
        return not any(x.search(path) for x in self.exclude)


def entry_host(path: str) -> str:
    """The host a zimit entry path starts with, lower case."""
    return strip_marker(path).split("/", 1)[0].lower()


def capture_host(archive) -> str | None:
    """A zimit capture's main host: the host of its main page; None for other ZIMs."""
    if not is_zimit(archive):
        return None
    mp = main_path(archive)
    return entry_host(mp) if mp else None


def article_filter(archive, pages: str | None = None, exclude=(), *, all_hosts: bool = False,
                   non_front: bool = False) -> ArticleFilter:
    """The article set ``graft footer`` and ``inspect facsimile`` use for ``archive``."""
    host = None if all_hosts else capture_host(archive)
    return ArticleFilter(pages, exclude, host=host, non_front=non_front)


def add_article_arguments(sp: argparse.ArgumentParser, verb: str) -> None:
    sp.add_argument("--pages", help=f"regular expression of front-article paths to {verb} "
                    "(default: the front articles that are HTML, in a zimit capture only "
                    "those on the main page's host)")
    sp.add_argument("--non-front", action="store_true",
                    help="let --pages match HTML entries outside the title index too")
    sp.add_argument("--all-hosts", action="store_true",
                    help="in a zimit capture, also take front articles on other hosts "
                    "(framed or embedded documents)")
    sp.add_argument("--exclude", action="append", default=[],
                    help=f"regular expression of entry paths not to {verb} (repeatable)")


def _rx(rx: str, what: str) -> re.Pattern:
    try:
        return re.compile(rx)
    except re.error as e:
        raise ZimRoseError(f"bad regular expression for {what} {rx!r}: {e}") from None


def is_zimit(archive) -> bool:
    """True when entry paths start with a host, as in a zimit (warc2zim) ZIM."""
    if zimit_marker(archive):
        return True
    mp = main_path(archive) or ""
    first = strip_marker(mp).split("/", 1)[0]
    return "." in first and "/" in mp


def title_url_part(title: str) -> str:
    """A page title as MediaWiki puts it in a URL (``wfUrlencode``)."""
    return quote(title.replace(" ", "_"), safe=";@$!*(),/~:")


def path_url_part(path: str) -> str:
    return quote(path, safe="/:;@$!*(),~?&=+%'")


class LiveUrl:
    """Turns an entry (path, title) into the URL of its page on the live site."""

    def __init__(self, template: str | None, *, zimit: bool, scheme: str = "https") -> None:
        if template is None:
            if not zimit:
                raise ZimRoseError("this ZIM's paths do not start with a host, so the live "
                                   "page cannot be derived; give --live-url")
            template = f"{scheme}://{{path}}"
        else:
            if "{path}" not in template and "{title}" not in template:
                template = template + "{path}"
            if not re.match(r"https?://[^/{]+", template):
                raise ZimRoseError(f"--live-url must start with http(s)://<host>: {template!r}")
        self.template = template

    def __call__(self, path: str, title: str) -> str:
        return (self.template
                .replace("{path}", path_url_part(strip_marker(path)))
                .replace("{title}", title_url_part(title or strip_marker(path))))


def insert_footer(text: str, block: str, into: list[htmlcut.Selector] | None) -> str | None:
    """``text`` with ``block`` at the end of the ``into`` element or before ``</body>``."""
    if into:
        found = htmlcut.find(text, into)
        if found:
            e = found[0]
            return text[:e.inner_end] + block + text[e.inner_end:]
        return None
    ends = list(_BODY_END.finditer(text))
    if not ends:
        return None
    m = ends[-1]
    return text[:m.start()] + block + text[m.start():]


# --------------------------------------------------------------------------- command


def graft_footer(base, out, *, licence: footer.Licence, wiki_name: str | None = None,
                 live_url: str | None = None, scheme: str = "https", wording: str = "article",
                 pages: str | None = None, exclude=(), all_hosts: bool = False,
                 non_front: bool = False, into: str | None = None,
                 refresh: bool = False, manifest=None, log=print) -> Manifest:
    p = CopyPass(base, out, manifest=manifest)
    a = p.archive
    name = wiki_name or metadata_text(a, "Title").strip()
    if not name:
        raise ZimRoseError("the ZIM has no Title metadata; give --wiki-name")
    url_for = LiveUrl(live_url, zimit=is_zimit(a), scheme=scheme)
    articles = article_filter(a, pages, exclude, all_hosts=all_hosts, non_front=non_front)
    into_sel = htmlcut.parse(into) if into else None
    if wording not in footer.WORDINGS:
        raise ZimRoseError(f"--wording must be one of {', '.join(footer.WORDINGS)}")

    stats = {"articles": 0, "footers_added": 0, "footers_refreshed": 0,
             "already_had_footer": 0, "no_place_count": 0, "no_place_for_footer": [],
             "examples": []}

    @p.transform
    def add(e: EntryView):
        if not articles(e.path, e.mimetype, e.front):
            return None
        stats["articles"] += 1
        text = decode(e.content)
        url = url_for(e.path, e.title)
        block = footer.footer_html(name, url, licence, wording=wording)
        if footer.has_footer(text):
            if not refresh:
                stats["already_had_footer"] += 1
                return None
            new = footer.replace_footer(text, block)
            if new == text:
                stats["already_had_footer"] += 1
                return None
            stats["footers_refreshed"] += 1
            return encode(new)
        new = insert_footer(text, block, into_sel)
        if new is None:
            if len(stats["no_place_for_footer"]) < 20:
                stats["no_place_for_footer"].append(e.path)
            stats["no_place_count"] += 1
            return None
        stats["footers_added"] += 1
        if len(stats["examples"]) < 5:
            stats["examples"].append({"page": e.path, "live": url})
        return encode(new)

    p.notes["graft_footer"] = notes = {
        "wiki_name": name, "live_url": url_for.template, "wording": wording,
        "host": articles.host,
        "licence": {"name": licence.name, "url": licence.url}}
    m = p.run()
    notes.update(stats)
    notes["off_host_left_alone"] = articles.off_host
    m.notes["graft_footer"] = notes
    m.save(p.manifest_path)
    if not stats["articles"]:
        log("footer: no article matched; check --pages")
    if articles.off_host:
        log(f"footer: {articles.off_host} front HTML entries on hosts other than "
            f"{articles.host} left alone (--all-hosts to include them)")
    log(f"footer: {stats['footers_added']} added, {stats['footers_refreshed']} refreshed, "
        f"{stats['already_had_footer']} already had one, "
        f"{stats['no_place_count']} with no place for it")
    return m


def add_arguments(sp: argparse.ArgumentParser) -> None:
    sp.add_argument("base", help="the ZIM to read")
    sp.add_argument("out", help="the ZIM to write")
    sp.add_argument("--manifest", help="where to write the manifest (default: OUT.manifest.json)")
    sp.add_argument("--wiki-name", help="the live wiki's name for the link text "
                    "(default: the Title metadata)")
    sp.add_argument("--live-url", help="template for the live page: {path} or {title}, or a "
                    "prefix for the entry path (default for zimit ZIMs: SCHEME://{path})")
    sp.add_argument("--scheme", default="https", choices=("https", "http"),
                    help="scheme of the live site for the zimit default (default: https)")
    lic = sp.add_argument_group("licence (one is required)")
    lic.add_argument("--licence", "--license", dest="licence", default="",
                     help="the licence name the live wiki declares, e.g. 'CC BY-SA 4.0'")
    lic.add_argument("--licence-url", "--license-url", dest="licence_url", default="",
                     help="the licence's URL")
    lic.add_argument("--unknown-licence", "--unknown-license", dest="unknown_licence",
                     action="store_true", help="the wiki declares no licence")
    sp.add_argument("--wording", default="article", choices=sorted(footer.WORDINGS),
                    help="'article': mwoffliner 1.x's sentence (default); 'page': mwoffliner 2.x's")
    add_article_arguments(sp, "footer")
    sp.add_argument("--into", help="CSS selector of the element to end with the footer "
                    "(default: before </body>)")
    sp.add_argument("--refresh", action="store_true",
                    help="replace a footer a page already has with the new one")


def run(args: argparse.Namespace) -> int:
    if args.unknown_licence and (args.licence or args.licence_url):
        raise ZimRoseError("--unknown-licence goes alone, without --licence or --licence-url")
    if not (args.unknown_licence or args.licence or args.licence_url):
        raise ZimRoseError("state the licence the live wiki declares: --licence NAME "
                           "[--licence-url URL], or --unknown-licence if it declares none")
    graft_footer(args.base, args.out, licence=footer.Licence(args.licence, args.licence_url),
                 wiki_name=args.wiki_name, live_url=args.live_url, scheme=args.scheme,
                 wording=args.wording, pages=args.pages, exclude=args.exclude, all_hosts=args.all_hosts,
                 non_front=args.non_front, into=args.into,
                 refresh=args.refresh, manifest=args.manifest,
                 log=lambda s: print(s, file=sys.stderr))
    print(f"wrote {args.out}", file=sys.stderr)
    return 0

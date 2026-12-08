"""``zimrose inspect facsimile``: check a non-mwoffliner build looks like one.

A zimit capture, local copy or custom build should end up indistinguishable
from what mwoffliner would capture from the live wiki. This reads every page
and checks:

``footer``
    every article ends with mwoffliner's "This article is issued from" line
    (articles: the front articles that are HTML, in a zimit capture only those
    on the main page's host; or ``--pages``, as for ``graft footer``);
``footer-host``
    with ``--live-host``: the footer's source link points to that host;
``footer-name``
    with ``--wiki-name``: the footer's link text is that name;
``footer-licence``
    the footer states a licence (it names one, or says "unknown license"
    only where ``--unknown-licence`` says the wiki declares none);
``chrome``
    with ``--rules`` or ``--remove`` (the same rules ``prune chrome`` takes):
    no HTML page still has an element they match.

Exit status 0 when every check passes, 1 otherwise.
"""

from __future__ import annotations

import argparse
import json
import re
from collections import Counter, defaultdict
from pathlib import Path
from urllib.parse import urlsplit

from zimrose import footer, htmlcut
from zimrose.graft.footer import add_article_arguments, article_filter, decode
from zimrose.prune.chrome import load_rules
from zimrose.zimio import front_paths, iter_entries, open_archive

_LICENSED = re.compile(r"\b(?:licensed\s+by|available\s+under)\b", re.IGNORECASE)


def check(zim, *, pages: str | None = None, exclude=(), all_hosts: bool = False,
          non_front: bool = False, live_hosts=(), wiki_name=None,
          unknown_licence: bool = False, rules=None, examples: int = 10) -> dict:
    a = open_archive(zim)
    front = front_paths(a)
    articles = article_filter(a, pages, exclude, all_hosts=all_hosts, non_front=non_front)
    hosts = {h.lower() for h in live_hosts}
    selectors = rules.selectors if rules is not None else []
    problems: Counter = Counter()
    ex: dict[str, list] = defaultdict(list)
    n_pages = n_articles = 0

    def hit(rule, path, detail=""):
        problems[rule] += 1
        if len(ex[rule]) < examples:
            ex[rule].append({"page": path, **({"detail": detail} if detail else {})})

    for e in iter_entries(a):
        if e.is_redirect:
            continue
        it = e.get_item()
        if not it.mimetype.startswith("text/html"):
            continue
        n_pages += 1
        text = None
        if selectors:
            text = decode(bytes(it.content))
            left = htmlcut.outermost(htmlcut.find(text, selectors))
            if left:
                hit("chrome", e.path, ", ".join(sorted({x.selector for x in left})))
        if not articles(e.path, it.mimetype, e.path in front):
            continue
        n_articles += 1
        text = text if text is not None else decode(bytes(it.content))
        f = footer.find_footer(text)
        if f is None:
            hit("footer", e.path)
            continue
        link = footer.footer_link(text)
        if hosts:
            host = (urlsplit(link[0]).hostname or "").lower() if link else ""
            if host not in hosts:
                hit("footer-host", e.path, link[0] if link else "no link")
        if wiki_name is not None and (not link or link[1].strip() != wiki_name):
            hit("footer-name", e.path, link[1] if link else "no link")
        inner = text[f.inner_start:f.inner_end]
        unknown = footer.UNKNOWN_LICENCE in inner
        if not _LICENSED.search(inner) or (unknown and not unknown_licence):
            hit("footer-licence", e.path, "unknown license" if unknown else "no licence")

    return {"html_pages": n_pages, "articles": n_articles, "host": articles.host,
            "off_host_skipped": articles.off_host,
            "problems": dict(problems), "examples": dict(ex), "ok": not problems}


def add_arguments(sp: argparse.ArgumentParser) -> None:
    sp.add_argument("zim")
    add_article_arguments(sp, "check")
    sp.add_argument("--live-host", action="append", default=[],
                    help="the host footer links must point to (repeatable)")
    sp.add_argument("--wiki-name", help="the link text footers must carry")
    sp.add_argument("--unknown-licence", "--unknown-license", dest="unknown_licence",
                    action="store_true", help="the live wiki declares no licence")
    sp.add_argument("--rules", action="append", default=[], type=Path,
                    help="a chrome rules file, as for prune chrome (repeatable)")
    sp.add_argument("--remove", action="append", default=[],
                    help="a CSS selector of chrome that must be gone (repeatable)")
    sp.add_argument("--json", action="store_true", help="print the result as JSON")
    sp.add_argument("--examples", type=int, default=10, help="examples to keep per problem")


def run(args: argparse.Namespace) -> int:
    rules = load_rules(args.rules, args.remove) if (args.rules or args.remove) else None
    r = check(args.zim, pages=args.pages, exclude=args.exclude, all_hosts=args.all_hosts,
              non_front=args.non_front, live_hosts=args.live_host,
              wiki_name=args.wiki_name, unknown_licence=args.unknown_licence, rules=rules,
              examples=args.examples)
    if args.json:
        print(json.dumps(r, indent=1, ensure_ascii=False))
    else:
        print(f"html pages {r['html_pages']}, articles {r['articles']}"
              + (f" on {r['host']} ({r['off_host_skipped']} on other hosts not checked)"
                 if r["off_host_skipped"] else "")
              + "".join(f", {k} {v}" for k, v in sorted(r["problems"].items())))
        for rule, items in sorted(r["examples"].items()):
            for x in items:
                print(f"  {rule}  {x['page']}" + (f"  {x['detail']}" if "detail" in x else ""))
        print("PASS" if r["ok"] else "FAIL")
    return 0 if r["ok"] else 1

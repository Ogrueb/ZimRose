"""``zimrose inspect render``: load pages in headless Chromium, offline.

Serves the ZIM from a small local server (or uses a running kiwix-serve
given with ``--server``), loads its pages one by one in headless Chromium
and reports, per page:

* script errors (uncaught exceptions) and console errors;
* local requests that fail or answer 4xx/5xx, such as a missing image or
  script;
* requests that try to leave the ZIM. They are blocked, as they would fail
  in an offline reader, and listed;
* pages that link the ``graft widgets`` script where it never ran (the page
  keeps its ``client-nojs`` class).

On pages with collapsibles, PortableInfobox media tabs or sortable tables it
also exercises them (``--no-widgets`` to skip): a collapsible starts in the
state its markup gives and its toggle hides and shows it; the first tab pane
alone shows at start and each tab shows exactly its pane; a sortable header
gives ascending then descending order and keeps the same rows. Widgets that
no script set up (no toggle, table not made sortable) are counted, not
failed: a reader without script shows them expanded.

Exit status 0 when nothing is reported, 1 otherwise. ``--ignore`` takes
regular expressions for known findings (matched against the finding's text,
such as a URL), for faults the live site has too: archives mirror the source.

Needs the ``render`` extra and a Chromium for Playwright
(``pip install "zimrose[render]" && playwright install chromium``), or the
``-render`` image, which has both.
"""

from __future__ import annotations

import argparse
import http.server
import json
import os
import re
import sys
import threading
import time
import urllib.parse
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from zimrose.zimio import ZimRoseError, front_paths, iter_entries, main_path, open_archive

WIDGETS_SCRIPT = "offline-widgets.js"
"""The script ``graft widgets`` adds; it switches ``client-nojs`` to ``client-js``."""

_NOJS_LEFT = """(name) => /\\bclient-nojs\\b/.test(document.documentElement.className)
  && [...document.scripts].some(s => (s.getAttribute('src') || '').endsWith(name))"""

WIDGET_MARKUP = re.compile(r"""class\s*=\s*["'][^"']*\b(?:mw-collapsible|sortable|pi-media-collection)\b""")

PROBE = r"""
async (limitMs) => {
  const sleep = ms => new Promise(r => setTimeout(r, ms));
  const vis = e => !!(e && (e.offsetWidth || e.offsetHeight || e.getClientRects().length));
  const work = async () => {
    const out = {collapsible: [], tabs: [], sortable: []};
    // the markup before any script ran, to know each collapsible's intended start state
    let origCol = [];
    try {
      const src = await (await fetch(location.href)).text();
      const orig = new DOMParser().parseFromString(src, 'text/html');
      origCol = [...orig.querySelectorAll('.mw-collapsible')].map(e => /\bmw-collapsed\b/.test(e.className));
    } catch (e) {}
    const els = [...document.querySelectorAll('.mw-collapsible')];
    for (let i = 0; i < els.length; i++) {
      const el = els[i], tg = el.querySelector('.mw-collapsible-toggle');
      const r = {expectCollapsed: origCol[i] === true, toggle: !!tg};
      if (!tg) { out.collapsible.push(r); continue; }
      // the last row of a table (never the header), else the content block; its own
      // computed display, so hidden ancestors (a closed tab) do not count
      const target = () => el.tagName === 'TABLE' ? el.rows[el.rows.length - 1] : el.querySelector('.mw-collapsible-content');
      // when the collapsible itself is on screen, the target must have height to count as
      // shown (MediaWiki can collapse rows to zero height); else only its own display counts
      const shown = () => {
        const t = target(); if (!t) return null;
        if (getComputedStyle(t).display === 'none') return false;
        return vis(el) ? t.offsetHeight > 0 || t.getClientRects().length > 1 : true;
      };
      r.startHidden = shown() === false;
      const a = tg.querySelector('a') || tg;
      a.click(); await sleep(60); r.afterClickShown = shown();
      a.click(); await sleep(60); r.backHidden = shown() === false;
      out.collapsible.push(r);
    }
    for (const box of document.querySelectorAll('.pi-media-collection')) {
      const links = [...box.querySelectorAll('.pi-tab-link')], panes = [...box.querySelectorAll('.pi-media-collection-tab-content')];
      const state = () => panes.map(vis);
      const st = state();
      const r = {tabs: links.length, startOk: st.filter(Boolean).length === 1 && st[0] === true, each: []};
      for (let i = 0; i < links.length; i++) {
        links[i].click(); await sleep(30);
        const s = state(); r.each.push(s.filter(Boolean).length === 1 && s[i] === true);
      }
      out.tabs.push(r);
    }
    const num = s => { const t = s.replace(/[\s,$%]/g, ''); return /^[-+]?(\d+\.?\d*|\.\d+)$/.test(t) ? parseFloat(t) : null; };
    for (const t of document.querySelectorAll('table.sortable')) {
      const th = t.rows.length ? [...t.rows[0].cells].find(c => c.classList.contains('headerSort')) : null;
      const r = {enabled: t.classList.contains('jquery-tablesorter') && !!th};
      if (r.enabled) {
        const col = [...t.rows[0].cells].indexOf(th);
        const body = () => [...t.rows].slice(1).filter(x => x.parentNode.tagName !== 'TFOOT' && !x.querySelector('th.headerSort'));
        const keys = () => body().map(x => x.cells[col] ? (x.cells[col].getAttribute('data-sort-value') ?? x.cells[col].textContent).trim() : '');
        const before = body().map(x => x.textContent).sort().join('|');
        const mono = (ks, asc) => {
          const ns = ks.map(num), numeric = ks.every((k, i) => k === '' || ns[i] !== null);
          for (let i = 1; i < ks.length; i++) {
            const p = numeric ? (ks[i-1] === '' ? -Infinity : ns[i-1]) : ks[i-1].toLowerCase();
            const q = numeric ? (ks[i] === '' ? -Infinity : ns[i]) : ks[i].toLowerCase();
            if (numeric ? (asc ? p > q : p < q) : (asc ? p.localeCompare(q) > 0 : p.localeCompare(q) < 0)) return false;
          }
          return true;
        };
        th.click(); await sleep(30); r.asc = mono(keys(), true);
        th.click(); await sleep(30); r.desc = mono(keys(), false);
        r.sameRows = body().map(x => x.textContent).sort().join('|') === before;
      }
      out.sortable.push(r);
    }
    return out;
  };
  return await Promise.race([work(), sleep(limitMs).then(() => ({timedOut: true}))]);
}
"""


# --------------------------------------------------------------------------- local server


class ZimServer:
    """Serve a ZIM over HTTP on 127.0.0.1, entries at their own paths."""

    def __init__(self, zim: str | os.PathLike) -> None:
        self.archive = open_archive(zim)
        self.main = main_path(self.archive)
        lock = threading.Lock()                  # one archive, many browser connections
        archive, main = self.archive, self.main

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _lookup(self):
                u = urllib.parse.urlsplit(self.path)
                p = urllib.parse.unquote(u.path.lstrip("/"))
                cands = ([p + "?" + urllib.parse.unquote(u.query)] if u.query else []) + [p]
                with lock:
                    for c in cands:
                        if c and archive.has_entry_by_path(c):
                            e = archive.get_entry_by_path(c)
                            if e.is_redirect:
                                return "redirect", e.get_redirect_entry().path
                            it = e.get_item()
                            return "item", (bytes(it.content), it.mimetype)
                return None, None

            def do_GET(self):
                if self.path in ("", "/") and main:
                    return self._redirect(main)
                kind, val = self._lookup()
                if kind == "redirect":
                    return self._redirect(val)
                if kind is None:
                    self.send_response(404)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                body, mime = val
                self.send_response(200)
                self.send_header("Content-Type", mime)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(body)

            do_HEAD = do_GET

            def _redirect(self, path):
                self.send_response(302)
                self.send_header("Location", "/" + urllib.parse.quote(path))
                self.send_header("Content-Length", "0")
                self.end_headers()

        class Server(http.server.ThreadingHTTPServer):
            daemon_threads = True
            request_queue_size = 512             # a page may ask for 100+ images at once

            def handle_error(self, request, client_address):
                pass                             # the browser left the page: nothing to report

        self.server = Server(("127.0.0.1", 0), Handler)
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}/"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


# --------------------------------------------------------------------------- page choice


def html_pages(zim: str | os.PathLike, *, all_html: bool = False) -> tuple[list[str], set[str]]:
    """The HTML pages to load, and the subset whose markup has a widget."""
    a = open_archive(zim)
    front = None if all_html else front_paths(a)
    pages, widgets = [], set()
    for e in iter_entries(a):
        if e.is_redirect or (front is not None and e.path not in front):
            continue
        it = e.get_item()
        if not it.mimetype.startswith("text/html"):
            continue
        pages.append(e.path)
        if WIDGET_MARKUP.search(bytes(it.content).decode("utf-8", "replace")):
            widgets.add(e.path)
    return pages, widgets


def spread(items: list, n: int) -> list:
    """``n`` items spread evenly over ``items``, first and last included."""
    if n <= 0 or n >= len(items):
        return list(items)
    if n == 1:
        return [items[0]]
    step = (len(items) - 1) / (n - 1)
    return [items[round(i * step)] for i in range(n)]


# --------------------------------------------------------------------------- report


@dataclass
class RenderReport:
    pages: int = 0
    findings: list[dict] = field(default_factory=list)   # {page, kind, detail}
    ignored: int = 0
    widgets: dict = field(default_factory=lambda: {
        "pages": 0, "collapsibles": 0, "collapsibles_driven": 0, "tabsets": 0,
        "sortables": 0, "sortables_driven": 0})

    @property
    def ok(self) -> bool:
        return not self.findings

    def counts(self) -> Counter:
        return Counter(f["kind"] for f in self.findings)

    def to_dict(self) -> dict:
        return {"pages": self.pages, "ok": self.ok, "counts": dict(self.counts()),
                "ignored": self.ignored, "widgets": self.widgets, "findings": self.findings}


def widget_findings(r: dict, report: RenderReport) -> list[str]:
    """Problems in one page's widget probe result; counts go into ``report``."""
    w, out = report.widgets, []
    if r.get("timedOut"):
        return ["widget check timed out"]
    for i, x in enumerate(r.get("collapsible", [])):
        w["collapsibles"] += 1
        if not x.get("toggle"):
            continue
        w["collapsibles_driven"] += 1
        if x["startHidden"] != x["expectCollapsed"]:
            out.append(f"collapsible {i + 1} starts {'hidden' if x['startHidden'] else 'shown'}, "
                       f"markup says {'collapsed' if x['expectCollapsed'] else 'expanded'}")
        elif x["afterClickShown"] is not bool(x["startHidden"]) or x["backHidden"] != x["startHidden"]:
            out.append(f"collapsible {i + 1} toggle does not hide and show it")
    for i, x in enumerate(r.get("tabs", [])):
        w["tabsets"] += 1
        if not x["startOk"]:
            out.append(f"tab set {i + 1}: not exactly the first pane shown at start")
        elif not all(x["each"]):
            out.append(f"tab set {i + 1}: a tab does not show exactly its pane")
    for i, x in enumerate(r.get("sortable", [])):
        w["sortables"] += 1
        if not x.get("enabled"):
            continue
        w["sortables_driven"] += 1
        if not (x["asc"] and x["desc"]):
            out.append(f"sortable table {i + 1} does not sort both ways")
        elif not x["sameRows"]:
            out.append(f"sortable table {i + 1} changes its rows when sorted")
    return out


# --------------------------------------------------------------------------- browser


def _launch(p, chromium: str | None):
    exe = chromium or os.environ.get("ZIMROSE_CHROMIUM") or None
    try:
        return p.chromium.launch(executable_path=exe) if exe else p.chromium.launch()
    except Exception as e:  # noqa: BLE001 - Playwright's own errors are long
        raise ZimRoseError(
            "could not start Chromium: install it with 'playwright install chromium', give "
            "--chromium PATH (or ZIMROSE_CHROMIUM), or use the zimrose -render image. "
            f"Playwright said: {str(e).strip().splitlines()[0][:300]}") from e


def check(zim: str | os.PathLike, *, pages: list[str] | None = None, all_html: bool = False,
          sample: int = 0, limit: int = 0, widgets: bool = True, server: str | None = None,
          timeout: float = 30.0, ignore: list[re.Pattern] | None = None,
          chromium: str | None = None, shots: Path | None = None,
          shot_pages: list[str] | None = None, log=None) -> RenderReport:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as e:
        raise ZimRoseError('inspect render needs Playwright: pip install "zimrose[render]", '
                           "then playwright install chromium (or use the -render image)") from e
    all_pages, widget_pages = html_pages(zim, all_html=all_html)
    if pages:
        known = set(all_pages) if all_html else {p for p in html_pages(zim, all_html=True)[0]}
        missing = [p for p in pages if p not in known]
        if missing:
            raise ZimRoseError(f"not an HTML page in the ZIM: {missing[0]!r}"
                               + (f" and {len(missing) - 1} more" if len(missing) > 1 else ""))
        todo = list(pages)
        if not widget_pages.issuperset(todo):
            widget_pages |= html_pages(zim, all_html=True)[1] & set(todo)
    else:
        todo = spread(all_pages, sample) if sample else all_pages
    if limit:
        todo = todo[:limit]
    ignore = ignore or []
    report = RenderReport()
    local = ZimServer(zim) if not server else None
    base = local.base if local else (server if server.endswith("/") else server + "/")
    origin = "{0.scheme}://{0.netloc}".format(urllib.parse.urlsplit(base))

    def add(page, kind, detail):
        if any(r.search(detail) for r in ignore):
            report.ignored += 1
            return
        report.findings.append({"page": page, "kind": kind, "detail": detail[:300]})

    try:
        with sync_playwright() as p:
            browser = _launch(p, chromium)
            ctx = browser.new_context(service_workers="block")
            pg = ctx.new_page()
            cur = {"page": None, "events": []}

            def route(r):
                u = r.request.url
                if u.startswith(origin) or u.startswith(("data:", "blob:", "about:")):
                    r.continue_()
                else:
                    cur["events"].append(("external", u))
                    r.abort()

            pg.route("**/*", route)
            pg.on("pageerror", lambda e: cur["events"].append(("script-error", str(e))))
            pg.on("console", lambda m: m.type == "error" and not m.text.startswith("Failed to load resource")
                  and cur["events"].append(("console-error", m.text)))
            pg.on("requestfailed", lambda r: r.url.startswith(origin) and "ERR_ABORTED" not in (r.failure or "")
                  and cur["events"].append(("failed-request", f"{r.url[len(origin):]} ({r.failure})")))
            pg.on("response", lambda r: r.url.startswith(origin) and r.status >= 400 and cur["events"].append(
                ("failed-request", f"HTTP {r.status} {r.url[len(origin):]}")))
            t0 = time.monotonic()
            for k, path in enumerate(todo, 1):
                cur["page"], cur["events"] = path, []
                report.pages += 1
                try:
                    pg.goto(base + urllib.parse.quote(path), wait_until="load", timeout=timeout * 1000)
                    try:                         # let late scripts and lazy images finish
                        pg.wait_for_load_state("networkidle", timeout=min(5000, timeout * 1000))
                    except Exception:  # noqa: BLE001 - a page that keeps polling is still checked
                        pass
                    if pg.evaluate(_NOJS_LEFT, WIDGETS_SCRIPT):  # loaded late? one more chance
                        pg.wait_for_timeout(2000)
                        if pg.evaluate(_NOJS_LEFT, WIDGETS_SCRIPT):
                            cur["events"].append(("script-not-run",
                                                  f"{WIDGETS_SCRIPT} linked but client-nojs left on the page"))
                    if widgets and path in widget_pages:
                        report.widgets["pages"] += 1
                        r = pg.evaluate(PROBE, int(timeout * 1000))
                        for msg in widget_findings(r, report):
                            cur["events"].append(("widget", msg))
                except Exception as e:  # noqa: BLE001 - a broken page must not stop the sweep
                    cur["events"].append(("load-failed", str(e).strip().splitlines()[0]))
                seen = set()
                for kind, detail in cur["events"]:
                    if (kind, detail) not in seen:
                        seen.add((kind, detail))
                        add(path, kind, detail)
                if log and (k % 100 == 0 or k == len(todo)):
                    log(f"{k}/{len(todo)} pages, {len(report.findings)} findings, "
                        f"{time.monotonic() - t0:.0f} s")
            if shots:
                shots.mkdir(parents=True, exist_ok=True)
                pg.set_viewport_size({"width": 1280, "height": 900})
                for path in shot_pages or todo[:1]:
                    pg.goto(base + urllib.parse.quote(path), wait_until="load", timeout=timeout * 1000)
                    pg.wait_for_timeout(500)
                    name = re.sub(r"[^\w.-]+", "_", path).strip("_")[:120] or "page"
                    pg.screenshot(path=str(shots / f"{name}.png"))
            browser.close()
    finally:
        if local:
            local.close()
    return report


# --------------------------------------------------------------------------- CLI


def add_arguments(p: argparse.ArgumentParser) -> None:
    p.add_argument("zim", help="the ZIM to check")
    p.add_argument("--page", action="append", default=[], metavar="PATH",
                   help="check this page (repeat for more); default: every front article")
    p.add_argument("--pages-file", type=Path, help="file of page paths, one per line")
    p.add_argument("--all-html", action="store_true",
                   help="check every HTML entry, not only front articles")
    p.add_argument("--sample", type=int, default=0, metavar="N",
                   help="check N pages spread evenly over the ZIM")
    p.add_argument("--limit", type=int, default=0, metavar="N", help="check at most N pages")
    p.add_argument("--no-widgets", action="store_true", help="do not exercise the page widgets")
    p.add_argument("--server", metavar="URL",
                   help="use a running server instead of the built-in one; pages load from URL + "
                        "path, e.g. http://localhost:8080/content/<book>/")
    p.add_argument("--timeout", type=float, default=30.0, help="seconds per page (default 30)")
    p.add_argument("--ignore", action="append", default=[], metavar="REGEX",
                   help="leave out findings whose text matches (repeat for more)")
    p.add_argument("--ignore-file", type=Path, help="file of such regular expressions, one per line")
    p.add_argument("--chromium", help="Chromium executable (default: Playwright's own, or $ZIMROSE_CHROMIUM)")
    p.add_argument("--shots", type=Path, metavar="DIR", help="save screenshots here")
    p.add_argument("--shot", action="append", default=[], metavar="PATH",
                   help="page to screenshot (repeat; default: the first page checked)")
    p.add_argument("--out", type=Path, help="write the full report as JSON here")
    p.add_argument("--show", type=int, default=20, metavar="N",
                   help="print up to N findings (default 20)")


def run(args: argparse.Namespace) -> int:
    pages = list(args.page)
    if args.pages_file:
        pages += [s.strip() for s in args.pages_file.read_text(encoding="utf-8").splitlines() if s.strip()]
    ignore = [re.compile(x) for x in args.ignore]
    if args.ignore_file:
        from zimrose.proxy import read_deny_file

        ignore += read_deny_file(args.ignore_file)
    err = lambda s: print(s, file=sys.stderr)  # noqa: E731
    r = check(args.zim, pages=pages or None, all_html=args.all_html, sample=args.sample,
              limit=args.limit, widgets=not args.no_widgets, server=args.server,
              timeout=args.timeout, ignore=ignore, chromium=args.chromium, shots=args.shots,
              shot_pages=args.shot or None, log=err)
    c = r.counts()
    print(f"{r.pages} pages loaded, {len(r.findings)} findings"
          + (f" ({r.ignored} ignored)" if r.ignored else ""))
    for kind in ("script-error", "console-error", "failed-request", "external", "script-not-run",
                 "widget", "load-failed"):
        if c[kind]:
            pages_hit = len({f["page"] for f in r.findings if f["kind"] == kind})
            print(f"  {kind}: {c[kind]} on {pages_hit} pages")
    w = r.widgets
    if w["pages"]:
        print(f"  widgets on {w['pages']} pages: {w['collapsibles_driven']}/{w['collapsibles']} "
              f"collapsibles driven, {w['tabsets']} tab sets, "
              f"{w['sortables_driven']}/{w['sortables']} sortable tables driven")
    for f in r.findings[:max(0, args.show)]:
        print(f"  {f['kind'].upper()} {f['page']}: {f['detail']}")
    if args.out:
        args.out.write_text(json.dumps(r.to_dict(), indent=1, ensure_ascii=False) + "\n",
                            encoding="utf-8")
    return 0 if r.ok else 1

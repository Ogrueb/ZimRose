"""zimrose proxy: hold and retry, cache and replay, deny, block pages."""

import http.client
import json
import re
import shutil
import ssl
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from zimrose.cli import main
from zimrose.proxy import CacheProxy, ProxyConfig, is_block_page, read_deny_file
from zimrose.zimio import ZimRoseError


class Origin:
    """A fake wiki: answers each path from a script of (status, body) answers."""

    def __init__(self):
        self.hits: dict[str, int] = {}
        self.script: dict[str, list] = {}
        self.seen_ua: list[str] = []
        origin = self

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def do_GET(self):
                origin.hits[self.path] = origin.hits.get(self.path, 0) + 1
                origin.seen_ua.append(self.headers.get("User-Agent", ""))
                answers = origin.script.get(self.path, [(200, b"ok " + self.path.encode())])
                st, body = answers.pop(0) if len(answers) > 1 else answers[0]
                self.send_response(st)
                self.send_header("Content-Type", "text/plain")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            do_POST = do_GET

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.srv.daemon_threads = True
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def close(self):
        self.srv.shutdown()


@pytest.fixture
def origin():
    o = Origin()
    yield o
    o.close()


def _proxy(origin, tmp_path, **kw):
    cfg = ProxyConfig(origins={"wiki.test": ("http", origin.port)}, cache=tmp_path / "cache",
                      upstream_ip={"wiki.test": "127.0.0.1"}, first_wait=0.05, max_wait=0.2,
                      timeout=5, **kw)
    proxy = CacheProxy(cfg, log=lambda *a: None)
    srv = proxy.make_server("127.0.0.1", 0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return proxy, srv


def _get(srv, path, host="wiki.test", method="GET", headers=None):
    c = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=10)
    c.request(method, path, headers={"Host": host, "User-Agent": "Scraper/1 (op@example.org)",
                                     **(headers or {})})
    r = c.getresponse()
    out = r.status, r.read()
    c.close()
    return out


def test_cache_and_replay(origin, tmp_path):
    proxy, srv = _proxy(origin, tmp_path)
    assert _get(srv, "/w/a") == (200, b"ok /w/a")
    assert _get(srv, "/w/a") == (200, b"ok /w/a")
    assert origin.hits["/w/a"] == 1
    assert proxy.stats["hit"] == 1 and proxy.stats["stored"] == 1
    assert origin.seen_ua == ["Scraper/1 (op@example.org)"]   # the scraper's own headers
    srv.shutdown()
    # a new proxy on the same cache replays without the origin
    proxy2, srv2 = _proxy(origin, tmp_path)
    assert _get(srv2, "/w/a") == (200, b"ok /w/a")
    assert origin.hits["/w/a"] == 1
    srv2.shutdown()


def test_holds_and_retries_through_an_outage(origin, tmp_path):
    origin.script["/w/b"] = [(521, b"down"), (502, b"down"), (503, b"down"), (200, b"back")]
    proxy, srv = _proxy(origin, tmp_path)
    assert _get(srv, "/w/b") == (200, b"back")
    assert proxy.stats["retry"] >= 1 and proxy.stats["miss"] == 1
    assert origin.hits["/w/b"] >= 4          # held request and probe together worked through it
    # 404 is an answer: passed on and cached
    origin.script["/w/missing"] = [(404, b"nope")]
    assert _get(srv, "/w/missing") == (404, b"nope")
    assert _get(srv, "/w/missing") == (404, b"nope")
    assert origin.hits["/w/missing"] == 1
    srv.shutdown()


def test_block_page_is_retried_never_cached(origin, tmp_path):
    origin.script["/w/c"] = [(403, b"<title>Just a moment...</title>"), (200, b"real")]
    proxy, srv = _proxy(origin, tmp_path)
    assert _get(srv, "/w/c") == (200, b"real")
    assert proxy.stats["retry"] >= 1
    srv.shutdown()
    assert is_block_page(403, b"<title>Just a moment...</title>")
    assert not is_block_page(403, b"Forbidden")


def test_gives_up_after_max_hold(origin, tmp_path):
    origin.script["/w/d"] = [(500, b"err")]
    proxy, srv = _proxy(origin, tmp_path, max_hold=0.5)
    t = time.monotonic()
    st, _ = _get(srv, "/w/d")
    assert st == 504 and time.monotonic() - t < 5
    assert proxy.stats["gave_up"] == 1
    srv.shutdown()


def test_deny_unknown_host_post_and_stats(origin, tmp_path):
    deny = tmp_path / "deny.txt"
    deny.write_text("# comment\n\nwiki\\.test/w/Special:\n", encoding="utf-8")
    proxy, srv = _proxy(origin, tmp_path, deny=read_deny_file(deny))
    assert _get(srv, "/w/Special%3ARandom")[0] == 404
    assert "/w/Special%3ARandom" not in origin.hits
    assert _get(srv, "/x", host="elsewhere.test")[0] == 421
    assert _get(srv, "/w/p", method="POST") == (200, b"ok /w/p")
    assert _get(srv, "/w/p", method="POST") == (200, b"ok /w/p")
    assert origin.hits["/w/p"] == 2          # POST is never cached
    assert _get(srv, "/w/r", headers={"Range": "bytes=0-1"})[0] == 200
    assert _get(srv, "/w/r")[0] == 200
    assert origin.hits["/w/r"] == 2          # nor a range request
    st, body = _get(srv, "/__proxy_stats")
    assert st == 200 and json.loads(body)["denied"] == 1
    srv.shutdown()


def test_one_fetch_per_url(origin, tmp_path):
    origin.script["/w/slow"] = [(503, b""), (200, b"done")]
    proxy, srv = _proxy(origin, tmp_path)
    results = []
    ts = [threading.Thread(target=lambda: results.append(_get(srv, "/w/slow"))) for _ in range(4)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert results == [(200, b"done")] * 4
    assert proxy.stats["miss"] == 1          # one upstream fetch; the other three from cache
    assert origin.hits["/w/slow"] <= 3       # the failure, perhaps a probe, one success
    srv.shutdown()


def test_bad_inputs(tmp_path):
    with pytest.raises(ZimRoseError):
        ProxyConfig.parse_origins(["wiki.test"])
    with pytest.raises(ZimRoseError):
        ProxyConfig.parse_origins(["https://wiki.test/w/"])
    assert ProxyConfig.parse_origins(["https://Wiki.Test"]) == {"wiki.test": ("https", 443)}
    bad = tmp_path / "bad.txt"
    bad.write_text("(\n", encoding="utf-8")
    with pytest.raises(ZimRoseError, match="bad regular expression"):
        read_deny_file(bad)
    assert main(["proxy", "serve", "--origin", "https://wiki.test", "--cache", str(tmp_path)]) == 2
    assert main(["proxy", "serve", "--origin", "https://wiki.test", "--cache", str(tmp_path),
                 "--listen-https", "8443"]) == 2


@pytest.mark.skipif(not shutil.which("openssl"), reason="openssl not on the PATH")
def test_certs_and_https_front(origin, tmp_path, capsys):
    certs = tmp_path / "certs"
    assert main(["proxy", "certs", str(certs), "wiki.test", "img.wiki.test"]) == 0
    for f in ("ca.pem", "leaf.pem", "leaf.key"):
        assert (certs / f).is_file()
    proxy = CacheProxy(ProxyConfig(origins={"wiki.test": ("http", origin.port)},
                                   cache=tmp_path / "c", upstream_ip={"wiki.test": "127.0.0.1"}),
                       log=lambda *a: None)
    srv = proxy.make_server("127.0.0.1", 0, cert=str(certs / "leaf.pem"), key=str(certs / "leaf.key"))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    ctx = ssl.create_default_context(cafile=str(certs / "ca.pem"))
    ctx.check_hostname = False               # we connect to 127.0.0.1; the name is checked below
    c = http.client.HTTPSConnection("127.0.0.1", srv.server_address[1], context=ctx, timeout=10)
    c.request("GET", "/w/x", headers={"Host": "wiki.test"})
    r = c.getresponse()
    assert (r.status, r.read()) == (200, b"ok /w/x")
    cert = c.sock.getpeercert()
    assert ("DNS", "img.wiki.test") in cert["subjectAltName"]
    c.close()
    srv.shutdown()
    assert re.search(r"ca\.pem", capsys.readouterr().out)

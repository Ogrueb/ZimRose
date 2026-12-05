"""``zimrose proxy``: a caching, retrying proxy in front of a wiki.

A long scraper run (mwoffliner above all) cannot resume: one outage of the
wiki ends it, and the next run fetches everything again. Put this proxy
between the scraper and the wiki and both problems go:

* a 429, a 5xx (including Cloudflare's 52x), a connection error or a known
  block page never reaches the scraper. The proxy holds the request and
  retries with backoff, honouring ``Retry-After``, until the wiki answers or
  ``--max-hold`` passes, and then answers 504;
* while the wiki is down, every request waits behind one probe instead of
  each hammering the wiki on its own;
* good ``GET`` answers (200, 301, 302, 304, 404, 410) are stored on disk, so a
  rerun after any crash replays from the cache and only fetches what is new;
* one upstream fetch per URL at a time, at most ``--max-upstream`` at once,
  with an optional ``--delay`` after each.

It is not a way around a site's defences. It forwards the scraper's own
request headers (User-Agent included), solves no challenges and never caches
a block page.

Steps:

``serve``
    Run the proxy. The ``Host`` header picks the origin, so one proxy can
    front several hosts (``--origin`` repeated, e.g. a wiki and its image
    host). Point the scraper at it with a hosts entry (Docker's
    ``--add-host``) and, for HTTPS, a certificate from ``certs``.
    ``GET /__proxy_stats`` returns the counters as JSON.

``certs``
    Make a short-lived local CA and a certificate for the given host names
    with ``openssl``. Trust ``ca.pem`` in the scraper (for mwoffliner:
    ``NODE_EXTRA_CA_CERTS=/certs/ca.pem``) and serve with ``leaf.pem`` and
    ``leaf.key``.

The cache holds the wiki's raw answers, images included: budget disk about
the size of the media, and delete it with the certificates once the ZIM is
final.
"""

from __future__ import annotations

import argparse
import hashlib
import http.client
import json
import os
import re
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit

from zimrose.zimio import ZimRoseError

HOP = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te",
       "trailers", "transfer-encoding", "upgrade", "content-length", "server", "date"}
RETRY_STATUS = {429, 500, 502, 503, 504} | set(range(520, 528))
CACHE_STATUS = {200, 301, 302, 304, 404, 410}
BLOCK_MARKERS = (b"Attention Required! | Cloudflare", b"Just a moment...",
                 b"Checking your browser")
STATS_PATH = "/__proxy_stats"


def is_block_page(status: int, body: bytes) -> bool:
    """A challenge or block page that must be retried and never cached."""
    return status in (403, 503) and any(m in body[:4000] for m in BLOCK_MARKERS)


def read_deny_file(path: str | os.PathLike) -> list[re.Pattern]:
    """Regular expressions, one per line; blank lines and ``#`` comments skipped."""
    out = []
    for n, line in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), 1):
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        try:
            out.append(re.compile(s))
        except re.error as e:
            raise ZimRoseError(f"{path}:{n}: bad regular expression {s!r}: {e}") from e
    return out


@dataclass
class ProxyConfig:
    origins: dict[str, tuple[str, int]]          # host -> (scheme, port)
    cache: Path
    deny: list[re.Pattern] = field(default_factory=list)
    upstream_ip: dict[str, str] = field(default_factory=dict)
    max_upstream: int = 4
    delay: float = 0.0
    timeout: float = 60.0
    max_hold: float = 6 * 3600
    first_wait: float = 5.0                      # first retry wait; grows x1.6 to max_wait
    max_wait: float = 120.0
    probe_path: str | None = None                # None: probe with the request that failed
    verify_tls: bool = True
    upstream_proxy: tuple[str, int] | None = None  # reach origins through this HTTP proxy (CONNECT)

    @staticmethod
    def parse_origins(urls: list[str]) -> dict[str, tuple[str, int]]:
        out = {}
        for o in urls:
            u = urlsplit(o)
            if u.scheme not in ("http", "https") or not u.hostname:
                raise ZimRoseError(f"--origin must be an http(s) URL such as https://wiki.example.org; got {o!r}")
            if u.path not in ("", "/"):
                raise ZimRoseError(f"--origin is a scheme and host only, without a path; got {o!r}")
            out[u.hostname.lower()] = (u.scheme, u.port or (443 if u.scheme == "https" else 80))
        return out


def log(*a) -> None:
    print(time.strftime("%H:%M:%S"), *a, file=sys.stderr, flush=True)


class CacheProxy:
    """The proxy's state, shared by the request handler threads."""

    def __init__(self, cfg: ProxyConfig, *, log=log) -> None:
        if not cfg.origins:
            raise ZimRoseError("give at least one --origin")
        self.cfg = cfg
        self.log = log
        self.stats = {"hit": 0, "miss": 0, "retry": 0, "stored": 0, "denied": 0, "gave_up": 0}
        self._slock = threading.Lock()
        self._up = threading.BoundedSemaphore(max(1, cfg.max_upstream))
        self._keylocks: dict[str, list] = {}
        self._kl = threading.Lock()
        self._gate = threading.Event()
        self._gate.set()                         # cleared while an origin is known to be down
        self._gate_lock = threading.Lock()
        self._probing = False
        cfg.cache.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------------ helpers
    def bump(self, k: str) -> None:
        with self._slock:
            self.stats[k] += 1

    def key_path(self, host: str, path: str, accept_enc: str) -> Path:
        h = hashlib.sha256(f"{host}\n{path}\n{accept_enc}".encode()).hexdigest()
        return self.cfg.cache / h[:2] / h

    def denied(self, host: str, path: str) -> bool:
        full = host + unquote(path)
        return any(r.search(full) for r in self.cfg.deny)

    def load(self, kp: Path):
        meta = kp.with_suffix(".meta")
        if not meta.exists():
            return None
        m = json.loads(meta.read_text(encoding="utf-8"))
        return m["status"], [tuple(h) for h in m["headers"]], kp.with_suffix(".body").read_bytes()

    def store(self, kp: Path, url: str, status: int, headers, body: bytes) -> None:
        kp.parent.mkdir(parents=True, exist_ok=True)
        b, m = kp.with_suffix(".body"), kp.with_suffix(".meta")
        bt, mt = kp.with_suffix(".body.tmp"), kp.with_suffix(".meta.tmp")
        bt.write_bytes(body)
        mt.write_text(json.dumps({"status": status, "headers": headers, "url": url}), encoding="utf-8")
        os.replace(bt, b)
        os.replace(mt, m)                        # the .meta file last: it commits the entry
        self.bump("stored")

    # ------------------------------------------------------------------ upstream
    def fetch_once(self, host: str, method: str, path: str, headers: dict, body: bytes | None):
        scheme, port = self.cfg.origins[host]
        ip = self.cfg.upstream_ip.get(host, host)
        if self.cfg.upstream_proxy:
            ph, pp = self.cfg.upstream_proxy
            if scheme == "https":
                conn = http.client.HTTPSConnection(ph, pp, timeout=self.cfg.timeout,
                                                   context=self._tls_context())
            else:
                conn = http.client.HTTPConnection(ph, pp, timeout=self.cfg.timeout)
            conn.set_tunnel(ip if ip != host and scheme == "http" else host, port)
        elif scheme == "https":
            ctx = self._tls_context()
            conn = http.client.HTTPSConnection(host, port, timeout=self.cfg.timeout, context=ctx)
            if ip != host:                       # connect to a fixed address, verify the real name
                raw = socket.create_connection((ip, port), self.cfg.timeout)
                conn.sock = ctx.wrap_socket(raw, server_hostname=host)
        else:
            conn = http.client.HTTPConnection(ip, port, timeout=self.cfg.timeout)
        try:
            conn.request(method, path, body=body, headers=headers)
            r = conn.getresponse()
            return r.status, r.getheaders(), r.read()
        finally:
            conn.close()

    def _tls_context(self) -> ssl.SSLContext:
        ctx = ssl.create_default_context()
        if not self.cfg.verify_tls:
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
        return ctx

    def _probe_loop(self, host: str, path: str, headers: dict) -> None:
        delay = self.cfg.first_wait * 2
        while True:
            try:
                st, _, data = self.fetch_once(host, "GET", path, headers, None)
                if st not in RETRY_STATUS and not is_block_page(st, data):
                    self.log("origin back:", host, st)
                    break
            except Exception:  # noqa: BLE001 - any failure means still down
                pass
            time.sleep(delay)
            delay = min(delay * 1.5, self.cfg.max_wait)
        with self._gate_lock:
            self._probing = False
            self._gate.set()

    def _mark_down(self, host: str, path: str, headers: dict) -> None:
        with self._gate_lock:
            if self._gate.is_set():
                self.log("origin down, holding requests:", host)
                self._gate.clear()
            if not self._probing:
                self._probing = True
                probe = self.cfg.probe_path or path
                ph = {k: v for k, v in headers.items() if k.lower() in ("host", "user-agent", "accept")}
                threading.Thread(target=self._probe_loop, args=(host, probe, ph), daemon=True).start()

    def upstream(self, host: str, method: str, path: str, headers: dict, body: bytes | None):
        """Retry until an answer worth passing on; None after ``max_hold`` seconds."""
        start, wait = time.monotonic(), self.cfg.first_wait
        while True:
            if not self._gate.wait(timeout=max(0.0, self.cfg.max_hold - (time.monotonic() - start))):
                why = "origin still down"
            else:
                try:
                    with self._up:
                        st, hd, data = self.fetch_once(host, method, path, headers, body)
                        if self.cfg.delay:
                            time.sleep(self.cfg.delay)
                    blocked = is_block_page(st, data)
                    if st not in RETRY_STATUS and not blocked:
                        return st, hd, data
                    why = f"HTTP {st}" + (" (block page)" if blocked else "")
                    ra = dict((k.lower(), v) for k, v in hd).get("retry-after", "")
                    if ra.strip().isdigit():
                        wait = max(wait, min(int(ra), 600))
                except Exception as e:  # noqa: BLE001 - connection errors are retried
                    why = type(e).__name__
            self.bump("retry")
            held = time.monotonic() - start
            if held >= self.cfg.max_hold:
                self.bump("gave_up")
                self.log(f"giving up after {int(held)} s ({why}): {host}{path[:80]}")
                return None
            if why != "HTTP 429":
                self._mark_down(host, path, headers)
            self.log(f"retry in {wait:.0f} s ({why}): {host}{path[:80]}")
            time.sleep(min(wait, max(0.0, self.cfg.max_hold - held)))
            wait = min(wait * 1.6, self.cfg.max_wait)

    # ------------------------------------------------------------------ one request
    def _keylock(self, key: str):
        with self._kl:
            ent = self._keylocks.setdefault(key, [threading.Lock(), 0])
            ent[1] += 1
            return ent

    def _keyrelease(self, key: str, ent) -> None:
        with self._kl:
            ent[1] -= 1
            if ent[1] == 0:
                self._keylocks.pop(key, None)

    def handle(self, method: str, host: str, path: str, headers: dict, body: bytes | None):
        """Answer one request: (status, headers, body)."""
        if path == STATS_PATH:
            with self._slock:
                data = json.dumps(self.stats).encode()
            return 200, [("Content-Type", "application/json")], data
        if host not in self.cfg.origins:
            return 421, [("Content-Type", "text/plain")], b"unknown host " + host.encode()
        if self.cfg.deny and self.denied(host, path):
            self.bump("denied")
            self.log("denied:", (host + unquote(path))[:120])
            return 404, [("Content-Type", "text/plain")], b"denied by capture policy"
        lower = {k.lower(): v for k, v in headers.items()}
        cacheable = method in ("GET", "HEAD") and "range" not in lower
        kp = self.key_path(host, path, lower.get("accept-encoding", "")) if cacheable else None
        if kp is not None:
            hit = self.load(kp)
            if hit:
                self.bump("hit")
                return hit
        key = str(kp) if kp is not None else f"{id(threading.current_thread())}-{time.monotonic_ns()}"
        ent = self._keylock(key)
        try:
            with ent[0]:                         # one fetch per key; a retry finds it cached
                if kp is not None:
                    hit = self.load(kp)
                    if hit:
                        self.bump("hit")
                        return hit
                self.bump("miss")
                fh = {k: v for k, v in headers.items() if k.lower() not in HOP and k.lower() != "host"}
                fh["Host"] = host
                res = self.upstream(host, method, path, fh, body)
                if res is None:
                    return 504, [("Content-Type", "text/plain")], b"origin unavailable (proxy gave up)"
                st, hd, data = res
                hd = [(k, v) for k, v in hd if k.lower() not in HOP]
                if kp is not None and method == "GET" and st in CACHE_STATUS:
                    self.store(kp, host + path, st, hd, data)
                return st, hd, data
        finally:
            self._keyrelease(key, ent)

    # ------------------------------------------------------------------ server
    def make_server(self, bind: str, port: int, *, cert: str | None = None,
                    key: str | None = None) -> ThreadingHTTPServer:
        proxy = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"
            server_version = "zimrose-proxy"

            def log_message(self, *a):  # noqa: D401 - quiet
                pass

            def _any(self):
                host = (self.headers.get("Host") or "").split(":")[0].lower()
                n = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(n) if n else None
                st, hd, data = proxy.handle(self.command, host, self.path, dict(self.headers.items()), body)
                try:
                    self.send_response(st)
                    for k, v in hd:
                        if k.lower() not in HOP:
                            self.send_header(k, v)
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    if self.command != "HEAD":
                        self.wfile.write(data)
                except OSError:
                    pass                         # client gave up; a GET is cached for its retry

            do_GET = do_HEAD = do_POST = do_PUT = do_DELETE = do_OPTIONS = _any

        class Server(ThreadingHTTPServer):
            daemon_threads = True
            request_queue_size = 256

        srv = Server((bind, port), Handler)
        if cert:
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ctx.load_cert_chain(cert, key)
            srv.socket = ctx.wrap_socket(srv.socket, server_side=True)
        return srv


# --------------------------------------------------------------------------- certificates


def make_certs(outdir: str | os.PathLike, hosts: list[str], days: int = 30) -> Path:
    """A local CA (``ca.pem``) and a leaf certificate for ``hosts``, via openssl."""
    if not hosts:
        raise ZimRoseError("give at least one host name for the certificate")
    openssl = shutil.which("openssl")
    if not openssl:
        raise ZimRoseError("openssl is not on the PATH; it is in the zimrose image")
    out = Path(outdir)
    out.mkdir(parents=True, exist_ok=True)

    def run(*a):
        r = subprocess.run([openssl, *a], cwd=out, capture_output=True, text=True)
        if r.returncode:
            raise ZimRoseError(f"openssl {a[0]} failed: {r.stderr.strip()[-400:]}")

    san = ",".join(f"DNS:{h}" for h in hosts)
    run("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", "ca.key", "-out", "ca.pem",
        "-days", str(days), "-subj", "/CN=zimrose local capture CA",
        "-addext", "basicConstraints=critical,CA:TRUE",
        "-addext", "keyUsage=critical,keyCertSign,cRLSign",
        "-addext", "subjectKeyIdentifier=hash")
    run("req", "-newkey", "rsa:2048", "-nodes", "-keyout", "leaf.key", "-out", "leaf.csr",
        "-subj", f"/CN={hosts[0]}")
    with tempfile.NamedTemporaryFile("w", suffix=".cnf", dir=out, delete=False) as f:
        f.write(f"subjectAltName={san}\nbasicConstraints=critical,CA:FALSE\n"
                "keyUsage=critical,digitalSignature,keyEncipherment\n"
                "extendedKeyUsage=serverAuth\n"
                "subjectKeyIdentifier=hash\nauthorityKeyIdentifier=keyid,issuer\n")
        ext = f.name
    try:
        run("x509", "-req", "-in", "leaf.csr", "-CA", "ca.pem", "-CAkey", "ca.key",
            "-CAcreateserial", "-out", "leaf.pem", "-days", str(days), "-extfile", ext)
    finally:
        os.unlink(ext)
    (out / "leaf.csr").unlink(missing_ok=True)
    return out


# --------------------------------------------------------------------------- CLI


def add_arguments(sp: argparse.ArgumentParser) -> None:
    sub = sp.add_subparsers(dest="proxy_cmd", metavar="<step>")

    p = sub.add_parser("serve", help="run the proxy")
    p.add_argument("--origin", action="append", required=True, metavar="URL",
                   help="a host to front, as scheme and host (repeat for more hosts), "
                        "e.g. https://wiki.example.org")
    p.add_argument("--cache", required=True, type=Path, help="folder for the stored answers")
    p.add_argument("--bind", default="127.0.0.1",
                   help="address to listen on (default 127.0.0.1; 0.0.0.0 inside a container)")
    p.add_argument("--listen-http", type=int, metavar="PORT", help="plain HTTP port")
    p.add_argument("--listen-https", type=int, metavar="PORT", help="HTTPS port (needs --cert and --key)")
    p.add_argument("--cert", help="certificate chain for --listen-https (leaf.pem from 'certs')")
    p.add_argument("--key", help="private key for --listen-https (leaf.key from 'certs')")
    p.add_argument("--deny", type=Path,
                   help="file of regular expressions, one per line, matched against host + "
                        "decoded path; a match gets a local 404 and is never fetched")
    p.add_argument("--upstream-ip", action="append", default=[], metavar="HOST=IP",
                   help="reach HOST at IP, for when the hosts file points HOST at this proxy")
    p.add_argument("--upstream-proxy", metavar="HOST:PORT",
                   help="reach the origins through this HTTP proxy (CONNECT tunnel)")
    p.add_argument("--max-upstream", type=int, default=4,
                   help="upstream requests at once (default 4)")
    p.add_argument("--delay", type=float, default=0.0,
                   help="seconds each upstream slot waits after a fetch (default 0)")
    p.add_argument("--timeout", type=float, default=60.0, help="upstream timeout in seconds (default 60)")
    p.add_argument("--max-hold", type=float, default=6 * 3600,
                   help="seconds to hold a request before answering 504 (default 21600)")
    p.add_argument("--probe-path",
                   help="path to probe while an origin is down (default: the request that failed)")
    p.add_argument("--stats-every", type=float, default=60.0,
                   help="seconds between counter lines in the log (default 60, 0 for none)")

    p = sub.add_parser("certs", help="make a local CA and a certificate for the fronted hosts")
    p.add_argument("outdir", help="folder for ca.pem, ca.key, leaf.pem and leaf.key")
    p.add_argument("hosts", nargs="+", help="host names the certificate covers")
    p.add_argument("--days", type=int, default=30, help="validity in days (default 30)")


def run(args: argparse.Namespace) -> int:
    cmd = getattr(args, "proxy_cmd", None)
    if cmd == "certs":
        out = make_certs(args.outdir, args.hosts, args.days)
        print(f"wrote {out / 'ca.pem'} (trust this in the scraper), "
              f"{out / 'leaf.pem'} and {out / 'leaf.key'} (serve with these)")
        return 0
    if cmd != "serve":
        raise ZimRoseError("choose a step: serve or certs (zimrose proxy --help)")
    if not (args.listen_http or args.listen_https):
        raise ZimRoseError("give --listen-http PORT, --listen-https PORT or both")
    if args.listen_https and not (args.cert and args.key):
        raise ZimRoseError("--listen-https needs --cert and --key (make them with 'zimrose proxy certs')")
    ips = {}
    for x in args.upstream_ip:
        if "=" not in x:
            raise ZimRoseError(f"--upstream-ip takes HOST=IP; got {x!r}")
        h, ip = x.split("=", 1)
        ips[h.strip().lower()] = ip.strip()
    up = None
    if args.upstream_proxy:
        u = urlsplit(args.upstream_proxy if "//" in args.upstream_proxy else "//" + args.upstream_proxy)
        if not (u.hostname and u.port):
            raise ZimRoseError(f"--upstream-proxy takes HOST:PORT; got {args.upstream_proxy!r}")
        up = (u.hostname, u.port)
    cfg = ProxyConfig(upstream_proxy=up, 
        origins=ProxyConfig.parse_origins(args.origin), cache=args.cache,
        deny=read_deny_file(args.deny) if args.deny else [], upstream_ip=ips,
        max_upstream=args.max_upstream, delay=args.delay, timeout=args.timeout,
        max_hold=args.max_hold, probe_path=args.probe_path)
    proxy = CacheProxy(cfg)
    if cfg.deny:
        log("deny patterns:", len(cfg.deny))
    servers = []
    for port, tls in ((args.listen_http, False), (args.listen_https, True)):
        if port:
            servers.append(proxy.make_server(args.bind, port, cert=args.cert if tls else None,
                                             key=args.key if tls else None))
            log(f"listening on {args.bind}:{port}", "(https)" if tls else "(http)",
                "for", ", ".join(cfg.origins))
    for s in servers[1:]:
        threading.Thread(target=s.serve_forever, daemon=True).start()
    if args.stats_every > 0:
        def stats():
            while True:
                time.sleep(args.stats_every)
                log("stats", json.dumps(proxy.stats))
        threading.Thread(target=stats, daemon=True).start()
    try:
        servers[0].serve_forever()
    finally:
        log("stats", json.dumps(proxy.stats))
    return 0

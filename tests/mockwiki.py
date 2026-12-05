"""A tiny local MediaWiki stand-in: api.php imageinfo plus the original files.

Serves the synthetic ZIM's images at their "full" sizes, so hydrate can be
tested without the network. ``fail_first`` makes the first N requests answer
503, to exercise the back-off.
"""

from __future__ import annotations

import hashlib
import json
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from zimrose.testing.synthzim import IMAGES, _encode, _mime


class MockWiki:
    def __init__(self, fail_first: int = 0) -> None:
        self.files = {n: _encode(n, full, seed) for seed, (n, (full, _tw)) in enumerate(IMAGES.items())}
        self.sizes = {n: full for n, (full, _tw) in IMAGES.items()}
        self.fail_first = fail_first
        self.requests: list[tuple[str, str]] = []
        mock = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                mock.requests.append((self.path, self.headers.get("User-Agent", "")))
                if mock.fail_first > 0:
                    mock.fail_first -= 1
                    self.send_response(503)
                    self.send_header("Retry-After", "0")
                    self.end_headers()
                    return
                u = urllib.parse.urlsplit(self.path)
                if u.path == "/w/api.php":
                    q = urllib.parse.parse_qs(u.query)
                    if q.get("list") == ["allimages"]:
                        body = json.dumps(mock.allimages(q)).encode()
                    else:
                        body = json.dumps(mock.answer(q["titles"][0].split("|"),
                                                      q.get("iiurlwidth", [None])[0])).encode()
                    self._send(200, "application/json", body)
                elif u.path.startswith("/thumbs/"):
                    name = urllib.parse.unquote(u.path[len("/thumbs/"):]).split("px-", 1)[1]
                    data = mock.files[name]
                    if name.endswith(".gif"):  # the wiki flattens it: first frame only
                        from PIL import Image
                        import io
                        b = io.BytesIO()
                        Image.open(io.BytesIO(data)).save(b, "GIF")
                        data = b.getvalue()
                    self._send(200, _mime(name), data)
                elif u.path.startswith("/images/"):
                    name = urllib.parse.unquote(u.path[len("/images/"):])
                    if name in mock.files:
                        self._send(200, _mime(name), mock.files[name])
                    else:
                        self._send(404, "text/plain", b"no")
                else:
                    self._send(404, "text/plain", b"no")

            def _send(self, code, ctype, body):
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.api = self.url + "/w/api.php"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def allimages(self, q):
        """list=allimages for GIFs, two per batch so continuation is exercised."""
        gifs = sorted(n for n in self.files if n.endswith(".gif")) + ["Static.gif"]
        start = int(q.get("aicontinue", ["0"])[0])
        rows = []
        for n in gifs[start:start + 2]:
            w, h = self.sizes.get(n, (10, 10))
            frames = 4 if n in self.files else 1
            rows.append({"name": n, "width": w, "height": h, "size": 100,
                         "url": f"{self.url}/images/{n}",
                         "metadata": [{"name": "frameCount", "value": frames}]})
        d = {"query": {"allimages": rows}}
        if start + 2 < len(gifs):
            d["continue"] = {"aicontinue": str(start + 2), "continue": "-||"}
        return d

    def answer(self, titles, width=None):
        pages, norm = [], []
        for t in titles:
            name = t.split(":", 1)[1]
            canon = name.replace("_", " ")
            if canon != name:
                norm.append({"from": t, "to": "File:" + canon})
            key = canon.replace(" ", "_")
            if key in self.files:
                w, h = self.sizes[key]
                data = self.files[key]
                ii = {"url": f"{self.url}/images/{urllib.parse.quote(key)}",
                      "width": w, "height": h, "size": len(data), "mime": _mime(key),
                      "sha1": hashlib.sha1(data).hexdigest()}
                if key.endswith(".gif"):
                    ii["metadata"] = [{"name": "frameCount", "value": 4}]
                if width:
                    ii["thumburl"] = f"/thumbs/{width}px-{urllib.parse.quote(key)}"
                pages.append({"title": "File:" + canon, "imageinfo": [ii]})
            else:
                pages.append({"title": "File:" + canon, "missing": True})
        return {"batchcomplete": True, "query": {"normalized": norm, "pages": pages}}

    def close(self):
        self.server.shutdown()

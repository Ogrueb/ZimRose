import pytest

from conftest import UA
from zimrose import __version__
from zimrose.wiki import WikiClient, check_user_agent, file_name_candidates
from zimrose.zimio import ZimRoseError


@pytest.mark.parametrize("ua", ["", None, "MyArchive/1.0", "python-urllib"])
def test_user_agent_needs_contact(ua):
    with pytest.raises(ZimRoseError):
        check_user_agent(ua)


def test_user_agent_gets_tool_name():
    assert check_user_agent("A/1 (a@b.org)") == f"A/1 (a@b.org) zimrose/{__version__}"
    assert "zimrose/" in check_user_agent("A/1 (https://example.org/me)")


@pytest.mark.parametrize("path,first,also", [
    ("_assets_/h/Rose.jpg", "Rose.jpg", None),
    ("_assets_/h/Home%2C_Town.JPG", "Home,_Town.JPG", "Home%2C_Town.JPG"),
    ("_assets_/h/Map.svg.png", "Map.svg.png", "Map.svg"),
    ("_assets_/thumb/220px-Rose.jpg", "220px-Rose.jpg", "Rose.jpg"),
    ("_assets_/h/120px-Plan.svg.png", "120px-Plan.svg.png", "Plan.svg"),
])
def test_file_name_candidates(path, first, also):
    c = file_name_candidates(path)
    assert c[0] == first
    if also:
        assert also in c


def test_backoff_and_user_agent(mockwiki):
    mockwiki.fail_first = 2
    slept = []
    c = WikiClient(mockwiki.api, UA, delay=0, sleep=slept.append)
    info = c.imageinfo(["Rose.jpg", "Missing.png", "Rose_diagram.png"])
    assert set(info) == {"Rose.jpg", "Rose_diagram.png"}
    assert info["Rose.jpg"]["width"] == 1200
    assert len(mockwiki.requests) == 3
    assert all(ua.startswith("ZimRoseTests/1.0") for _, ua in mockwiki.requests)
    assert len([s for s in slept if s > 0]) >= 2


def test_gives_up(mockwiki):
    mockwiki.fail_first = 100
    c = WikiClient(mockwiki.api, UA, delay=0, retries=2, sleep=lambda s: None)
    with pytest.raises(ZimRoseError, match="giving up"):
        c.imageinfo(["Rose.jpg"])


def test_client_error_is_not_retried(mockwiki):
    c = WikiClient(mockwiki.api, UA, delay=0, sleep=lambda s: None)
    with pytest.raises(ZimRoseError, match="HTTP 404"):
        c.get(mockwiki.url + "/nothing")
    assert len(mockwiki.requests) == 1


def test_download_resumes(mockwiki, tmp_path):
    c = WikiClient(mockwiki.api, UA, delay=0, sleep=lambda s: None)
    url = mockwiki.url + "/images/Rose.jpg"
    dest = c.download(url, tmp_path / "r")
    n = len(mockwiki.requests)
    c.download(url, dest, expect_size=dest.stat().st_size)
    assert len(mockwiki.requests) == n


def test_truncated_body_is_retried(tmp_path):
    """A body cut off mid-transfer (IncompleteRead) is retried, not fatal."""
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    from zimrose.wiki import WikiClient

    calls = []

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            calls.append(self.path)
            self.send_response(200)
            self.send_header("Content-Length", "100")
            self.end_headers()
            self.wfile.write(b"x" * (40 if len(calls) == 1 else 100))
            self.wfile.flush()
            self.close_connection = True

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{srv.server_address[1]}"
        c = WikiClient(url + "/w/api.php", "T/1 (t@example.org)", delay=0, sleep=lambda s: None)
        dest = c.download(url + "/f.ogg", tmp_path / "f.ogg", expect_size=100)
        assert dest.read_bytes() == b"x" * 100 and len(calls) == 2
    finally:
        srv.shutdown()


# --------------------------------------------------------------------------- resuming downloads

import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from zimrose.wiki import is_cached, part_path, pending_bytes

BODY = bytes(range(256)) * 4  # 1,024 bytes, every offset distinguishable


class FlakyServer:
    """Serves BODY, cutting each answer off after ``cut`` bytes for the first
    ``cuts`` requests. ``ranges`` turns Range support on; ``codes`` answers
    the first requests with those statuses instead."""

    def __init__(self, cut=300, cuts=1, ranges=True, codes=()):
        self.cut, self.cuts, self.ranges, self.codes = cut, cuts, ranges, list(codes)
        self.seen: list[str | None] = []
        srv = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                rng = self.headers.get("Range")
                srv.seen.append(rng)
                if srv.codes:
                    self.send_response(srv.codes.pop(0))
                    self.send_header("Retry-After", "0")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                start = 0
                m = re.fullmatch(r"bytes=(\d+)-", rng or "")
                if srv.ranges and m:
                    start = int(m.group(1))
                    if start >= len(BODY):
                        self.send_response(416)
                        self.send_header("Content-Length", "0")
                        self.end_headers()
                        return
                    self.send_response(206)
                    self.send_header("Content-Range", f"bytes {start}-{len(BODY) - 1}/{len(BODY)}")
                else:
                    self.send_response(200)
                rest = BODY[start:]
                self.send_header("Content-Length", str(len(rest)))
                self.end_headers()
                if srv.cuts > 0:
                    srv.cuts -= 1
                    rest = rest[:srv.cut]
                self.wfile.write(rest)
                self.wfile.flush()
                self.close_connection = True

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def client(self, slept=None, **kw):
        return WikiClient(self.url + "/w/api.php", "T/1 (t@example.org)",
                          sleep=(slept.append if slept is not None else lambda s: None), **kw)


@pytest.fixture
def flaky():
    made = []

    def make(**kw):
        made.append(FlakyServer(**kw))
        return made[-1]

    yield make
    for s in made:
        s.server.shutdown()


def test_cut_off_download_resumes_with_range(flaky, tmp_path):
    s = flaky(cut=300, cuts=2)
    slept = []
    dest = s.client(slept, delay=1.0).download(s.url + "/f.ogg", tmp_path / "f.ogg",
                                              expect_size=len(BODY))
    assert dest.read_bytes() == BODY
    assert s.seen == [None, "bytes=300-", "bytes=600-"]
    assert not part_path(dest).exists()
    assert all(x <= 1.0 for x in slept)  # a cut-off that made progress does not back off


def test_cut_off_without_known_size(flaky, tmp_path):
    """Content-Length alone shows the cut-off when the caller knows no size."""
    s = flaky(cut=100, cuts=1)
    dest = s.client(delay=0).download(s.url + "/f.ogg", tmp_path / "f.ogg")
    assert dest.read_bytes() == BODY and s.seen == [None, "bytes=100-"]


def test_server_without_ranges_starts_over(flaky, tmp_path):
    s = flaky(cut=300, cuts=1, ranges=False)
    dest = s.client(delay=0).download(s.url + "/f.ogg", tmp_path / "f.ogg", expect_size=len(BODY))
    assert dest.read_bytes() == BODY and s.seen == [None, "bytes=300-"]


def test_many_cut_offs_are_not_counted_as_failures(flaky, tmp_path):
    """images.uesp.net cut most files several times: each try that brings
    bytes carries on, however low ``retries`` is."""
    s = flaky(cut=100, cuts=20)
    c = s.client(delay=0, retries=1)
    dest = c.download(s.url + "/f.ogg", tmp_path / "f.ogg", expect_size=len(BODY))
    assert dest.read_bytes() == BODY and len(s.seen) == 11


def test_back_off_starts_afresh_for_each_file(flaky, tmp_path):
    s = flaky(cuts=0, codes=[503, 503, 503])
    slept = []
    c = s.client(slept, delay=1.0)
    c.download(s.url + "/a.ogg", tmp_path / "a.ogg")
    assert max(slept) >= 8          # 2, 4, 8: the first file backed off
    assert c.delay > 1.0            # and left the delay raised
    slept.clear()
    c.download(s.url + "/b.ogg", tmp_path / "b.ogg")
    assert all(x <= 1.0 for x in slept)


def test_stale_part_files_are_dropped(flaky, tmp_path):
    s = flaky(cuts=0)
    dest = tmp_path / "f.ogg"
    part_path(dest).write_bytes(b"\0" * 2000)     # longer than the file: start over
    s.client(delay=0).download(s.url + "/f.ogg", dest, expect_size=len(BODY))
    assert dest.read_bytes() == BODY and s.seen == [None]
    dest.unlink()
    part_path(dest).write_bytes(b"\0" * 2000)     # size unknown: the server says 416
    s.seen.clear()
    s.client(delay=0).download(s.url + "/f.ogg", dest)
    assert dest.read_bytes() == BODY and s.seen == ["bytes=2000-", None]


def test_part_complete_is_kept(flaky, tmp_path):
    s = flaky(cuts=0)
    dest = tmp_path / "f.ogg"
    part_path(dest).write_bytes(BODY)
    s.client(delay=0).download(s.url + "/f.ogg", dest, expect_size=len(BODY))
    assert dest.read_bytes() == BODY and s.seen == []


def test_no_progress_still_gives_up(flaky, tmp_path):
    s = flaky(cuts=0, codes=[503] * 10)
    with pytest.raises(ZimRoseError, match="without progress"):
        s.client(delay=0, retries=2).download(s.url + "/f.ogg", tmp_path / "f.ogg")
    assert len(s.seen) == 3


def test_cache_helpers(tmp_path):
    dest = tmp_path / "f"
    assert not is_cached(dest) and pending_bytes(dest, 1000) == 1000
    part_path(dest).write_bytes(b"x" * 300)
    assert pending_bytes(dest, 1000) == 700
    assert pending_bytes(dest, 200) == 200          # a .part longer than the estimate is not trusted
    part_path(dest).unlink()
    dest.write_bytes(b"x" * 1000)
    assert is_cached(dest) and is_cached(dest, 1000) and not is_cached(dest, 999)
    assert pending_bytes(dest, 1000, 1000) == 0 and pending_bytes(dest, 999, 999) == 999
    assert pending_bytes(tmp_path / "none", None) == 0


def test_cap_downloads():
    from zimrose.wiki import cap_downloads

    items = [("a", 5), ("b", 10), ("c", 3), ("d", 0)]
    assert cap_downloads(items, None) == (["a", "b", "c", "d"], [])
    assert cap_downloads(items, 9) == (["a", "c", "d"], ["b"])   # a later, smaller one fits
    assert cap_downloads(items, 0) == (["d"], ["a", "b", "c"])

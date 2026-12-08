import gzip
import io

import pytest
from libzim.reader import Archive
from PIL import Image

from test_prune import _record, write_warc
from zimrose.brace.main_page import without_query
from zimrose.cli import main
from zimrose.hydrate.warc_images import (decode_payload, gzip_members, split_records,
                                         zim_path_for_url)
from zimrose.inspect.changes import compare
from zimrose.inspect.links import walk
from zimrose.testing import build_zimit_zim
from zimrose.testing.synthzim import ZIMIT_MAIN, ZIMIT_MISSING_IMAGE
from zimrose.zimio import (REPLAY_MARKER, Manifest, main_path, metadata_text, read, strip_marker,
                           zimit_marker)


@pytest.fixture(scope="module")
def zimit_zim(tmp_path_factory):
    return build_zimit_zim(tmp_path_factory.mktemp("zimit") / "zimit.zim")


# --------------------------------------------------------------------------- brace main-page


def test_without_query():
    assert without_query("h/app/?a=1") == "h/app/"
    assert without_query("h/app/%3Fa%3D1") == "h/app/"
    assert without_query("h/app/") == "h/app/"


def test_main_page(zimit_zim, tmp_path, capsys):
    out = tmp_path / "m.zim"
    assert main(["brace", "main-page", str(zimit_zim), str(out)]) == 0
    m = Manifest.load(Manifest.default_path(out))
    new = "www.example.org/app/"
    assert m.added == [new]
    assert sorted(m.redirected) == sorted([ZIMIT_MAIN, "index"])
    assert m.main_path == new
    assert compare(zimit_zim, out, m).ok
    b = Archive(out)
    assert main_path(b) == new
    page = read(b, new).decode()
    assert f'current_url.substring(0, current_url.indexOf("{new}"))' in page
    assert ".length - (" not in page
    assert b.get_entry_by_path(ZIMIT_MAIN).get_redirect_entry().path == new
    assert b.get_entry_by_path("index").get_redirect_entry().path == new

    # nothing to do the second time
    assert main(["brace", "main-page", str(out), str(tmp_path / "m2.zim")]) == 2
    assert "no query string" in capsys.readouterr().err


def test_main_page_refuses_non_zimit(synth_zim, tmp_path, capsys):
    assert main(["brace", "main-page", str(synth_zim), str(tmp_path / "x.zim"),
                 "--new-path", "Home"]) == 2
    assert "prefix expression" in capsys.readouterr().err


# --------------------------------------------------------------------------- hydrate warc-images


def _png(color):
    b = io.BytesIO()
    Image.new("RGB", (8, 8), color).save(b, "PNG")
    return b.getvalue()


def test_zim_path_for_url():
    assert zim_path_for_url("https://www.example.org:8080/a/b.png") == "www.example.org/a/b.png"
    assert zim_path_for_url("http://h.org/x.png?v=2") == "h.org/x.png?v=2"


def test_decode_payload():
    assert decode_payload({"transfer-encoding": "chunked"}, b"3\r\nabc\r\n2\r\nde\r\n0\r\n\r\n") \
        == (b"abcde", "")
    assert decode_payload({"content-length": "9"}, b"abc")[0] is None
    gz = gzip.compress(b"hello")
    assert decode_payload({"content-encoding": "gzip"}, gz) == (b"hello", "")
    assert decode_payload({"content-encoding": "br"}, b"x")[0] is None


def test_lenient_gzip(tmp_path):
    good1, good2 = _record("https://a.org/1"), _record("https://a.org/2")
    damaged = bytearray(gzip.compress(_record("https://a.org/bad")))
    damaged[20:30] = b"\x00" * 10
    p = tmp_path / "d.warc.gz"
    p.write_bytes(gzip.compress(good1) + bytes(damaged) + gzip.compress(good2))
    recs = [r for m in gzip_members(p) for r in split_records(m)]
    uris = [r.split(b"WARC-Target-URI: ")[1].split(b"\r\n")[0] for r in recs]
    assert uris == [b"https://a.org/1", b"https://a.org/2"]


def test_hydrate_warc_images(zimit_zim, tmp_path):
    warcs = tmp_path / "warcs"
    warcs.mkdir()
    missing = _png((200, 10, 10))
    write_warc(warcs / "a.warc.gz", [
        _record("https://" + ZIMIT_MISSING_IMAGE, missing, "image/png"),
        _record("https://www.example.org/app/img/present.png", _png((0, 0, 0)), "image/png"),
        _record("https://www.example.org/app/img/unused.png", _png((0, 0, 255)), "image/png"),
        _record("https://www.example.org/app/page.html", b"<p>not an image</p>"),
    ])
    write_warc(warcs / "b.warc", [_record("https://other.example.net/logo.png?v=1",
                                          _png((9, 9, 9)), "image/png")], gz=False)
    out = tmp_path / "h.zim"
    assert main(["hydrate", "warc-images", str(zimit_zim), str(out), str(warcs)]) == 0
    m = Manifest.load(Manifest.default_path(out))
    assert sorted(m.added) == sorted([ZIMIT_MISSING_IMAGE, "www.example.org/app/img/unused.png",
                                      "other.example.net/logo.png?v=1"])
    notes = m.notes["hydrate_warc_images"]
    assert notes["images_found"] == 4 and notes["already in the ZIM"] == 1
    assert compare(zimit_zim, out, m).ok
    b = Archive(out)
    assert read(b, ZIMIT_MISSING_IMAGE) == missing
    assert b.get_entry_by_path(ZIMIT_MISSING_IMAGE).get_item().mimetype == "image/png"

    # only what a page uses
    out2 = tmp_path / "h2.zim"
    assert main(["hydrate", "warc-images", str(zimit_zim), str(out2), str(warcs),
                 "--referenced-only"]) == 0
    m2 = Manifest.load(Manifest.default_path(out2))
    assert m2.added == [ZIMIT_MISSING_IMAGE]
    assert compare(zimit_zim, out2, m2).ok
    assert not walk(zimit_zim).ok  # the base lacks the image a page uses
    assert walk(out2).ok


def _partial(uri, payload, ctype, rng):
    rec = _record(uri, payload, ctype)
    return rec.replace(b"HTTP/1.1 200 OK", b"HTTP/1.1 206 Partial Content", 1).replace(
        b"Content-Type: " + ctype.encode(),
        b"Content-Type: " + ctype.encode() + b"\r\nContent-Range: " + rng.encode(), 1)


def _fix_length(rec):
    head, _, rest = rec.partition(b"\r\n\r\n")
    body = rest[:-4]
    import re as _re
    return _re.sub(rb"Content-Length: \d+", b"Content-Length: " + str(len(body)).encode(), head, count=1) \
        + b"\r\n\r\n" + body + b"\r\n\r\n"


def test_hydrate_warc_any_type(zimit_zim, tmp_path):
    warcs = tmp_path / "w"
    warcs.mkdir()
    song, clip = b"OggS" + b"1" * 50, b"\x00\x00\x00\x18ftyp" + b"2" * 40
    write_warc(warcs / "a.warc.gz", [
        _record("https://www.example.org/media/song.ogg", song, "audio/ogg"),
        _fix_length(_partial("https://www.example.org/media/clip.mp4", clip, "video/mp4",
                             f"bytes 0-{len(clip) - 1}/{len(clip)}")),
        _fix_length(_partial("https://www.example.org/media/cut.mp4", clip, "video/mp4",
                             f"bytes 0-{len(clip) - 1}/{len(clip) * 3}")),
        _record("https://www.example.org/docs/a.pdf", b"%PDF-1.4 x", "application/pdf"),
        _record("https://www.example.org/app/page2.html", b"<p>a page</p>"),
        _record("https://" + ZIMIT_MISSING_IMAGE, _png((1, 2, 3)), "image/png"),
    ])
    out = tmp_path / "any.zim"
    assert main(["hydrate", "warc", str(zimit_zim), str(out), str(warcs)]) == 0
    m = Manifest.load(Manifest.default_path(out))
    assert sorted(m.added) == sorted(["www.example.org/media/song.ogg", "www.example.org/media/clip.mp4",
                                      "www.example.org/docs/a.pdf", ZIMIT_MISSING_IMAGE])
    n = m.notes["hydrate_warc"]
    assert n["added_by_type"] == {"audio": 1, "video": 1, "application": 1, "image": 1}
    assert n["responses_skipped"] == {"HTTP 206": 1}
    assert read(Archive(out), "www.example.org/media/song.ogg") == song
    assert metadata_text(Archive(out), "Scraper").startswith("zimit (synthetic) + zimrose ")
    assert m.metadata_edited == ["Scraper"]  # no Tags in this ZIM: none added
    assert compare(zimit_zim, out, m).ok

    out2 = tmp_path / "audio.zim"
    assert main(["hydrate", "warc", str(zimit_zim), str(out2), str(warcs), "--mime", "audio/,application/pdf"]) == 0
    assert sorted(Manifest.load(Manifest.default_path(out2)).added) == \
        ["www.example.org/docs/a.pdf", "www.example.org/media/song.ogg"]
    assert main(["hydrate", "warc", str(zimit_zim), str(tmp_path / "x.zim"), str(warcs), "--mime", "audio"]) == 2


# --------------------------------------------------------------------------- warc2zim 2.4 layout

M = REPLAY_MARKER


@pytest.fixture(scope="module")
def zimit24(tmp_path_factory):
    return build_zimit_zim(tmp_path_factory.mktemp("zimit24") / "zimit24.zim", marker=M)


def test_marker_detection(zimit_zim, zimit24, synth_zim):
    assert zimit_marker(Archive(zimit24)) == M
    assert zimit_marker(Archive(zimit_zim)) == ""
    assert zimit_marker(Archive(synth_zim)) == ""
    assert strip_marker(M + "h.org/a") == "h.org/a" and strip_marker("h.org/a") == "h.org/a"
    assert zim_path_for_url("https://h.org/x.png?v=2", M) == "-/h.org/x.png?v=2"


def test_links_resolve_in_24_layout(zimit24):
    r = walk(zimit24)
    assert [u for _p, _k, u in r.unresolved] == ["img/missing.png"]


def test_main_page_24(zimit24, tmp_path):
    out = tmp_path / "m.zim"
    assert main(["brace", "main-page", str(zimit24), str(out)]) == 0
    m = Manifest.load(Manifest.default_path(out))
    new = M + "www.example.org/app/"
    assert m.added == [new] and m.main_path == new
    assert compare(zimit24, out, m).ok
    page = read(Archive(out), new).decode()
    # the prefix still ends after the replay marker
    assert f'current_url.substring(0, current_url.indexOf("{new}") + 2)' in page
    assert "current_url.length - path.length" not in page


def test_prune_entries_host_24(zimit24, tmp_path, capsys):
    out = tmp_path / "p.zim"
    assert main(["prune", "entries", str(zimit24), str(out), "--host", "googletagmanager.com"]) == 0
    m = Manifest.load(Manifest.default_path(out))
    assert sorted(m.removed) == [M + "www.googletagmanager.com/gtag/js?id=G-TEST",
                                 M + "www.googletagmanager.com/gtm.js"]
    assert compare(zimit24, out, m).ok


def test_hydrate_warc_images_24(zimit24, tmp_path):
    warcs = tmp_path / "w.warc.gz"
    write_warc(warcs, [_record("https://" + ZIMIT_MISSING_IMAGE, _png((1, 2, 3)), "image/png")])
    out = tmp_path / "h.zim"
    assert main(["hydrate", "warc-images", str(zimit24), str(out), str(warcs),
                 "--referenced-only"]) == 0
    m = Manifest.load(Manifest.default_path(out))
    assert m.added == [M + ZIMIT_MISSING_IMAGE]
    assert walk(out).ok


def test_grafts_refuse_when_no_page_needs_them(zimit24, tmp_path, capsys):
    assert main(["graft", "widgets", str(zimit24), str(tmp_path / "w.zim")]) == 2
    assert "nothing to graft" in capsys.readouterr().err
    assert not (tmp_path / "w.zim").exists()
    assert main(["graft", "tooltips", str(zimit24), str(tmp_path / "t.zim")]) == 2
    assert "nothing to graft" in capsys.readouterr().err

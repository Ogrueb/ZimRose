import gzip
import io
import json
import shutil
import stat
import sys

import pytest
from libzim.reader import Archive
from PIL import Image

from zimrose.cli import main
from zimrose.inspect.changes import compare
from zimrose.prune.entries import DropRules, read_paths_file
from zimrose.prune.png import is_apng
from zimrose.prune.rules import rules_path
from zimrose.testing import build_zimit_zim
from zimrose.zimio import CopyPass, Manifest, read


@pytest.fixture(scope="module")
def zimit_zim(tmp_path_factory):
    return build_zimit_zim(tmp_path_factory.mktemp("zimit") / "zimit.zim")


# --------------------------------------------------------------------------- png

FAKE_OXIPNG = r'''
import io, sys
from PIL import Image
if "--version" in sys.argv:
    print("oxipng 0.0.0-fake"); sys.exit(0)
data = sys.stdin.buffer.read()
im = Image.open(io.BytesIO(data))
out = io.BytesIO()
im.save(out, "PNG", optimize=True, compress_level=9)
sys.stdout.buffer.write(out.getvalue())
'''


@pytest.fixture
def fake_oxipng(tmp_path):
    """A stand-in for oxipng: Pillow's optimiser behind the same command line."""
    if sys.platform == "win32":
        exe = tmp_path / "oxipng.bat"
        script = tmp_path / "fake_oxipng.py"
        script.write_text(FAKE_OXIPNG)
        exe.write_text(f'@"{sys.executable}" "{script}" %*\n')
    else:
        exe = tmp_path / "oxipng"
        exe.write_text(f"#!{sys.executable}\n{FAKE_OXIPNG}")
        exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
    return str(exe)


def _bloated_png_zim(base, tmp_path):
    out = tmp_path / "png.zim"
    big = io.BytesIO()
    Image.new("RGB", (300, 300), (10, 120, 200)).save(big, "PNG", compress_level=0)
    frames = [Image.new("RGB", (20, 20), c) for c in ((255, 0, 0), (0, 255, 0))]
    apng = io.BytesIO()
    frames[0].save(apng, "PNG", save_all=True, append_images=frames[1:], compress_level=0)
    with CopyPass(base, out) as p:
        p.add("_assets_/flat.png", big.getvalue(), "image/png")
        p.add("_assets_/moving.png", apng.getvalue(), "image/png")
    return out, big.getvalue(), apng.getvalue()


def test_apng_detection():
    frames = [Image.new("RGB", (4, 4), c) for c in ((255, 0, 0), (0, 255, 0))]
    b = io.BytesIO()
    frames[0].save(b, "PNG", save_all=True, append_images=frames[1:])
    assert is_apng(b.getvalue())
    b = io.BytesIO()
    frames[0].save(b, "PNG")
    assert not is_apng(b.getvalue())


def test_prune_png(synth_zim, tmp_path, fake_oxipng):
    base, big, apng = _bloated_png_zim(synth_zim, tmp_path)
    out = tmp_path / "out.zim"
    work = tmp_path / "work"
    assert main(["prune", "png", str(base), str(out), "--oxipng", fake_oxipng,
                 "--work-dir", str(work), "--workers", "2"]) == 0
    m = Manifest.load(Manifest.default_path(out))
    assert "_assets_/flat.png" in m.replaced
    assert "_assets_/moving.png" not in m.replaced
    assert m.notes["prune_png"]["apng_skipped"] == 1
    assert not list(tmp_path.glob("*.part*")), "libzim work files left behind (F17)"
    assert compare(base, out, m).ok
    b = Archive(out)
    new = read(b, "_assets_/flat.png")
    assert len(new) < len(big)
    assert Image.open(io.BytesIO(new)).tobytes() == Image.open(io.BytesIO(big)).tobytes()
    assert read(b, "_assets_/moving.png") == apng

    # resume from the work folder: no oxipng needed for results already there
    out2 = tmp_path / "out2.zim"
    assert main(["prune", "png", str(base), str(out2), "--oxipng", fake_oxipng,
                 "--work-dir", str(work)]) == 0
    m2 = Manifest.load(Manifest.default_path(out2))
    assert m2.notes["prune_png"]["resumed"] == m2.notes["prune_png"]["png_entries"]
    assert read(Archive(out2), "_assets_/flat.png") == new


@pytest.mark.skipif(not shutil.which("oxipng"), reason="oxipng not installed")
def test_prune_png_real_oxipng(synth_zim, tmp_path):
    base, big, _ = _bloated_png_zim(synth_zim, tmp_path)
    out = tmp_path / "out.zim"
    assert main(["prune", "png", str(base), str(out)]) == 0
    new = read(Archive(out), "_assets_/flat.png")
    assert len(new) < len(big)
    assert Image.open(io.BytesIO(new)).convert("RGB").tobytes() == \
        Image.open(io.BytesIO(big)).convert("RGB").tobytes()


def test_prune_png_without_oxipng(synth_zim, tmp_path, capsys):
    assert main(["prune", "png", str(synth_zim), str(tmp_path / "o.zim"),
                 "--oxipng", "no-such-oxipng-here"]) == 2
    assert "oxipng not found" in capsys.readouterr().err


# --------------------------------------------------------------------------- entries


def test_rules():
    r = DropRules(paths={"a"}, patterns=[r"\.map$"], hosts=["googletagmanager.com"],
                  keep=[r"^keep/"])
    assert r.rule_for("a") == "path"
    assert r.rule_for("x/y.js.map") == r"match \.map$"
    assert r.rule_for("www.googletagmanager.com/gtm.js") == "host googletagmanager.com"
    assert r.rule_for("googletagmanager.com/x") == "host googletagmanager.com"
    assert r.rule_for("notgoogletagmanager.com/x") is None
    assert r.rule_for("keep/a.map") is None


def test_paths_file(tmp_path):
    f = tmp_path / "drop.txt"
    f.write_text("# comment\nA_page\n\n  B/c.png  # why\n")
    assert read_paths_file(f) == {"A_page", "B/c.png"}


def test_prune_entries_host(zimit_zim, tmp_path, capsys):
    out = tmp_path / "p.zim"
    assert main(["prune", "entries", str(zimit_zim), "--host", "googletagmanager.com",
                 "--dry-run"]) == 0
    assert "host googletagmanager.com: 2 entries" in capsys.readouterr().err
    assert not out.exists()
    assert main(["prune", "entries", str(zimit_zim), str(out),
                 "--host", "googletagmanager.com"]) == 0
    m = Manifest.load(Manifest.default_path(out))
    assert sorted(m.removed) == ["www.googletagmanager.com/gtag/js?id=G-TEST",
                                 "www.googletagmanager.com/gtm.js"]
    assert compare(zimit_zim, out, m).ok
    b = Archive(out)
    assert not b.has_entry_by_path("www.googletagmanager.com/gtm.js")
    assert b.has_entry_by_path("_zim_static/wombat.js")


def test_prune_entries_redirects_and_main(synth_zim, tmp_path, capsys):
    out = tmp_path / "p.zim"
    report = tmp_path / "r.json"
    assert main(["prune", "entries", str(synth_zim), str(out), "--path", "Rose",
                 "--report", str(report)]) == 0
    m = Manifest.load(Manifest.default_path(out))
    assert sorted(m.removed) == ["Rose", "Roses"]  # the redirect goes with its target
    assert m.added_articles == -2
    assert compare(synth_zim, out, m).ok
    assert json.loads(report.read_text())["drop"]["Roses"] == "redirect to a dropped entry"
    assert main(["prune", "entries", str(synth_zim), str(tmp_path / "q.zim"),
                 "--match", "^Main"]) == 2
    assert "main page" in capsys.readouterr().err
    assert main(["prune", "entries", str(synth_zim), str(tmp_path / "q.zim")]) == 2


# --------------------------------------------------------------------------- warc


def _record(uri, payload=b"x", ctype="text/html"):
    http = (b"HTTP/1.1 200 OK\r\nContent-Type: " + ctype.encode() + b"\r\nContent-Length: "
            + str(len(payload)).encode() + b"\r\n\r\n" + payload)
    head = (f"WARC/1.0\r\nWARC-Type: response\r\nWARC-Target-URI: {uri}\r\n"
            f"WARC-Record-ID: <urn:uuid:{abs(hash(uri)):032x}>\r\nWARC-Date: 2026-12-04T00:00:00Z\r\n"
            f"Content-Type: application/http; msgtype=response\r\n"
            f"Content-Length: {len(http)}\r\n\r\n").encode()
    return head + http + b"\r\n\r\n"


def write_warc(path, records, gz=True):
    if gz:
        with open(path, "wb") as f:
            for r in records:
                f.write(gzip.compress(r))
    else:
        path.write_bytes(b"".join(records))
    return path


def test_prune_warc(tmp_path):
    pytest.importorskip("warcio")
    from warcio.archiveiterator import ArchiveIterator

    src = tmp_path / "in"
    src.mkdir()
    write_warc(src / "a.warc.gz", [_record("https://www.example.org/"),
                                   _record("https://www.googletagmanager.com/gtm.js"),
                                   _record("https://cdn.example.net/ad.js?x=1")])
    out = tmp_path / "out"
    assert main(["prune", "warc", str(src), "--out-dir", str(out),
                 "--host", "googletagmanager.com", "--drop", r"/ad\.js"]) == 0
    with open(out / "a.warc.gz", "rb") as f:
        uris = [r.rec_headers.get_header("WARC-Target-URI") for r in ArchiveIterator(f)]
    assert uris == ["https://www.example.org/"]
    rep = json.loads((out / "prune-warc.json").read_text())
    st = rep["files"][str(src / "a.warc.gz")]
    assert st["kept"] == 1 and st["dropped"]["host googletagmanager.com"]["records"] == 1
    assert main(["prune", "warc", str(src / "a.warc.gz"), "--out-dir", str(src),
                 "--host", "x.org"]) == 2


# --------------------------------------------------------------------------- rules


def test_rules_file(capsys, tmp_path):
    assert main(["prune", "rules"]) == 0
    path = capsys.readouterr().out.strip()
    assert path == str(rules_path()) and path.endswith("thirdparty-block.yaml")
    text = rules_path().read_text(encoding="utf-8")
    assert "blockRules:" in text and "googletagmanager" in text
    assert main(["prune", "rules", "--show"]) == 0
    assert "blockRules:" in capsys.readouterr().out
    assert main(["prune", "rules", "--copy", str(tmp_path / "mine.yaml")]) == 0
    assert (tmp_path / "mine.yaml").read_text(encoding="utf-8") == text

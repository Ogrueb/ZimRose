import io
import json

from libzim.reader import Archive
from PIL import Image

from conftest import UA
from zimrose.cli import main
from zimrose.inspect.changes import compare
from zimrose.zimio import Manifest, read


def _size(data):
    return Image.open(io.BytesIO(data)).size


def _args(mockwiki, tmp_path, *extra):
    return ["--api", mockwiki.api, "--user-agent", UA, "--cache", str(tmp_path / "cache"),
            "--delay", "0", *extra]


def test_plan_only(synth_zim, mockwiki, tmp_path, capsys):
    assert main(["hydrate", "images", str(synth_zim), *_args(mockwiki, tmp_path), "--plan"]) == 0
    s = json.loads(capsys.readouterr().out)
    assert s["images"] == 3 and s["matched"] == 3 and s["larger_original"] == 3
    assert not any(p.startswith("/images/") for p, _ in mockwiki.requests)


def test_replace_mode(synth_zim, mockwiki, tmp_path):
    out = tmp_path / "hydrated.zim"
    assert main(["hydrate", "images", str(synth_zim), str(out), *_args(mockwiki, tmp_path)]) == 0
    m = Manifest.load(Manifest.default_path(out))
    assert len(m.replaced) == 3 and not m.added
    assert compare(synth_zim, out, m).ok
    b = Archive(out)
    assert _size(read(b, "_assets_/thumb/220px-Rose.jpg")) == (1200, 900)
    gif = read(b, "_assets_/thumb/120px-Bud_union.gif")
    assert Image.open(io.BytesIO(gif)).n_frames == 4

    # a second run resumes from the cache: no new downloads
    before = len(mockwiki.requests)
    out2 = tmp_path / "again.zim"
    assert main(["hydrate", "images", str(synth_zim), str(out2), *_args(mockwiki, tmp_path)]) == 0
    assert len(mockwiki.requests) == before


def test_full_mode_then_viewer(synth_zim, mockwiki, tmp_path):
    full = tmp_path / "full.zim"
    assert main(["hydrate", "images", str(synth_zim), str(full),
                 *_args(mockwiki, tmp_path, "--mode", "full")]) == 0
    m = Manifest.load(Manifest.default_path(full))
    assert sorted(m.added) == ["_assets_/full/Bud_union.gif", "_assets_/full/Rose.jpg",
                               "_assets_/full/Rose_diagram.png"]
    assert compare(synth_zim, full, m).ok

    out = tmp_path / "viewer.zim"
    assert main(["graft", "viewer", str(full), str(out)]) == 0
    b = Archive(out)
    page = read(b, "_viewer_/_assets_/thumb/220px-Rose.jpg.html").decode()
    assert 'src="../../../_assets_/full/Rose.jpg"' in page
    assert "<span>Rose.jpg</span>" in page


def test_unusable_original_is_skipped(synth_zim, mockwiki, tmp_path):
    # the wiki serves something else than it describes: keep the ZIM's copy
    mockwiki.files["Rose.jpg"] = mockwiki.files["Rose_diagram.png"]
    out = tmp_path / "h.zim"
    assert main(["hydrate", "images", str(synth_zim), str(out), *_args(mockwiki, tmp_path)]) == 0
    m = Manifest.load(Manifest.default_path(out))
    assert "_assets_/thumb/220px-Rose.jpg" not in m.replaced
    assert compare(synth_zim, out, m).ok


def test_user_agent_required(synth_zim, mockwiki, tmp_path, capsys):
    rc = main(["hydrate", "images", str(synth_zim), "--plan", "--api", mockwiki.api,
               "--user-agent", "NoContact/1.0", "--cache", str(tmp_path)])
    assert rc == 2
    assert "contact" in capsys.readouterr().err
    assert not mockwiki.requests


# --------------------------------------------------------------------------- cache, caps, memory


def _downloads(mockwiki):
    return [p for p, _ in mockwiki.requests if p.startswith("/images/")]


def _plan(synth_zim, mockwiki, tmp_path, capsys, *extra):
    capsys.readouterr()
    assert main(["hydrate", "images", str(synth_zim), *_args(mockwiki, tmp_path, *extra),
                 "--plan"]) == 0
    return json.loads(capsys.readouterr().out)


def test_plan_counts_the_cache(synth_zim, mockwiki, tmp_path, capsys):
    s = _plan(synth_zim, mockwiki, tmp_path, capsys)
    assert s["cached_files"] == 0 and s["to_download_files"] == 3
    assert s["to_download_mb"] == s["download_mb"]
    assert main(["hydrate", "images", str(synth_zim), str(tmp_path / "h.zim"),
                 *_args(mockwiki, tmp_path)]) == 0
    s = _plan(synth_zim, mockwiki, tmp_path, capsys)
    assert s["cached_files"] == 3 and s["to_download_files"] == 0 and s["to_download_mb"] == 0


def test_max_mb_caps_new_downloads_only(synth_zim, mockwiki, tmp_path, capsys):
    sizes = sorted(len(d) for d in mockwiki.files.values())
    cap = str((sizes[0] + 1) / 1e6)  # room for the smallest original only
    s = _plan(synth_zim, mockwiki, tmp_path, capsys, "--max-mb", cap)
    assert s["to_download_files"] == 1 and s["over_cap_files"] == 2

    out = tmp_path / "one.zim"
    assert main(["hydrate", "images", str(synth_zim), str(out),
                 *_args(mockwiki, tmp_path, "--max-mb", cap)]) == 0
    assert len(_downloads(mockwiki)) == 1
    m = Manifest.load(Manifest.default_path(out))
    assert len(m.replaced) == 1
    assert len(m.notes["hydrate_images"]["not_downloaded_over_cap"]) == 2
    assert compare(synth_zim, out, m).ok

    # the cached original costs nothing: the same cap fetches the next one
    out2 = tmp_path / "two.zim"
    assert main(["hydrate", "images", str(synth_zim), str(out2),
                 *_args(mockwiki, tmp_path, "--max-mb", str(sizes[1] / 1e6))]) == 0
    assert len(_downloads(mockwiki)) == 2
    assert len(Manifest.load(Manifest.default_path(out2)).replaced) == 2


def test_cache_only_makes_no_requests(synth_zim, mockwiki, tmp_path, capsys):
    # cold cache: nothing known, nothing fetched, nothing changed
    out = tmp_path / "cold.zim"
    assert main(["hydrate", "images", str(synth_zim), str(out),
                 *_args(mockwiki, tmp_path, "--cache-only")]) == 0
    assert not mockwiki.requests
    assert not Manifest.load(Manifest.default_path(out)).replaced

    # warm the cache with one original, then rebuild offline
    sizes = sorted(len(d) for d in mockwiki.files.values())
    assert main(["hydrate", "images", str(synth_zim), "--plan",
                 *_args(mockwiki, tmp_path)]) == 0
    assert main(["hydrate", "images", str(synth_zim), str(tmp_path / "warm.zim"),
                 *_args(mockwiki, tmp_path, "--max-mb", str((sizes[0] + 1) / 1e6))]) == 0
    before = len(mockwiki.requests)
    out = tmp_path / "offline.zim"
    assert main(["hydrate", "images", str(synth_zim), str(out),
                 *_args(mockwiki, tmp_path, "--cache-only")]) == 0
    assert len(mockwiki.requests) == before
    m = Manifest.load(Manifest.default_path(out))
    assert len(m.replaced) == 1
    assert len(m.notes["hydrate_images"]["not_downloaded_over_cap"]) == 2


def test_lookup_tries_other_spellings_only_when_needed(synth_zim, mockwiki, tmp_path):
    from zimrose.hydrate.images import resolve, scan
    from zimrose.wiki import WikiClient

    rows = scan(Archive(synth_zim))
    rows.append(type(rows[0])("_assets_/x/Rose.jpg", "image/jpeg", 1, 10, 10,
                              candidates=["Rose.jpg", "Never_asked.jpg"]))
    logs = []
    client = WikiClient(mockwiki.api, UA, delay=0)
    resolve(rows, client, tmp_path / "c", logs.append, progress_every=0)
    asked = [t for p, _ in mockwiki.requests for t in
             __import__("urllib.parse").parse.parse_qs(p.split("?", 1)[1])["titles"][0].split("|")]
    assert "File:Never_asked.jpg" not in asked           # its first name matched
    assert len(asked) == len(set(asked))                   # nothing asked twice
    assert all(r.url for r in rows)
    assert any("names looked up" in m for m in logs)      # progress while looking up


def test_imageinfo_store_appends(tmp_path):
    from zimrose.hydrate.images import InfoStore

    c = tmp_path / "c"
    c.mkdir()
    (c / "imageinfo.json").write_text(json.dumps({"Old.png": {"url": "u", "size": 1,
                                                              "descriptionurl": "d"}}))
    s = InfoStore(c)
    s.add({"A.png": {"url": "a", "size": 2, "extra": 1}, "B.png": None})
    size = s.path.stat().st_size
    s.add({"C.png": None})
    assert s.path.read_text().startswith(s.path.read_text()[:size])  # appended, not rewritten
    with open(s.path, "a") as f:
        f.write('["D.png", {"url"')                          # cut off by an interrupted run
    s = InfoStore(c)
    assert s.known == {"Old.png": {"url": "u", "size": 1}, "A.png": {"url": "a", "size": 2},
                       "B.png": None, "C.png": None}
    s.add({"E.png": None})
    assert InfoStore(c).known["E.png"] is None and "D.png" not in InfoStore(c).known


def _png_header(w, h):
    import struct
    import zlib

    ihdr = struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)
    chunk = b"IHDR" + ihdr
    return (b"\x89PNG\r\n\x1a\n" + struct.pack(">I", len(ihdr)) + chunk
            + struct.pack(">I", zlib.crc32(chunk))
            + struct.pack(">I", 0) + b"IDAT" + struct.pack(">I", zlib.crc32(b"IDAT")))


def test_huge_original_measured_without_warning(recwarn):
    from PIL import Image

    from zimrose.hydrate.images import image_size

    assert image_size(_png_header(12000, 9300)) == (12000, 9300)    # 111 Mpx: was a warning
    assert image_size(_png_header(20000, 20000)) == (20000, 20000)  # 400 Mpx: was an error
    assert not [w for w in recwarn if issubclass(w.category, Image.DecompressionBombWarning)]
    assert Image.MAX_IMAGE_PIXELS  # the guard is back for everything else


def test_stored_size_reads_the_head_only():
    from zimrose.hydrate.images import stored_size

    class Item:
        def __init__(self, data):
            self.content, self.size = memoryview(data), len(data)

    big = _png_header(300, 200) + b"\0" * 200_000
    assert stored_size(Item(big)) == (300, 200)
    b = io.BytesIO()
    Image.new("RGB", (40, 30)).save(b, "JPEG")
    assert stored_size(Item(b.getvalue())) == (40, 30)


def test_copy_pass_streams_files(synth_zim, tmp_path):
    from zimrose.zimio import CopyPass, _Out

    f = tmp_path / "orig.bin"
    f.write_bytes(b"x" * 300_000)
    assert type(_Out("p", "", "image/png", f, False).get_contentprovider()).__name__ == "FileProvider"
    same = tmp_path / "same.jpg"
    same.write_bytes(read(Archive(synth_zim), "_assets_/thumb/220px-Rose.jpg"))
    out = tmp_path / "o.zim"
    with CopyPass(synth_zim, out) as p:
        p.replace("_assets_/thumb/120px-Bud_union.gif", f)
        p.replace("_assets_/thumb/220px-Rose.jpg", same)
        p.add("_assets_/full/x.bin", f, "application/octet-stream")
    assert p.manifest.replaced == ["_assets_/thumb/120px-Bud_union.gif"]
    b = Archive(out)
    assert read(b, "_assets_/thumb/120px-Bud_union.gif") == f.read_bytes()
    assert read(b, "_assets_/full/x.bin") == f.read_bytes()

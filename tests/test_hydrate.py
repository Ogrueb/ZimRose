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

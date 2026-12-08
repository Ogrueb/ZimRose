import contextlib
import json

import pytest
from libzim.reader import Archive

from zimrose import zimio
from zimrose.inspect.changes import compare
from zimrose.zimio import (CopyPass, Manifest, ZimRoseError, copy, front_paths, read,
                           relative_href, resolve_href)


def test_identity_copy_verifies(synth_zim, tmp_path):
    out = tmp_path / "copy.zim"
    m = copy(synth_zim, out)
    assert not m.listed() and not m.metadata_edited and m.added_articles == 0
    assert Manifest.default_path(out).exists()
    r = compare(synth_zim, out, m)
    assert r.ok, r.failures
    a, b = Archive(synth_zim), Archive(out)
    assert front_paths(a) == front_paths(b)
    assert b.get_illustrations_info()
    assert b.has_fulltext_index


def test_changes_are_declared(synth_zim, tmp_path):
    out = tmp_path / "changed.zim"
    with CopyPass(synth_zim, out) as p:
        p.replace("Pruning", "<html><body>new</body></html>")
        p.add("Budding", "<html><body>budding</body></html>", "text/html", "Budding", front=True)
        p.add_redirect("Graft", "Grafting", "Graft", front=True)
        p.remove("Roses")
        p.set_metadata("Title", "Rose Wiki")
        p.set_metadata("Flavour", "maxi")

        @p.transform
        def upper(e):
            if e.path == "Grafting":
                return e.content.replace(b"Grafting joins", b"GRAFTING joins")
            return None
    m = p.manifest
    assert m.replaced == ["Pruning", "Grafting"] or set(m.replaced) == {"Pruning", "Grafting"}
    assert set(m.added) == {"Budding", "Graft"}
    assert m.removed == ["Roses"]
    assert set(m.metadata_edited) == {"Title", "Flavour"}
    assert m.added_articles == 1  # +Budding +Graft -Roses
    assert compare(synth_zim, out, m).ok
    b = Archive(out)
    assert read(b, "Graft").startswith(b"<!DOCTYPE html>")
    assert b"GRAFTING" in read(b, "Grafting")


def test_undeclared_change_fails(synth_zim, tmp_path):
    out = tmp_path / "sneaky.zim"
    with CopyPass(synth_zim, out) as p:
        p.replace("Pruning", "<p>changed</p>")
    m = Manifest.load(Manifest.default_path(out))
    m.replaced = []
    r = compare(synth_zim, out, m)
    assert not r.ok
    assert any("changed Pruning" in f for f in r.failures)


def test_base_is_only_read(synth_zim, tmp_path):
    with pytest.raises(ZimRoseError):
        CopyPass(synth_zim, synth_zim)
    out = tmp_path / "x.zim"
    out.write_bytes(b"")
    with pytest.raises(ZimRoseError):
        CopyPass(synth_zim, out)


def test_redirect_to_removed_entry_refused(synth_zim, tmp_path):
    p = CopyPass(synth_zim, tmp_path / "bad.zim")
    p.remove("Rose")
    with pytest.raises(ZimRoseError, match="redirect Roses"):
        p.run()
    assert not (tmp_path / "bad.zim").exists()
    assert not (tmp_path / "bad.zim.part").exists()


def test_main_path_move(synth_zim, tmp_path):
    out = tmp_path / "main.zim"
    with CopyPass(synth_zim, out) as p:
        p.set_main_path("Rose")
    assert p.manifest.main_path == "Rose"
    assert compare(synth_zim, out, p.manifest).ok
    m = Manifest.load(Manifest.default_path(out))
    m.main_path = None
    assert not compare(synth_zim, out, m).ok


def test_manifest_reads_older_format(tmp_path):
    f = tmp_path / "old.json"
    f.write_text(json.dumps({"base": "a", "out": "b", "added": ["x"], "replaced": [],
                             "removed": [], "redirected": [], "metadata_edited": [],
                             "copied": {"items": 3}}))
    m = Manifest.load(f)
    assert m.added == ["x"] and m.notes["copied"] == {"items": 3}


def test_windows_guard(monkeypatch):
    from zimrose import zimio

    monkeypatch.setattr(zimio.sys, "platform", "win32")
    monkeypatch.delenv("ZIMROSE_ALLOW_LARGE_WINDOWS_WRITE", raising=False)
    zimio.check_windows_write(2**30)
    with pytest.raises(ZimRoseError, match="Docker"):
        zimio.check_windows_write(2**31 + 1)
    monkeypatch.setenv("ZIMROSE_ALLOW_LARGE_WINDOWS_WRITE", "1")
    zimio.check_windows_write(2**31 + 1)


@pytest.mark.parametrize("page,href,want", [
    ("Rose", "./_assets_/a/B.png", "_assets_/a/B.png"),
    ("Rose", "_assets_/a/B%252C.png", "_assets_/a/B%2C.png"),
    ("a/b/Page", "../c", "a/c"),
    ("Rose", "Grafting#Section", "Grafting"),
    ("Rose", "https://x.org/y", None),
    ("Rose", "//x.org/y", None),
    ("Rose", "#top", None),
    ("Rose", "/abs", "/abs"),
])
def test_resolve_href(page, href, want):
    assert resolve_href(page, href) == want


def test_relative_href_round_trip():
    page, target = "_viewer_/_assets_/h/A%2C.jpg.html", "_assets_/h/A%2C.jpg"
    href = relative_href(page, target)
    assert href == "../../../_assets_/h/A%252C.jpg"
    assert resolve_href(page, href) == target


# -- libzim work files (F17: left behind by native Windows runs)

def _plant_leftovers(target):
    for p in zimio.creator_leftovers(target):
        if p.name.endswith(".idx.tmp"):
            p.mkdir(exist_ok=True)  # Windows libzim may have left it already
            (p / "postlist.glass").write_bytes(b"x")
    return zimio.creator_leftovers(target)


def _only_outputs(folder, out):
    assert sorted(p.name for p in folder.iterdir()) == sorted(
        [out.name, Manifest.default_path(out).name])


def test_stale_index_folders_from_earlier_run_removed(synth_zim, tmp_path):
    folder = tmp_path / "o"
    folder.mkdir()
    out = folder / "copy.zim"
    _plant_leftovers(folder / "copy.zim.part")
    copy(synth_zim, out)
    _only_outputs(folder, out)
    assert Archive(out).has_fulltext_index


def test_index_folders_libzim_could_not_remove(synth_zim, tmp_path, monkeypatch):
    # On Windows libzim's own removal of its Xapian folders can fail and is
    # ignored; stand in for that by planting them as the write finishes.
    folder = tmp_path / "o"
    folder.mkdir()
    out = folder / "copy.zim"
    real = zimio._quiet_stdout
    planted = []

    @contextlib.contextmanager
    def finishing():
        with real():
            yield
        if not planted:
            planted.extend(_plant_leftovers(folder / "copy.zim.part"))

    monkeypatch.setattr(zimio, "_quiet_stdout", finishing)
    copy(synth_zim, out)
    assert planted and any(p.name.endswith("_title.idx.tmp") for p in planted)
    _only_outputs(folder, out)


def test_failed_write_removes_index_folders(synth_zim, tmp_path, monkeypatch):
    folder = tmp_path / "o"
    folder.mkdir()
    real = zimio._quiet_stdout

    @contextlib.contextmanager
    def finishing():
        with real():
            yield
        _plant_leftovers(folder / "bad.zim.part")

    monkeypatch.setattr(zimio, "_quiet_stdout", finishing)
    p = CopyPass(synth_zim, folder / "bad.zim")
    p.remove("Rose")
    with pytest.raises(ZimRoseError, match="redirect Roses"):
        p.run()
    assert list(folder.iterdir()) == []


def test_leftover_removal_retries_locked_folder(tmp_path, monkeypatch):
    target = tmp_path / "x.zim.part"
    _plant_leftovers(target)
    real, calls = zimio.shutil.rmtree, []

    def locked_once(path, *a, **kw):
        calls.append(path)
        if calls.count(path) == 1:
            raise PermissionError(32, "being used by another process", str(path))
        return real(path, *a, **kw)

    monkeypatch.setattr(zimio.shutil, "rmtree", locked_once)
    assert zimio.remove_creator_leftovers(target, delay=0) == []
    assert list(tmp_path.iterdir()) == []
    assert len(calls) == 4  # two folders, each tried twice


def test_leftover_still_locked_is_reported(synth_zim, tmp_path, monkeypatch, capsys):
    folder = tmp_path / "o"
    folder.mkdir()
    out = folder / "copy.zim"
    real = zimio._quiet_stdout

    @contextlib.contextmanager
    def finishing():
        with real():
            yield
        _plant_leftovers(folder / "copy.zim.part")

    monkeypatch.setattr(zimio, "_quiet_stdout", finishing)

    def always_locked(path, *a, **kw):
        raise PermissionError(32, "being used by another process", str(path))

    monkeypatch.setattr(zimio.shutil, "rmtree", always_locked)
    monkeypatch.setattr(zimio.time, "sleep", lambda s: None)
    copy(synth_zim, out)  # the ZIM itself is still written
    assert Archive(out).has_fulltext_index
    err = capsys.readouterr().err
    assert "could not remove libzim work files" in err
    assert "copy.zim.part_fulltext.idx.tmp" in err

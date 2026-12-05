import json

import pytest
from libzim.reader import Archive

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

import hashlib

import pytest
from libzim.reader import Archive

from zimrose.testing import SynthSpec, build_synthetic_zim
from zimrose.testing.synthzim import ARTICLES, IMAGES


def _html(z, path):
    return bytes(z.get_entry_by_path(path).get_item().content).decode()


def test_archive_is_valid(synth_zim):
    z = Archive(synth_zim)
    assert z.check()
    assert z.has_new_namespace_scheme
    assert z.main_entry.get_item().path == "Main_Page"


def test_counts(synth_zim):
    z = Archive(synth_zim)
    assert z.article_count == len(ARTICLES) + 1  # plus the redirect
    assert z.media_count == len(IMAGES)


def test_redirect(synth_zim):
    e = Archive(synth_zim).get_entry_by_path("Roses")
    assert e.is_redirect
    assert e.get_redirect_entry().path == "Rose"


def test_metadata_and_illustration(synth_zim):
    z = Archive(synth_zim)
    for key in ("Name", "Title", "Creator", "Publisher", "Date", "Description",
                "Language", "Source", "Tags", "Scraper"):
        assert key in z.metadata_keys
    assert z.get_metadata("Publisher") == b"openZIM"
    assert z.get_illustrations_info(48, 48, 1.0)


def test_internal_references_resolve_when_clean(synth_zim):
    z = Archive(synth_zim)
    for path in ARTICLES:
        html = _html(z, path)
        assert "This article is issued from" in html
        for ref in ("_mw_/style.css", "_mw_/script.js"):
            assert z.has_entry_by_path(ref)
    for name, (_full, tw) in IMAGES.items():
        assert z.has_entry_by_path(f"_assets_/thumb/{tw}px-{name}")
    assert "localhost" not in "".join(_html(z, p) for p in ARTICLES)
    assert "Budding" not in _html(z, "Grafting")


def test_gif_is_animated(synth_zim):
    from PIL import Image
    import io
    z = Archive(synth_zim)
    gif = bytes(z.get_entry_by_path("_assets_/thumb/120px-Bud_union.gif").get_item().content)
    assert Image.open(io.BytesIO(gif)).n_frames == 4


def test_faults(faulty_zim):
    z = Archive(faulty_zim)
    assert 'href="Budding"' in _html(z, "Grafting")
    assert not z.has_entry_by_path("Budding")
    assert "localhost:8080" in _html(z, "Pruning")


def test_unknown_fault_rejected():
    with pytest.raises(ValueError):
        SynthSpec(faults=("nope",))


def test_content_is_deterministic(tmp_path):
    a = Archive(build_synthetic_zim(tmp_path / "a.zim"))
    b = Archive(build_synthetic_zim(tmp_path / "b.zim"))
    for path in [*ARTICLES, "_assets_/thumb/220px-Rose.jpg"]:
        ha = hashlib.sha256(bytes(a.get_entry_by_path(path).get_item().content)).digest()
        hb = hashlib.sha256(bytes(b.get_entry_by_path(path).get_item().content)).digest()
        assert ha == hb, path

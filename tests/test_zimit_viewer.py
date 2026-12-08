"""The full-size viewer and hydrate images on zimit captures, and the
metadata hydrate commands record."""

import io

import pytest
from libzim.reader import Archive
from PIL import Image

from conftest import UA
from zimrose import __version__
from zimrose.cli import join_dash_values, main
from zimrose.graft.viewer import ViewerOptions, graft_viewer
from zimrose.inspect.changes import compare
from zimrose.testing import SynthSpec, build_synthetic_zim, build_zimit_wiki_zim
from zimrose.testing.synthzim import ZIMIT_CDN, ZIMIT_WIKI, zimit_wiki_images
from zimrose.zimio import (Manifest, image_scope, is_zimit, metadata_text, open_archive, read,
                           relative_href, scraper_with_zimrose, tag_yes)

TAGS = "_ftindex:yes;_pictures:no;_videos:no;_category:other"


@pytest.fixture(scope="module", params=["-/", ""], ids=["warc2zim2.4", "warc2zim2.0"])
def zw(request, tmp_path_factory):
    m = request.param
    return m, build_zimit_wiki_zim(tmp_path_factory.mktemp("zw") / "zw.zim", m, tags=TAGS)


# --------------------------------------------------------------------------- metadata helpers


def test_tag_yes():
    assert tag_yes(TAGS, "videos") == "_ftindex:yes;_pictures:no;_videos:yes;_category:other"
    assert tag_yes("_ftindex:yes", "videos") == "_ftindex:yes"  # absent already means yes
    assert tag_yes("_videos:yes", "videos") == "_videos:yes"


def test_scraper_with_zimrose():
    me = f"zimrose {__version__}"
    assert scraper_with_zimrose("mwoffliner 1.14.0") == f"mwoffliner 1.14.0 + {me}"
    assert scraper_with_zimrose("warc2zim 2.4.0 + zimit 3.2.0") == f"warc2zim 2.4.0 + zimit 3.2.0 + {me}"
    assert scraper_with_zimrose("mwoffliner 1.14.0 + zimrose 0.3.0") == f"mwoffliner 1.14.0 + {me}"
    assert scraper_with_zimrose(me) == me
    assert scraper_with_zimrose("") == me


def test_scope(zw, synth_zim):
    m, path = zw
    a = open_archive(path)
    assert is_zimit(a) and image_scope(a) == (m, r"^_")
    s = open_archive(synth_zim)
    assert not is_zimit(s) and image_scope(s) == ("_assets_/", None)


def test_join_dash_values():
    assert join_dash_values(["graft", "viewer", "a", "b", "--prefix", "-/h/"]) == \
        ["graft", "viewer", "a", "b", "--prefix=-/h/"]
    assert join_dash_values(["--prefix=-/h/", "--x", "-v"]) == ["--prefix=-/h/", "--x", "-v"]


# --------------------------------------------------------------------------- graft viewer


def test_viewer_on_zimit_by_default(zw, tmp_path):
    m, base = zw
    out = tmp_path / "v.zim"
    assert main(["graft", "viewer", str(base), str(out)]) == 0
    man = Manifest.load(Manifest.default_path(out))
    imgs = zimit_wiki_images(m)
    n = man.notes["graft_viewer"]
    assert n["viewer_pages"] == 3                  # both hosts; not the _zim_static/ logo
    assert n["links_repointed"] == 1               # the File: link
    assert sorted(man.added) == sorted("_viewer_/" + p + ".html" for p in imgs.values())
    assert compare(base, out, man).ok

    b = Archive(out)
    page = m + ZIMIT_WIKI + "/wiki/Rose"
    rose = read(b, page).decode()
    for p in imgs.values():
        assert f'href="{relative_href(page, "_viewer_/" + p + ".html")}"' in rose
    assert "File:Rose.jpg" not in rose
    assert "_zim_static/logo.png.html" not in rose
    # the viewer page reaches the image it shows
    vp = "_viewer_/" + imgs["Rose_diagram.png"] + ".html"
    viewer = read(b, vp).decode()
    assert f'src="{relative_href(vp, imgs["Rose_diagram.png"])}"' in viewer
    assert "<title>Rose diagram.png</title>" in viewer
    assert "<title>Rose.jpg</title>" in read(b, "_viewer_/" + imgs["Rose.jpg"] + ".html").decode()


def test_viewer_prefix_without_equals(zw, tmp_path):
    m, base = zw
    out = tmp_path / "one.zim"
    # with the -/ marker the value starts with "-", which argparse alone would refuse
    assert main(["graft", "viewer", str(base), str(out), "--prefix", m + ZIMIT_CDN + "/"]) == 0
    man = Manifest.load(Manifest.default_path(out))
    assert man.added == ["_viewer_/" + zimit_wiki_images(m)["Rose_diagram.png"] + ".html"]


def test_viewer_several_prefixes(zw, tmp_path):
    m, base = zw
    out = tmp_path / "two.zim"
    man = graft_viewer(base, out, log=lambda s: None,
                       options=ViewerOptions(prefix=(m + ZIMIT_CDN + "/",
                                                     m + ZIMIT_WIKI + "/images/thumb/")))
    assert man.notes["graft_viewer"]["viewer_pages"] == 2


def test_mwoffliner_viewer_unchanged(synth_zim, tmp_path):
    man = graft_viewer(synth_zim, tmp_path / "v.zim", log=lambda s: None)
    assert man.notes["graft_viewer"]["viewer_pages"] == 3


# --------------------------------------------------------------------------- hydrate images


def _args(mockwiki, tmp_path, *extra):
    return ["--api", mockwiki.api, "--user-agent", UA, "--cache", str(tmp_path / "cache"),
            "--delay", "0", *extra]


def test_hydrate_images_plan_on_zimit(zw, mockwiki, tmp_path, capsys):
    import json

    _, base = zw
    assert main(["hydrate", "images", str(base), *_args(mockwiki, tmp_path), "--plan"]) == 0
    s = json.loads(capsys.readouterr().out)
    assert s["images"] == 3 and s["matched"] == 3 and s["larger_original"] == 3


def test_hydrate_full_then_viewer_on_zimit(zw, mockwiki, tmp_path):
    m, base = zw
    full = tmp_path / "full.zim"
    assert main(["hydrate", "images", str(base), str(full),
                 *_args(mockwiki, tmp_path, "--mode", "full")]) == 0
    man = Manifest.load(Manifest.default_path(full))
    assert sorted(man.added) == ["_assets_/full/Bud_union.gif", "_assets_/full/Rose.jpg",
                                 "_assets_/full/Rose_diagram.png"]
    assert sorted(man.metadata_edited) == ["Scraper", "Tags"]
    a = open_archive(full)
    assert metadata_text(a, "Scraper") == f"warc2zim 2.4.0 + zimit 3.2.0 + zimrose {__version__}"
    assert metadata_text(a, "Tags") == TAGS.replace("_pictures:no", "_pictures:yes")
    assert compare(base, full, man).ok

    out = tmp_path / "viewer.zim"
    assert main(["graft", "viewer", str(full), str(out)]) == 0
    vman = Manifest.load(Manifest.default_path(out))
    assert vman.notes["graft_viewer"]["using_full_original"] == 3
    assert not any(p.startswith("_viewer_/_assets_/") for p in vman.added)
    b = Archive(out)
    for name, p in zimit_wiki_images(m).items():
        vp = "_viewer_/" + p + ".html"
        assert f'src="{relative_href(vp, "_assets_/full/" + name)}"' in read(b, vp).decode()
    big = read(b, "_assets_/full/Rose.jpg")
    assert Image.open(io.BytesIO(big)).size == (1200, 900)

    # a second hydrate run does not take the originals for thumbnails
    again = tmp_path / "again.zim"
    assert main(["hydrate", "images", str(out), str(again),
                 *_args(mockwiki, tmp_path, "--mode", "full")]) == 0
    assert not Manifest.load(Manifest.default_path(again)).added


def test_hydrate_replace_on_zimit(zw, mockwiki, tmp_path):
    m, base = zw
    out = tmp_path / "r.zim"
    assert main(["hydrate", "images", str(base), str(out), *_args(mockwiki, tmp_path)]) == 0
    man = Manifest.load(Manifest.default_path(out))
    assert sorted(man.replaced) == sorted(zimit_wiki_images(m).values())
    assert compare(base, out, man).ok


def test_hydrate_images_sets_pictures_tag(mockwiki, tmp_path):
    base = build_synthetic_zim(tmp_path / "s.zim", SynthSpec(extra_metadata={
        "Tags": "_pictures:no;_videos:no", "Scraper": "mwoffliner 1.14.0"}))
    out = tmp_path / "h.zim"
    assert main(["hydrate", "images", str(base), str(out), *_args(mockwiki, tmp_path)]) == 0
    man = Manifest.load(Manifest.default_path(out))
    a = open_archive(out)
    assert metadata_text(a, "Tags") == "_pictures:yes;_videos:no"
    assert metadata_text(a, "Scraper") == f"mwoffliner 1.14.0 + zimrose {__version__}"
    assert sorted(man.metadata_edited) == ["Scraper", "Tags"]
    assert compare(base, out, man).ok

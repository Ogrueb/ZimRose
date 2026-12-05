from libzim.reader import Archive

from zimrose.graft.viewer import VIEWER, ViewerOptions, graft_viewer, render_viewer, rewrite_page
from zimrose.inspect.changes import compare
from zimrose.inspect.links import walk
from zimrose.zimio import read


def test_template_matches_previous_viewer():
    page = VIEWER.format(name="N", img="I")
    assert 'id="inv"' in page and "; wv\\)" in page
    assert "prefers-color-scheme: dark" in page
    assert render_viewer('a "b" <c>', "x.png").count("&quot;b&quot;") == 3


def test_graft_on_synthetic(synth_zim, tmp_path):
    out = tmp_path / "v.zim"
    m = graft_viewer(synth_zim, out, log=lambda s: None)
    assert m.notes["graft_viewer"]["viewer_pages"] == 3
    assert m.notes["graft_viewer"]["links_repointed"] == 4  # File: links in the pages
    assert compare(synth_zim, out, m).ok
    assert walk(out).ok
    b = Archive(out)
    rose = read(b, "Rose").decode()
    assert 'href="_viewer_/_assets_/thumb/220px-Rose.jpg.html"' in rose
    assert "wiki.example.org/wiki/File:" not in rose

    # running again refreshes, links nothing twice
    out2 = tmp_path / "v2.zim"
    m2 = graft_viewer(out, out2, log=lambda s: None)
    assert m2.notes["graft_viewer"]["pages_rewritten"] == 0
    assert not m2.added
    assert compare(out, out2, m2).ok
    assert read(Archive(out2), "Rose") == read(b, "Rose")


OPTS = ViewerOptions()


def _lookup(asset, attrs):
    return "_viewer_/" + asset + ".html"


def test_wrap_bare_image():
    html = '<p><span><img src="./_assets_/h/A.png" width="20"></span></p>'
    new, w, r = rewrite_page("Page", html, OPTS, _lookup)
    assert (w, r) == (1, 0)
    assert '<a class="zimrose-viewer" href="_viewer_/_assets_/h/A.png.html"><img' in new


def test_other_links_kept():
    html = '<a href="Other_page"><img src="./_assets_/h/A.png"></a>'
    assert rewrite_page("Page", html, OPTS, _lookup)[0] == html


def test_skip_class_and_scripts():
    o = ViewerOptions(skip_classes=("popup",))
    html = ('<span class="x popup"><span><img src="./_assets_/h/A.png"></span></span>'
            '<script>var s = "<img src=./_assets_/h/B.png>";</script>'
            '<img src="./_assets_/h/C.png">')
    new, w, _ = rewrite_page("Page", html, o, _lookup)
    assert w == 1 and "C.png.html" in new and "A.png.html" not in new and "B.png.html" not in new


def test_min_display_width(synth_zim, tmp_path):
    out = tmp_path / "v.zim"
    m = graft_viewer(synth_zim, out, options=ViewerOptions(min_display_width=150),
                     log=lambda s: None)
    assert m.notes["graft_viewer"]["viewer_pages"] == 2  # the 120 px GIF is left alone

from libzim.reader import Archive

from zimrose.cli import main
from zimrose.graft._inject import Asset, inject
from zimrose.graft.tooltips import TOOLTIP_CSS, TOOLTIP_JS, scan, titled_elements
from zimrose.graft.widgets import WIDGETS_JS
from zimrose.inspect.changes import compare
from zimrose.inspect.links import walk
from zimrose.zimio import Manifest, read


def test_inject_places_tags_once():
    js = Asset("_res_/x.js", b"", "text/javascript", "body", defer=True)
    css = Asset("_res_/x.css", b"", "text/css", "head")
    page = "<html><head><title>t</title></head><body><p>x</p></body></html>"
    out = inject("a/b", page, [css, js])
    assert '<link rel="stylesheet" type="text/css" href="../_res_/x.css"></head>' in out
    assert '<script src="../_res_/x.js" defer></script></body>' in out
    assert inject("a/b", out, [css, js]) == out
    assert inject("a/b", "<p>no structure</p>", [js]) is None


def test_widgets(synth_zim, tmp_path):
    out = tmp_path / "w.zim"
    assert main(["graft", "widgets", str(synth_zim), str(out)]) == 0
    m = Manifest.load(Manifest.default_path(out))
    assert m.added == ["_res_/offline-widgets.js"]
    # Rose has a sortable table, Pruning a collapsible; the others have no widget
    assert sorted(m.replaced) == ["Pruning", "Rose"]
    assert m.notes["graft_widgets"]["pages_skipped"] == 2
    assert compare(synth_zim, out, m).ok
    assert walk(out).ok
    b = Archive(out)
    assert read(b, "_res_/offline-widgets.js") == WIDGETS_JS
    assert '<script src="_res_/offline-widgets.js" defer></script></body>' in read(b, "Rose").decode()

    # again: nothing changes
    out2 = tmp_path / "w2.zim"
    assert main(["graft", "widgets", str(out), str(out2)]) == 0
    m2 = Manifest.load(Manifest.default_path(out2))
    assert not m2.added and not m2.replaced
    assert compare(out, out2, m2).ok


def test_widgets_refuses_mediawiki_modules(tmp_path, capsys):
    from zimrose.zimio import CopyPass
    from zimrose.testing import build_synthetic_zim

    base = build_synthetic_zim(tmp_path / "s.zim")
    mw = tmp_path / "mw.zim"
    with CopyPass(base, mw) as p:
        p.add("_mw_/jquery.tablesorter.js", b"/* */", "text/javascript")
    assert main(["graft", "widgets", str(mw), str(tmp_path / "o.zim")]) == 2
    assert "--force" in capsys.readouterr().err
    assert main(["graft", "widgets", str(mw), str(tmp_path / "o.zim"), "--force"]) == 0


def test_titled_elements():
    t = ('<html><head><title>x</title></head><body><a title="link">a</a><img title="i">'
         '<span title="Shown">s</span><td title=\'  \'>e</td><abbr title="Also">A</abbr></body>')
    assert titled_elements(t) == [("span", "Shown"), ("abbr", "Also")]


def test_tooltips(synth_zim, tmp_path, capsys):
    assert main(["graft", "tooltips", str(synth_zim), "--scan"]) == 0
    assert '"elements": 1' in capsys.readouterr().out
    assert scan(synth_zim)["pages"] == 1

    out = tmp_path / "t.zim"
    assert main(["graft", "tooltips", str(synth_zim), str(out)]) == 0
    m = Manifest.load(Manifest.default_path(out))
    assert sorted(m.added) == ["_res_/title-tooltip.css", "_res_/title-tooltip.js"]
    assert m.replaced == ["Rose"]
    assert compare(synth_zim, out, m).ok
    b = Archive(out)
    rose = read(b, "Rose").decode()
    assert 'href="_res_/title-tooltip.css"></head>' in rose
    assert '<script src="_res_/title-tooltip.js"></script></body>' in rose
    assert read(b, "_res_/title-tooltip.js") == TOOLTIP_JS
    assert read(b, "_res_/title-tooltip.css") == TOOLTIP_CSS

    # a theme of one's own refreshes the style sheet, and pages are not tagged twice
    css = tmp_path / "theme.css"
    css.write_text("#title-tooltip{color:red}")
    out2 = tmp_path / "t2.zim"
    assert main(["graft", "tooltips", str(out), str(out2), "--css", str(css)]) == 0
    m2 = Manifest.load(Manifest.default_path(out2))
    assert m2.replaced == ["_res_/title-tooltip.css"] and not m2.added
    assert compare(out, out2, m2).ok

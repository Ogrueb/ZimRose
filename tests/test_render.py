"""zimrose inspect render: page choice and report logic always; the browser run when
Playwright and a Chromium are available (CI installs them on one job)."""

import json
import os
import urllib.request

import pytest

from zimrose.cli import main
from zimrose.inspect.render import (RenderReport, ZimServer, html_pages, spread,
                                    widget_findings)
from zimrose.testing import build_zimit_zim
from zimrose.testing.synthzim import ZIMIT_MAIN


def test_spread():
    xs = list(range(10))
    assert spread(xs, 0) == xs and spread(xs, 20) == xs
    assert spread(xs, 1) == [0]
    assert spread(xs, 3) == [0, 4, 9] or spread(xs, 3) == [0, 5, 9]
    assert len(spread(xs, 4)) == 4


def test_html_pages(synth_zim):
    pages, widgets = html_pages(synth_zim)
    assert "Rose" in pages and widgets <= set(pages) and widgets
    assert set(html_pages(synth_zim, all_html=True)[0]) >= set(pages)


def test_zim_server(synth_zim, tmp_path):
    zimit = build_zimit_zim(tmp_path / "z.zim", marker="-/")
    for zim in (synth_zim, zimit):
        s = ZimServer(zim)
        try:
            with urllib.request.urlopen(s.base) as r:          # / goes to the main page
                assert r.status == 200 and b"<html" in r.read().lower()
            with pytest.raises(urllib.error.HTTPError) as e:
                urllib.request.urlopen(s.base + "no/such/entry")
            assert e.value.code == 404
        finally:
            s.close()
    s = ZimServer(zimit)
    try:   # a query-string path, requested with a real query and percent-encoded
        q = "-/" + ZIMIT_MAIN
        for url in (s.base + q, s.base + q.replace("?", "%3F")):
            with urllib.request.urlopen(url) as r:
                assert r.status == 200
    finally:
        s.close()


def test_widget_findings():
    rep = RenderReport()
    good = {"collapsible": [{"toggle": True, "expectCollapsed": True, "startHidden": True,
                             "afterClickShown": True, "backHidden": True},
                            {"toggle": False, "expectCollapsed": False}],
            "tabs": [{"tabs": 2, "startOk": True, "each": [True, True]}],
            "sortable": [{"enabled": True, "asc": True, "desc": True, "sameRows": True},
                         {"enabled": False}]}
    assert widget_findings(good, rep) == []
    assert rep.widgets["collapsibles"] == 2 and rep.widgets["collapsibles_driven"] == 1
    assert rep.widgets["sortables_driven"] == 1 and rep.widgets["tabsets"] == 1
    bad = {"collapsible": [{"toggle": True, "expectCollapsed": True, "startHidden": False,
                            "afterClickShown": False, "backHidden": False}],
           "tabs": [{"tabs": 2, "startOk": True, "each": [True, False]}],
           "sortable": [{"enabled": True, "asc": False, "desc": True, "sameRows": True}]}
    msgs = widget_findings(bad, RenderReport())
    assert len(msgs) == 3 and "starts shown" in msgs[0]
    assert widget_findings({"timedOut": True}, RenderReport()) == ["widget check timed out"]


# --------------------------------------------------------------------------- in a browser


def _chromium_ok():
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return False
    try:
        with sync_playwright() as p:
            exe = os.environ.get("ZIMROSE_CHROMIUM")
            b = p.chromium.launch(executable_path=exe) if exe else p.chromium.launch()
            b.close()
        return True
    except Exception:
        return False


browser = pytest.mark.skipif(not _chromium_ok(), reason="Playwright with a Chromium not available")


@browser
def test_render_with_widgets(synth_zim, tmp_path, capsys):
    w = tmp_path / "w.zim"
    assert main(["graft", "widgets", str(synth_zim), str(w)]) == 0
    out = tmp_path / "r.json"
    assert main(["inspect", "render", str(w), "--out", str(out), "--shots", str(tmp_path / "s"),
                 "--shot", "Rose"]) == 0
    r = json.loads(out.read_text())
    assert r["ok"] and r["pages"] >= 3
    assert r["widgets"]["collapsibles_driven"] >= 1 and r["widgets"]["sortables_driven"] >= 1
    assert (tmp_path / "s" / "Rose.png").stat().st_size > 1000


@browser
def test_render_reports_faults(tmp_path, capsys):
    zimit = build_zimit_zim(tmp_path / "z.zim", marker="-/")
    out = tmp_path / "r.json"
    assert main(["inspect", "render", str(zimit), "--all-html", "--out", str(out)]) == 1
    r = json.loads(out.read_text())
    kinds = {f["kind"] for f in r["findings"]}
    assert "failed-request" in kinds                  # img/missing.png
    assert any("missing.png" in f["detail"] for f in r["findings"])
    # a known fault can be ignored
    assert main(["inspect", "render", str(zimit), "--all-html", "--ignore", "missing\\.png",
                 "--ignore", "wombatSetup", "--ignore", "getWombatInfo"]) == 0


@browser
def test_render_blocks_and_reports_outside_requests(synth_zim, tmp_path):
    from zimrose.inspect.render import check

    r = check(synth_zim, pages=["Rose"], widgets=False)
    assert r.pages == 1
    assert not [f for f in r.findings if f["kind"] == "external"]


def test_render_unknown_page(synth_zim, capsys):
    pytest.importorskip("playwright")
    assert main(["inspect", "render", str(synth_zim), "--page", "No_such_page"]) == 2
    assert "not an HTML page" in capsys.readouterr().err

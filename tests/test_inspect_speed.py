"""inspect on large ZIMs: worker processes, skipped pages, progress lines."""

import pytest

from zimrose import progress as progress_mod
from zimrose.cli import main
from zimrose.graft.viewer import graft_viewer
from zimrose.inspect import info as info_mod
from zimrose.inspect import links
from zimrose.inspect.metadata import check_all
from zimrose.progress import Progress
from zimrose.zimio import iter_by_path, iter_entries, open_archive


class FakeClock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


def test_progress_throttles_and_estimates():
    clock, lines = FakeClock(), []
    p = Progress("checking", 100, unit="pages", every=10, log=lines.append, clock=clock)
    p.update(5)
    assert lines == []  # before the first interval
    clock.t = 10
    p.update(25)
    assert lines == ["checking: 25/100 pages (25.0%), 0:00:10 spent, about 0:00:30 left"]
    clock.t = 15
    p.update(add=25, extra=lambda: "3 unresolved")
    assert len(lines) == 1  # next line due at 20 s
    clock.t = 3725
    p.update(100)
    assert lines[-1] == "checking: 100/100 pages (100.0%), 1:02:05 spent"
    p.finish("done")
    assert lines[-1].endswith(", done")


def test_progress_quiet_and_short_passes():
    lines = []
    p = progress_mod.quiet("x", 10, log=lines.append)
    p.update(10)
    p.finish()
    q = Progress("x", None, every=15, log=lines.append, clock=FakeClock())
    q.update(3)
    q.finish()  # never printed, so no closing line either
    assert lines == []
    z = Progress("x", None, every=0, log=lines.append, clock=FakeClock())
    z.update(3)
    assert lines == ["x: 3, 0:00:00 spent"]


def _key(r):
    return (r.pages, r.stylesheets, r.internal, r.external, r.ignored, r.unresolved, r.unparsable)


def test_links_workers_match_one_process(faulty_zim, monkeypatch):
    one = links.walk(faulty_zim, jobs=1)
    monkeypatch.setattr(links, "_CHUNK", 1)  # one page per batch, so the pool really runs
    many = links.walk(faulty_zim, jobs=3)
    assert _key(one) == _key(many)
    assert [(p, ref) for p, _, ref in many.unresolved] == [("Grafting", "Budding")]


def test_links_without_path_set_match(faulty_zim, monkeypatch):
    """Old-namespace ZIMs fall back to asking libzim; the answers are the same."""
    before = _key(links.walk(faulty_zim))
    real = links._init_worker
    monkeypatch.setattr(links, "_init_worker", lambda zim, paths: real(zim, None))
    assert _key(links.walk(faulty_zim)) == before


def test_links_exclude(faulty_zim):
    r = links.walk(faulty_zim, exclude=["^Grafting$"])
    assert r.ok and r.skipped == 1


@pytest.fixture(scope="module")
def viewer_zim(synth_zim, tmp_path_factory):
    out = tmp_path_factory.mktemp("viewer") / "viewer.zim"
    graft_viewer(synth_zim, out, log=lambda s: None)
    return out


def test_links_skip_viewer(viewer_zim):
    full = links.walk(viewer_zim)
    assert full.ok
    lean = links.walk(viewer_zim, skip_viewer=True)
    assert lean.ok and lean.skipped == 3
    assert lean.pages == full.pages - 3
    # The article links to the viewer pages are still checked.
    assert lean.internal < full.internal


def test_links_skip_viewer_still_checks_links_to_viewers(viewer_zim, tmp_path):
    from zimrose.prune.entries import DropRules, prune_entries

    gone = "_viewer_/_assets_/thumb/220px-Rose.jpg.html"
    out = tmp_path / "one-viewer-missing.zim"
    prune_entries(viewer_zim, out, DropRules(paths={gone}), log=lambda s: None)
    r = links.walk(out, skip_viewer=True)
    assert not r.ok
    assert {links.resolve_href(p, ref) for p, _, ref in r.unresolved} == {gone}


def test_links_cli_progress_and_quiet(faulty_zim, capsys):
    assert main(["inspect", "links", str(faulty_zim), "--progress", "0", "-j", "2"]) == 1
    err = capsys.readouterr().err
    assert "checking: " in err and "unresolved" in err
    assert main(["inspect", "links", str(faulty_zim), "-q", "--skip-viewer",
                 "--exclude", "^Grafting$"]) == 0
    cap = capsys.readouterr()
    assert cap.err == "" and "skipped pages 1" in cap.out


def test_iter_by_path_same_entries(synth_zim):
    a = open_archive(synth_zim)
    assert sorted(e.path for e in iter_by_path(a)) == sorted(e.path for e in iter_entries(a))


def test_info_and_metadata_progress(synth_zim, tmp_path):
    lines = []
    d = info_mod.info(synth_zim, progress=Progress("counting", every=0, log=lines.append))
    assert d["entries"] == 10 and d["redirects"] == 1
    assert lines and lines[-1].startswith("counting: 10/10 entries (100.0%)")
    lines.clear()
    rules = tmp_path / "rules.yaml"
    rules.write_text("Tags: {match_content: true}\n")
    check_all(synth_zim, [str(rules)], Progress("match_content", every=0, log=lines.append))
    assert lines and lines[-1].startswith("match_content: 10/10 entries")

import json

from conftest import UA  # noqa: F401 - keeps the test helpers importable
from zimrose.cli import main
from zimrose.inspect.leaks import Scanner
from zimrose.inspect.links import walk
from zimrose.zimio import copy


def test_info(synth_zim, capsys):
    assert main(["inspect", "info", str(synth_zim), "--json"]) == 0
    d = json.loads(capsys.readouterr().out)
    assert d["entries"] == 10 and d["front_articles"] == 5 and d["redirects"] == 1
    assert d["main_page"] == "Main_Page" and d["metadata"]["Publisher"] == "openZIM"
    assert d["mimetypes"]["text/html"] == 4


def test_changes_cli(synth_zim, tmp_path, capsys):
    out = tmp_path / "c.zim"
    copy(synth_zim, out)
    assert main(["inspect", "changes", str(synth_zim), str(out)]) == 0
    assert "PASS" in capsys.readouterr().out
    assert main(["inspect", "changes", str(synth_zim), str(out), "--none"]) == 0


def test_links(synth_zim, faulty_zim, tmp_path, capsys):
    assert walk(synth_zim).ok
    r = walk(faulty_zim)
    assert [(p, ref) for p, _, ref in r.unresolved] == [("Grafting", "Budding")]
    ignore = tmp_path / "ignore.txt"
    ignore.write_text("Grafting\tBudding\n")
    assert main(["inspect", "links", str(faulty_zim), "--ignore", str(ignore)]) == 0
    assert main(["inspect", "links", str(faulty_zim)]) == 1
    assert "Budding" in capsys.readouterr().out


def test_leaks_on_zims(synth_zim, faulty_zim, capsys):
    assert main(["inspect", "leaks", str(synth_zim), "--live-host", "wiki.example.org"]) == 0
    assert main(["inspect", "leaks", str(faulty_zim)]) == 1
    out = capsys.readouterr().out
    assert "localhost:8080" in out
    assert main(["inspect", "leaks", str(synth_zim), "--name", "Synthetic"]) == 1


def _scan(*entries, names=(), live=(), db=None):
    s = Scanner(names, live, db_name=db)
    for e in entries:
        s.scan_entry(*e)
    return s.result()["hits_by_rule"]


def H(canonical, body):
    return (f'<html><head><link rel="canonical" href="{canonical}"/></head>'
            f"<body>{body}</body></html>").encode()


def test_leak_rules():
    live = ["wiki.example.org"]
    r = _scan(("Foo", "Foo", "text/html", None,
               H("http://devbox/index.php/Foo", "<a href='https://example.com/data/x'>x</a>")),
              ("Ok", "Ok", "text/html", None,
               H("https://wiki.example.org/Ok", "1.2.3.4 and 10.0.0.5 and 192.168.1.9")),
              ("Fs", "Fs", "text/html", None,
               H("https://wiki.example.org/Fs", "C:\\Users\\Someone\\x and /mnt/c/foo and "
                 "http://localhost:8080/x and http://web/x and \\\\nas\\share\\f")),
              ("LocalWiki:Main", "LocalWiki:Main", "text/html", None,
               H("https://wiki.example.org/M", "From LocalWiki")),
              ("R/x", "x", None, "LocalWiki:Main", None),
              ("I/a.png", "a", "image/png", None, b"C:\\Users"),
              names=["LocalWiki"], live=live)
    assert r["canonical-host"] == 1
    assert r["private-ip"] == 2
    assert r["fs-path"] == 3
    assert r["bare-host"] == 3  # devbox, localhost, web
    assert r["local-host"] == 1
    assert r["local-name"] >= 4


def test_leak_rules_ignore_script_noise():
    js = (b'var w="[\\\\x20\\\\t\\\\r\\\\n\\\\f]"; var r=/[\\\\dA-Za-z\\u0080]+/;'
          b'm.prefix=a.local; ["ext.thing.local","x"]; new URL("x","http://y");'
          b'var re=/^([\\w:/]+)$/; var t=/\\d\\d-\\d\\d:\\d\\d$/;')
    assert _scan(("_mw_/a.js", "", "application/javascript", None, js)) == {}
    svg = b'<svg sodipodi:docbase="D:\\drawings" inkscape:export-filename="/home/a/x.png"/>'
    assert _scan(("_assets_/a.svg", "", "image/svg+xml", None, svg)) == {}
    assert _scan(("p", "", "text/html", None, b"see http://box.lan/x and //nas.local")) == \
        {"local-host": 2}


def test_scraper_rule():
    def scr(v, key="Scraper"):
        s = Scanner()
        s.scan_metadata(key, v)
        return s.result()["hits_by_rule"]

    for good in ("mwoffliner 2.1.1", "mwoffliner 2.1.1 + python-libzim 3.8.0",
                 "zimit 3.0.1, warc2zim 2.1.0", "libzim 9.2.3 / python-libzim 3.8.0",
                 "warc2zim 2.3.1, Browsertrix-Crawler 1.14.1 (warcio.js 2.4.11), zimit 3.1.3"):
        assert scr(good) == {}, good
    for bad in ("My copy pass", "mwoffliner 2.1.1 (devbox)", "C:/x", ""):
        assert "scraper-nonneutral" in scr(bad), bad
    assert scr("mwoffliner 2.1.1", "Description") == {}


def test_db_name_rule():
    def cfg(js, path="_mw_/mediawiki.base.js"):
        return _scan((path, "m", "application/javascript", None, js.encode()), db="wikidb")

    assert cfg('RLCONF={"wgDBname":"wikidb","wgWikiID":"wikidb"};') == {}
    assert cfg('mw.config.set({"wgDBname":"localwiki","wgWikiID":"localwiki"});') == {"db-name": 2}
    assert cfg("var wgDBname = 'localwiki';") == {"db-name": 1}
    assert cfg('"wgCookiePrefix":"localwiki"') == {"db-name": 1}
    assert cfg('k="MediaWikiModuleStore:wikidb"') == {}
    assert cfg('{"prefix":"localwiki"}', "_mw_/mediawiki.cookie.js") == {"db-name": 1}
    assert _scan(("_mw_/m.js", "m", "application/javascript", None, b'"wgDBname":"enwiki"')) == {}


def test_find(synth_zim, tmp_path, capsys):
    z = str(synth_zim)
    assert main(["inspect", "find", z, "search", "rootstock"]) == 0
    assert "Rose" in capsys.readouterr().out
    assert main(["inspect", "find", z, "page", "Pruning"]) == 0
    assert "removes dead wood" in capsys.readouterr().out
    assert main(["inspect", "find", z, "images", "Rose"]) == 0
    out = capsys.readouterr().out
    assert "_assets_/thumb/220px-Rose.jpg\tok" in out
    assert main(["inspect", "find", z, "used-by", "220px-Rose.jpg", "--scan"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert {line.split(" | ")[0] for line in lines} == {"Main_Page", "Rose"}
    assert main(["inspect", "find", z, "title", "Gra"]) == 0
    assert "Grafting" in capsys.readouterr().out
    dest = tmp_path / "r.jpg"
    assert main(["inspect", "find", z, "extract", "_assets_/thumb/220px-Rose.jpg", str(dest)]) == 0
    assert dest.read_bytes()[:2] == b"\xff\xd8"

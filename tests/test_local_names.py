"""brace local-names, on a ZIM shaped like mwoffliner 2.1.1's capture of a local wiki copy.

The strings follow what a Spiral Knights local copy (here site name CopySite, host
wikicopy, database wikicopy) produced: canonical links, the footer source link
with oldid, MediaWiki's startup, base and cookie scripts, Project-namespace pages
and mwoffliner's metadata.
"""

import json

import pytest
from libzim.reader import Archive
from libzim.writer import Creator, Hint, Item, StringProvider

from zimrose.brace.local_names import LocalNames, live_title_url, wf_urlencode
from zimrose.cli import main
from zimrose.inspect.changes import compare
from zimrose.zimio import Manifest


class _It(Item):
    def __init__(self, path, title, mime, data, front=False):
        super().__init__()
        self.p, self.t, self.m, self.d, self.f = path, title, mime, data, front

    def get_path(self):
        return self.p

    def get_title(self):
        return self.t

    def get_mimetype(self):
        return self.m

    def get_contentprovider(self):
        return StringProvider(self.d)

    def get_hints(self):
        return {Hint.FRONT_ARTICLE: self.f}


def _page(path, title, body, oldid):
    enc = path.replace("/", "%2F").replace(":", "%3A")
    return (
        f'<!DOCTYPE html><html><head><meta charset="UTF-8"><title>{title}</title>'
        f'<link rel="canonical" href="http://wikicopy/index.php/{enc}" />'
        f'<script src="./_mw_/startup.js"></script></head><body><div id="mw-content-text">'
        f"<h1>{title}</h1>{body}"
        '<!--htdig_noindex--><div class="zim-footer">This page is issued from '
        '<a class="external text" title="Last edited on 2026-10-16" '
        f'href="http://wikicopy/index.php?title={enc}&amp;oldid={oldid}">CopySite</a>. '
        "The text is available under an unknown license unless otherwise noted.</div>"
        "<!--/htdig_noindex--></div></body></html>")


BASE_JS = ('mw.config.set({"wgServer":"http://wikicopy","wgServerName":"wikicopy",'
           '"wgScript":"/index.php","wgArticlePath":"/index.php/$1","wgSiteName":"CopySite",'
           '"wgDBname":"wikicopy","wgWikiID":"wikicopy","wgFormattedNamespaces":{"4":"CopySite",'
           '"5":"CopySite talk"},"wgNamespaceIds":{"copysite":4,"copysite_talk":5,"project":4}});')
STARTUP_JS = ('var x={"wgCookiePrefix":"wikicopy","url":"http:\\/\\/wikicopy\\/load.php"};'
              'mw.loader.store.key="MediaWikiModuleStore:wikicopy";'
              'mw.loader.addSource({"local":"//wikicopy/load.php"});')
COOKIE_JS = 'mw.cookie.setDefaults({"prefix":"wikicopy","domain":"","path":"/"});'


@pytest.fixture
def local_zim(tmp_path):
    out = tmp_path / "wikicopy_en_all.zim"
    c = Creator(str(out)).config_indexing(False, "eng")
    c.set_mainpath("Main_Page")
    pages = {
        "Main_Page": ("Main Page", ('See <a href="Bomb">Bomb</a> and '
                                    '<a href="CopySite%3AAbout">about</a>.'), 1),
        "Bomb": ("Bomb", "A bomb.", 2),
        "Bombie/Encounter": ("Bombie/Encounter", '<a href="../Bomb">Bomb</a>', 3),
        "CopySite:About": ("CopySite:About", ("About CopySite. "
                                            '<a href="CopySite%3AStyle_guide">style</a>'), 4),
        "CopySite:Style_guide": ("CopySite:Style guide", "Write well.", 5),
        "Performance_issues": ("Performance issues", (
                               'Router at <a href="http://192.168.1.1">http://192.168.1.1</a>, '
                               "Java at C:\\Program Files\\Java\\jre6\\bin. "
                               '<a href="http://wikicopy/index.php?title=Bomb&amp;action=history">'
                               'history</a> <a href="http://wikicopy/index.php/Bomb_(old)#Top">old</a>'),
                               6),
    }
    with c:
        for path, (title, body, oldid) in pages.items():
            c.add_item(_It(path, title, "text/html", _page(path, title, body, oldid), True))
        c.add_redirection("CopySite:Help", "CopySite:Help", "CopySite:About",
                          {Hint.FRONT_ARTICLE: True})
        c.add_redirection("Bombs", "Bombs", "Bomb", {Hint.FRONT_ARTICLE: True})
        c.add_item(_It("_mw_/mediawiki.base.js", "", "application/javascript", BASE_JS))
        c.add_item(_It("_mw_/startup.js", "", "application/javascript", STARTUP_JS))
        c.add_item(_It("_mw_/mediawiki.cookie.js", "", "application/javascript", COOKIE_JS))
        for k, v in {"Name": "wikicopy_en_all", "Title": "CopySite", "Creator": "Wikicopy",
                     "Publisher": "openZIM", "Description": "From CopySite", "Language": "eng",
                     "Date": "2026-10-17", "Source": "wikicopy",
                     "Tags": "wikicopy;_details:yes;_ftindex:yes",
                     "Scraper": "mwoffliner 2.1.1"}.items():
            c.add_metadata(k, v)
    return out


ARGS = ["--live-url", "https://wiki.spiralknights.com/", "--local-host", "wikicopy",
        "--rename", "CopySite=SpiralKnights", "--site-name", "Spiral Knights Wiki",
        "--db-name", "wikidb"]
SETS = ["--set", "Name=spiralknights_en", "--set", "Creator=Spiral Knights Wiki",
        "--set", "Title=Spiral Knights Wiki"]


def _text(a, path):
    return bytes(a.get_entry_by_path(path).get_item().content).decode()


def test_url_encoding():
    assert wf_urlencode("Bombie/Encounter") == "Bombie/Encounter"
    assert wf_urlencode("SpiralKnights:Style guide") == "SpiralKnights:Style_guide"
    assert wf_urlencode("Guild (Oathkeepers)") == "Guild_(Oathkeepers)"
    assert wf_urlencode("Rock & Roll?") == "Rock_%26_Roll%3F"
    assert live_title_url("https://example.org/wiki/", "A b") == "https://example.org/wiki/A_b"
    assert live_title_url("https://example.org/w/index.php?title=$1",
                          "A b") == "https://example.org/w/index.php?title=A_b"


def test_live_url_mapping():
    ln = LocalNames("https://wiki.spiralknights.com", ["wikicopy"])
    assert ln.live_url("/index.php/Bombie%2FEncounter") == \
        "https://wiki.spiralknights.com/Bombie/Encounter"
    assert ln.live_url("/index.php?title=Bomb&amp;oldid=12") == "https://wiki.spiralknights.com/Bomb"
    assert ln.live_url("/index.php?title=Bomb&action=edit") == \
        "https://wiki.spiralknights.com/index.php?title=Bomb&action=edit"
    assert ln.live_url("/load.php?modules=startup") == \
        "https://wiki.spiralknights.com/load.php?modules=startup"
    assert ln.live_url("") == "https://wiki.spiralknights.com"
    assert ln.live_url("/index.php/Bomb", protocol_relative=True) == "//wiki.spiralknights.com/Bomb"
    # a host that only starts with the local name is not the local host
    assert ln.text("p", "http://wikicopy.example.org/x") == "http://wikicopy.example.org/x"


def test_metadata_without_set_is_refused(local_zim, tmp_path, capsys):
    out = tmp_path / "out.zim"
    assert main(["brace", "local-names", str(local_zim), str(out), *ARGS]) == 2
    err = capsys.readouterr().err
    assert "Name='wikicopy_en_all'" in err and "Creator='Wikicopy'" in err and "--set" in err
    assert not out.exists()


def test_spiral_knights_leaks_fixed(local_zim, tmp_path, capsys):
    out = tmp_path / "spiralknights_en.zim"
    ignore = tmp_path / "ignore.tsv"
    ignore.write_text("private-ip\t192.168.1.1\nfs-path\tC:\\Program\n", encoding="utf-8")
    report = tmp_path / "check.json"
    rc = main(["brace", "local-names", str(local_zim), str(out), *ARGS, *SETS,
               "--ignore", str(ignore), "--report", str(report)])
    assert rc == 0, capsys.readouterr()
    assert "CLEAN" in capsys.readouterr().out
    assert json.loads(report.read_text(encoding="utf-8"))["clean"]

    a = Archive(out)
    bomb = _text(a, "Bomb")
    assert '<link rel="canonical" href="https://wiki.spiralknights.com/Bomb" />' in bomb
    assert ('title="Last edited on 2026-10-16" href="https://wiki.spiralknights.com/Bomb">'
            "Spiral Knights Wiki</a>. The text is available under an unknown license") in bomb
    sub = _text(a, "Bombie/Encounter")
    assert 'href="https://wiki.spiralknights.com/Bombie/Encounter"' in sub
    assert "oldid" not in sub

    # Project namespace: entries, titles, links and redirects follow the live site name
    assert not a.has_entry_by_path("CopySite:About")
    about = a.get_entry_by_path("SpiralKnights:About")
    assert about.title == "SpiralKnights:About"
    assert a.get_entry_by_path("SpiralKnights:Style_guide").title == "SpiralKnights:Style guide"
    assert a.get_entry_by_path("SpiralKnights:Help").get_redirect_entry().path == \
        "SpiralKnights:About"
    assert a.get_entry_by_path("Bombs").get_redirect_entry().path == "Bomb"
    assert 'href="SpiralKnights%3AAbout"' in _text(a, "Main_Page")
    assert "About SpiralKnights." in _text(a, "SpiralKnights:About")
    assert ('href="https://wiki.spiralknights.com/SpiralKnights:About"'
            in _text(a, "SpiralKnights:About"))

    # the live wiki's own content stays as it is; other local URLs move to the live host
    perf = _text(a, "Performance_issues")
    assert 'href="http://192.168.1.1"' in perf and "C:\\Program Files\\Java" in perf
    assert 'href="https://wiki.spiralknights.com/index.php?title=Bomb&amp;action=history"' in perf
    assert 'href="https://wiki.spiralknights.com/Bomb_(old)#Top"' in perf

    base = _text(a, "_mw_/mediawiki.base.js")
    for s in ('"wgServer":"https://wiki.spiralknights.com"',
              '"wgServerName":"wiki.spiralknights.com"', '"wgDBname":"wikidb"',
              '"wgWikiID":"wikidb"', '"wgSiteName":"Spiral Knights Wiki"', '"4":"SpiralKnights"',
              '"5":"SpiralKnights talk"', '"spiralknights":4', '"spiralknights_talk":5'):
        assert s in base
    startup = _text(a, "_mw_/startup.js")
    assert '"wgCookiePrefix":"wikidb"' in startup
    assert "MediaWikiModuleStore:wikidb" in startup
    assert '"url":"https:\\/\\/wiki.spiralknights.com\\/load.php"' in startup
    assert '"local":"//wiki.spiralknights.com/load.php"' in startup
    assert '"prefix":"wikidb"' in _text(a, "_mw_/mediawiki.cookie.js")

    meta = {k: bytes(a.get_metadata(k)).decode() for k in a.metadata_keys
            if not k.startswith(("Illustration_", "Counter"))}
    assert meta["Name"] == "spiralknights_en"
    assert meta["Creator"] == meta["Title"] == "Spiral Knights Wiki"
    assert meta["Description"] == "From SpiralKnights"
    assert meta["Source"] == "https://wiki.spiralknights.com/"
    assert meta["Tags"] == "_details:yes;_ftindex:yes"
    assert meta["Publisher"] == "openZIM" and meta["Scraper"] == "mwoffliner 2.1.1"

    m = Manifest.load(Manifest.default_path(out))
    assert compare(local_zim, out, m).ok
    note = m.notes["brace_local_names"]
    assert note["moved"]["CopySite:Help"] == "SpiralKnights:Help"
    assert note["counts"]["footer-link"] == 6
    assert note["counts"]["canonical-pages"] == 6
    assert note["replaced_db_names"] == ["wikicopy"]
    assert note["replaced_site_names"] == ["CopySite"]
    assert note["counts"]["site-name"] == 1
    assert main(["inspect", "leaks", str(out), "--name", "CopySite", "--name", "wikicopy",
                 "--live-host", "wiki.spiralknights.com", "--db-name", "wikidb",
                 "--ignore", str(ignore)]) == 0


def test_leftovers_reported(local_zim, tmp_path, capsys):
    out = tmp_path / "out.zim"
    rc = main(["brace", "local-names", str(local_zim), str(out), *ARGS, *SETS])
    assert rc == 1  # the wiki's own router address and Java path, until reviewed
    o = capsys.readouterr().out
    assert "[private-ip]" in o and "[fs-path]" in o and "LEFT" in o
    assert out.exists()


def test_move_onto_existing_entry_refused(local_zim, tmp_path, capsys):
    out = tmp_path / "out.zim"
    assert main(["brace", "local-names", str(local_zim), str(out), *ARGS, *SETS,
                 "--rename", "Bombs=Bomb"]) == 2
    assert "already in the ZIM" in capsys.readouterr().err


# -- F5: --site-name sets wgSiteName in every quoting MediaWiki uses
@pytest.mark.parametrize("before, after", [
    ('"wgSiteName":"CopySite",', '"wgSiteName":"Rock \\"n\\" Wiki",'),
    ("wgSiteName = 'CopySite';", "wgSiteName = 'Rock \"n\" Wiki';"),
    ('x="{\\"wgSiteName\\":\\"CopySite\\"}"', 'x="{\\"wgSiteName\\":\\"Rock \\\\\\"n\\\\\\" Wiki\\"}"'),
])
def test_site_name_sets_wgsitename(before, after):
    ln = LocalNames("https://wiki.example.org/", ["wikicopy"], site_name='Rock "n" Wiki')
    assert ln.text("_mw_/mediawiki.base.js", before) == after
    assert ln.old_site_names == {"CopySite"}


def test_site_name_with_rename_keeps_namespace():
    ln = LocalNames("https://wiki.example.org/", ["wikicopy"], site_name="Example Wiki",
                    renames={"CopySite": "Example"})
    out = ln.text("_mw_/mediawiki.base.js", BASE_JS)
    assert '"wgSiteName":"Example Wiki"' in out and '"4":"Example"' in out
    assert ln.old_site_names == {"CopySite"}


def test_without_site_name_wgsitename_is_left():
    ln = LocalNames("https://wiki.example.org/", ["wikicopy"])
    assert '"wgSiteName":"CopySite"' in ln.text("_mw_/mediawiki.base.js", BASE_JS)


# -- F6: MediaWiki's installer default database name is flagged without --db-name
MY_WIKI_JS = BASE_JS.replace('"wgDBname":"wikicopy","wgWikiID":"wikicopy"',
                             '"wgDBname":"my_wiki","wgWikiID":"my_wiki"')


def test_scanner_flags_my_wiki_by_default():
    from zimrose.inspect.leaks import Scanner
    s = Scanner()
    s.scan_text("_mw_/mediawiki.base.js", "content", MY_WIKI_JS)
    assert s.result()["hits_by_rule"]["db-name"] == 2
    s = Scanner(db_name="my_wiki")  # a live wiki that really uses it
    s.scan_text("_mw_/mediawiki.base.js", "content", MY_WIKI_JS)
    assert "db-name" not in s.result()["hits_by_rule"]
    s = Scanner()  # any other name is only checked against --db-name
    s.scan_text("_mw_/mediawiki.base.js", "content", BASE_JS)
    assert "db-name" not in s.result()["hits_by_rule"]


@pytest.fixture
def my_wiki_zim(tmp_path):
    out = tmp_path / "mywiki.zim"
    c = Creator(str(out)).config_indexing(False, "eng")
    c.set_mainpath("Main_Page")
    with c:
        c.add_item(_It("Main_Page", "Main Page", "text/html",
                       _page("Main_Page", "Main Page", "Hi.", 1), True))
        c.add_item(_It("_mw_/mediawiki.base.js", "", "application/javascript", MY_WIKI_JS))
        c.add_item(_It("_mw_/mediawiki.cookie.js", "", "application/javascript",
                       COOKIE_JS.replace("wikicopy", "my_wiki")))
        for k, v in {"Name": "x_en", "Title": "Example", "Creator": "Example",
                     "Publisher": "openZIM", "Description": "Example", "Language": "eng",
                     "Date": "2026-10-17", "Scraper": "mwoffliner 2.1.1"}.items():
            c.add_metadata(k, v)
    return out


def test_brace_reports_my_wiki_without_db_name(my_wiki_zim, tmp_path, capsys):
    out = tmp_path / "out.zim"
    args = ["brace", "local-names", str(my_wiki_zim), str(out), "--live-url",
            "https://wiki.example.org/", "--local-host", "wikicopy", "--rename",
            "CopySite=Example"]
    assert main(args) == 1
    o = capsys.readouterr().out
    assert "[db-name]" in o and "my_wiki" in o and "--db-name" in o
    out2 = tmp_path / "out2.zim"
    args[3] = str(out2)
    assert main([*args, "--db-name", "exwiki"]) == 0
    assert "CLEAN" in capsys.readouterr().out
    assert main(["inspect", "leaks", str(my_wiki_zim)]) == 1
    assert "my_wiki" in capsys.readouterr().out
    assert main(["inspect", "leaks", str(out2)]) == 0


# -- F7: the --ignore file
def test_ignore_file_format(tmp_path):
    from zimrose.inspect.leaks import load_ignore
    f = tmp_path / "ok.tsv"
    f.write_bytes("\ufeff# reviewed\r\n\r\nbare-host\thttp://http\r\nfs-path\tC:\\Program Files\r\n"
                  .encode("utf-8"))
    assert load_ignore(f) == [("bare-host", "http://http"), ("fs-path", "C:\\Program Files")]


@pytest.mark.parametrize("line, why", [
    ("bare-host http://http", "no TAB between the rule and the match"),
    ("Performance_issues\t192.168.1.1", "'Performance_issues' is not a rule name"),
    ("private-ip\t", "nothing after the TAB"),
    ("192.168.1.1", "no TAB and no matched text"),
])
def test_ignore_file_bad_lines(tmp_path, line, why):
    from zimrose.inspect.leaks import load_ignore
    from zimrose.zimio import ZimRoseError
    f = tmp_path / "bad.tsv"
    f.write_text(f"# ok\nprivate-ip\t10.0.0.1\n{line}\n", encoding="utf-8")
    with pytest.raises(ZimRoseError, match="line 3: " + why):
        load_ignore(f)


def test_ignore_file_errors_from_the_cli(local_zim, tmp_path, capsys):
    missing = tmp_path / "nope.tsv"
    assert main(["inspect", "leaks", str(local_zim), "--ignore", str(missing)]) == 2
    err = capsys.readouterr().err
    assert "--ignore file not found" in err and "Traceback" not in err
    bad = tmp_path / "bad.tsv"
    bad.write_text("private-ip 192.168.1.1\n", encoding="utf-8")
    out = tmp_path / "out.zim"
    assert main(["brace", "local-names", str(local_zim), str(out), *ARGS, *SETS,
                 "--ignore", str(bad)]) == 2
    assert "line 1" in capsys.readouterr().err
    assert not out.exists()  # read before anything is written


# -- F8: a typo on the live wiki (http://http://www...) is a bare host, reviewed by --ignore
def test_doubled_scheme_is_bare_host_and_ignorable():
    from zimrose.inspect.leaks import Scanner
    text = '<a href="http://http://www.youtube.com/watch?v=x">video</a>'
    s = Scanner()
    s.scan_text("Videos", "content", text)
    assert s.result()["examples"]["bare-host"][0]["match"] == "http://http"
    s = Scanner(ignore=[("bare-host", "http://http")])
    s.scan_text("Videos", "content", text)
    assert s.result()["clean"]

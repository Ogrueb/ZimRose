"""graft footer, prune chrome, inspect facsimile, and their shared helpers."""

import json

import pytest
from libzim.reader import Archive
from libzim.writer import Creator, Hint, Item, StringProvider

from zimrose import footer, htmlcut
from zimrose.cli import main
from zimrose.graft.footer import LiveUrl, graft_footer
from zimrose.inspect.changes import compare
from zimrose.inspect.facsimile import check
from zimrose.prune.chrome import load_rules, parse_rules, prune_chrome, strip_page
from zimrose.testing.synthzim import SITE
from zimrose.zimio import Manifest, ZimRoseError, read

HOST = "wiki.example.gg"
EMBED = "www.video.example/embed/abc"
CHROME = """# wiki host chrome
remove  #mw-navigation, .wikigg-header
remove  #footer-places
style   #content { margin-left: 0 !important; }
"""


class _It(Item):
    def __init__(self, path, title, mime, content, front):
        super().__init__()
        self.a = (path, title, mime, content.encode() if isinstance(content, str) else content,
                  front)

    def get_path(self):
        return self.a[0]

    def get_title(self):
        return self.a[1]

    def get_mimetype(self):
        return self.a[2]

    def get_contentprovider(self):
        return StringProvider(self.a[3])

    def get_hints(self):
        return {Hint.FRONT_ARTICLE: self.a[4]}


def _wiki_page(title, body):
    return ("<!DOCTYPE html><html><head><meta charset=\"utf-8\"><title>" + title + "</title>"
            "<link rel=\"stylesheet\" href=\"../../_zim_static/skin.css\"></head><body>"
            "<div class=\"wikigg-header\"><img src=\"logo.png\"> Example Wiki</div>"
            "<div id=\"mw-navigation\"><ul><li><a href=\"Main_Page\">Main page</a>"
            "<li><a href=\"Special:Random\">Random</a></ul></div>"
            "<div id=\"content\"><h1>" + title + "</h1><div id=\"mw-content-text\">" + body +
            "</div></div><div id=\"footer\"><ul id=\"footer-places\"><li><a "
            "href=\"https://wiki.gg/tos\">Terms of Service</a></li></ul>"
            "<p>Content is available under CC BY-SA.</p></div></body></html>")


@pytest.fixture(scope="module")
def wiki_zimit(tmp_path_factory):
    """A zimit capture of a MediaWiki site with its chrome, in warc2zim 2.4's layout."""
    out = tmp_path_factory.mktemp("fac") / "wiki.zim"
    pages = {
        f"-/{HOST}/wiki/Main_Page": ("Main Page", "<p>Welcome.</p>"),
        f"-/{HOST}/wiki/Iron_Sword": ("Iron Sword", "<p>A sword. Café – ok.</p>"),
        f"-/{HOST}/wiki/Sword_(disambiguation)": ("Sword (disambiguation)", "<p>See.</p>"),
    }
    c = Creator(str(out)).config_verbose(False).config_indexing(True, "eng")
    with c.set_mainpath(f"-/{HOST}/wiki/Main_Page") as w:
        for path, (title, body) in pages.items():
            w.add_item(_It(path, title, "text/html", _wiki_page(title, body), True))
        w.add_item(_It(f"-/{HOST}/wiki/logo.png", "", "image/png", b"\x89PNG", False))
        w.add_item(_It("_zim_static/skin.css", "", "text/css", "#content{margin-left:11em}", False))
        # a non-article HTML entry (not in the title index)
        w.add_item(_It(f"-/{HOST}/load.html", "", "text/html",
                       "<html><head></head><body>x</body></html>", False))
        # an off-host document a page embedded: in the title index, but not an article
        w.add_item(_It(f"-/{EMBED}", "Video player", "text/html",
                       "<html><head></head><body>player</body></html>", True))
        for k, v in {"Title": "Example Wiki", "Language": "eng", "Name": "examplewiki_en",
                     "Creator": "Example", "Publisher": "openZIM", "Date": "2026-12-06",
                     "Description": "Test"}.items():
            w.add_metadata(k, v)
    return out


LIC = footer.Licence("CC BY-SA 4.0", "https://creativecommons.org/licenses/by-sa/4.0/")


# --------------------------------------------------------------------------- htmlcut


def test_selectors_find_and_cut():
    t = ("<body><div id=\"nav\"><ul><li>a<li>b</ul><img src=\"l.png\"></div>"
         "<div id=\"c\" class=\"body main\"><p>one<div class=\"x\">in</div></div>"
         "<footer><ul id=\"fp\"><li><a href=\"/tos\">ToS</a></li></ul></footer></body>")
    assert [e.tag for e in htmlcut.find(t, "#nav")] == ["div"]
    assert len(htmlcut.find(t, "div.body.main")) == 1
    # an open <p> is closed by the <div>, as in a browser
    assert len(htmlcut.find(t, "#c > .x")) == 1
    assert len(htmlcut.find(t, "footer li")) == 1
    assert len(htmlcut.find(t, "img[src$='.png']")) == 1
    assert len(htmlcut.find(t, "[id^=f]")) == 1
    cut = htmlcut.cut(t, htmlcut.find(t, "#nav, footer, #fp"))
    assert cut == ("<body><div id=\"c\" class=\"body main\"><p>one<div class=\"x\">in</div>"
                   "</div></body>")
    for bad in ("a:hover", "a + b", "a ~ b", "> a", "a[", ""):
        with pytest.raises(ZimRoseError):
            htmlcut.parse(bad)


def test_cut_leaves_scripts_and_the_rest_byte_for_byte():
    t = ("<html><head><script>var s='<div id=\"nav\">';</script></head><body>"
         "<div id=\"nav\">x</div>\n  <p>keep &amp; this</p></body></html>")
    assert htmlcut.cut(t, htmlcut.find(t, "#nav")) == t.replace("<div id=\"nav\">x</div>", "")


# --------------------------------------------------------------------------- footer helpers


def test_footer_helpers():
    page = "<html><body><p>Text.</p></body></html>"
    block = footer.footer_html("Ex & Co", "https://ex.org/wiki/A?b=1&c=2", LIC)
    assert "This article is issued from" in block and "&amp;c=2" in block
    assert "licensed by <a class=\"external text\" href=\"https://creativecommons.org/" in block
    page = page.replace("</body>", block + "</body>")
    f = footer.find_footer(page)
    assert page[f.start:f.end] == block  # the htdig comments are part of it
    assert footer.footer_link(page) == ("https://ex.org/wiki/A?b=1&c=2", "Ex & Co")
    moved = footer.set_footer_link(page, "https://live.org/wiki/A", "Live")
    assert footer.footer_link(moved) == ("https://live.org/wiki/A", "Live")
    assert "creativecommons" in moved  # the licence link is untouched
    assert footer.replace_footer(page, "") == "<html><body><p>Text.</p></body></html>"
    assert footer.find_footer("<p>no footer</p>") is None
    unknown = footer.footer_html("W", "https://w.org/A", footer.Licence(), wording="page")
    assert "This page is issued from" in unknown and "an unknown license" in unknown


def test_footer_helpers_read_mwoffliner_footers(synth_zim):
    a = Archive(synth_zim)
    text = read(a, "Grafting").decode()
    href, name = footer.footer_link(text)
    assert href == "https://wiki.example.org/wiki/Grafting"
    assert name == SITE


def test_live_url():
    z = LiveUrl(None, zimit=True)
    assert z("-/wiki.example.gg/wiki/Sword_(x)", "") == "https://wiki.example.gg/wiki/Sword_(x)"
    assert z("h.org/index.php?title=A B", "") == "https://h.org/index.php?title=A%20B"
    t = LiveUrl("https://w.org/wiki/{title}", zimit=False)
    assert t("A/b", "Café au lait?") == "https://w.org/wiki/Caf%C3%A9_au_lait%3F"
    assert LiveUrl("https://w.org/", zimit=False)("Main_Page", "") == "https://w.org/Main_Page"
    with pytest.raises(ZimRoseError):
        LiveUrl(None, zimit=False)
    with pytest.raises(ZimRoseError):
        LiveUrl("w.org/{path}", zimit=False)


# --------------------------------------------------------------------------- prune chrome


def test_rules_file():
    r = parse_rules(CHROME)
    assert [s.text for s in r.selectors] == ["#mw-navigation", ".wikigg-header", "#footer-places"]
    assert "#mw-navigation,.wikigg-header,#footer-places{display:none!important}" in r.css()
    assert "margin-left: 0" in r.css()
    with pytest.raises(ZimRoseError):
        parse_rules("hide #x")
    with pytest.raises(ZimRoseError):
        parse_rules("style x{}</style><script>")


def test_strip_page_is_idempotent():
    r = parse_rules(CHROME)
    page = _wiki_page("A", "<p>b</p>")
    once, counts = strip_page(page, r)
    assert counts == {"#mw-navigation": 1, ".wikigg-header": 1, "#footer-places": 1}
    assert "Terms of Service" not in once and "Random" not in once
    assert "Content is available under CC BY-SA." in once  # not chrome: stays
    assert once.count('<style id="zimrose-chrome">') == 1
    twice, counts2 = strip_page(once, r)
    assert twice == once and counts2 == {}


def test_strip_page_counts_selectors_inside_cut_chrome():
    r = parse_rules("remove #header, #top-bar, #nowhere")
    page = ("<html><head></head><body><div id=\"header\"><div id=\"top-bar\">x</div></div>"
            "<p>keep</p></body></html>")
    inside: dict = {}
    new, counts = strip_page(page, r, inside=inside)
    assert counts == {"#header": 1} and inside == {"#top-bar": 1}
    assert "top-bar" not in new.split("</style>", 1)[1]


def test_prune_chrome_reports_nested_selectors(wiki_zimit, tmp_path, capsys):
    # F4: #footer-places sits inside #footer, which is cut whole
    rules = ["#footer", "#footer-places", "#not-on-this-site"]
    args = [a for x in rules for a in ("--remove", x)]
    assert main(["prune", "chrome", str(wiki_zimit), "--dry-run", *args]) == 0
    plan = json.loads(capsys.readouterr().out)
    assert plan["unmatched"] == ["#not-on-this-site"]
    assert plan["only_inside_removed"] == ["#footer-places"]
    assert plan["selectors"]["#footer-places"]["inside_removed"] == 3
    out = tmp_path / "o.zim"
    assert main(["prune", "chrome", str(wiki_zimit), str(out), *args]) == 0
    err = capsys.readouterr().err
    assert "matched nothing: #not-on-this-site" in err
    assert "matched nothing: #footer-places" not in err
    assert "only inside chrome already cut (3 elements): #footer-places" in err
    n = Manifest.load(str(out) + ".manifest.json").notes["prune_chrome"]
    assert n["unmatched"] == ["#not-on-this-site"]
    assert n["only_inside_removed"] == ["#footer-places"]


def test_prune_chrome(wiki_zimit, tmp_path, capsys):
    out = tmp_path / "out.zim"
    rules = tmp_path / "chrome.txt"
    rules.write_text(CHROME + "remove #not-on-this-site\n", encoding="utf-8")
    assert main(["prune", "chrome", str(wiki_zimit), "--rules", str(rules), "--dry-run"]) == 0
    plan = json.loads(capsys.readouterr().out)
    assert plan["selectors"]["#mw-navigation"]["pages"] == 3
    assert plan["unmatched"] == ["#not-on-this-site"]
    assert not out.exists()

    assert main(["prune", "chrome", str(wiki_zimit), str(out), "--rules", str(rules)]) == 0
    m = Manifest.load(str(out) + ".manifest.json")
    assert compare(wiki_zimit, out, m).ok
    assert m.notes["prune_chrome"]["removed"]["#mw-navigation"] == 3
    assert m.notes["prune_chrome"]["unmatched"] == ["#not-on-this-site"]
    assert not m.added  # no file added
    a = Archive(out)
    text = read(a, f"-/{HOST}/wiki/Iron_Sword").decode()
    assert "mw-navigation" not in text.split("</style>", 1)[1]
    assert "Café – ok." in text
    assert a.has_entry_by_path(f"-/{HOST}/wiki/logo.png")  # nothing dropped on its own


def test_prune_chrome_needs_rules(wiki_zimit, tmp_path):
    with pytest.raises(ZimRoseError):
        prune_chrome(wiki_zimit, tmp_path / "o.zim", load_rules())


# --------------------------------------------------------------------------- graft footer


def test_graft_footer_zimit(wiki_zimit, tmp_path):
    out = tmp_path / "foot.zim"
    assert main(["graft", "footer", str(wiki_zimit), str(out), "--licence", LIC.name,
                 "--licence-url", LIC.url]) == 0
    m = Manifest.load(str(out) + ".manifest.json")
    assert compare(wiki_zimit, out, m).ok
    n = m.notes["graft_footer"]
    assert n["footers_added"] == 3 and n["articles"] == 3 and not m.added
    assert n["wiki_name"] == "Example Wiki"
    a = Archive(out)
    text = read(a, f"-/{HOST}/wiki/Sword_(disambiguation)").decode()
    assert footer.footer_link(text) == (f"https://{HOST}/wiki/Sword_(disambiguation)",
                                        "Example Wiki")
    assert text.index("zim-footer") < text.rindex("</body>")
    # non-article HTML is left alone, and so is the off-host embed (F1)
    assert read(a, f"-/{HOST}/load.html") == read(Archive(wiki_zimit), f"-/{HOST}/load.html")
    assert read(a, f"-/{EMBED}") == read(Archive(wiki_zimit), f"-/{EMBED}")
    assert n["host"] == HOST and n["off_host_left_alone"] == 1

    again = tmp_path / "again.zim"
    m2 = graft_footer(out, again, licence=LIC, log=lambda s: None)
    assert m2.notes["graft_footer"]["already_had_footer"] == 3 and not m2.replaced

    fresh = tmp_path / "fresh.zim"
    m3 = graft_footer(out, fresh, licence=LIC, wiki_name="Example Wiki (live)", refresh=True,
                      into="#mw-content-text", log=lambda s: None)
    assert m3.notes["graft_footer"]["footers_refreshed"] == 3
    t3 = read(Archive(fresh), f"-/{HOST}/wiki/Iron_Sword").decode()
    assert t3.count("is issued from") == 1 and "Example Wiki (live)" in t3


def test_graft_footer_article_set(wiki_zimit, tmp_path):
    runs = iter(range(100))

    def articles(**kw):
        out = tmp_path / f"x{next(runs)}.zim"
        m = graft_footer(wiki_zimit, out, licence=LIC, log=lambda s: None, **kw)
        n = m.notes["graft_footer"]["articles"]
        assert check(wiki_zimit, **kw)["articles"] == n  # inspect facsimile agrees
        return n

    assert articles() == 3
    assert articles(all_hosts=True) == 4
    # --pages narrows the front articles; it does not widen to every HTML entry (F2)
    assert articles(pages=f"^-/{HOST}/") == 3
    assert articles(pages=f"^-/{HOST}/", non_front=True) == 4  # + load.html
    assert articles(pages="Sword") == 2
    assert articles(exclude=["disambiguation"]) == 2
    with pytest.raises(ZimRoseError):
        articles(non_front=True)


def test_graft_footer_into_and_template(synth_zim, tmp_path):
    # a ZIM with mwoffliner's paths: --live-url is required
    with pytest.raises(ZimRoseError):
        graft_footer(synth_zim, tmp_path / "x.zim", licence=LIC, log=lambda s: None)
    out = tmp_path / "y.zim"
    m = graft_footer(synth_zim, out, licence=LIC, live_url="https://wiki.example.org/wiki/{title}",
                     refresh=True, log=lambda s: None)
    assert compare(synth_zim, out, m).ok
    text = read(Archive(out), "Grafting").decode()
    assert footer.footer_link(text)[0] == "https://wiki.example.org/wiki/Grafting"


def test_graft_footer_requires_licence(wiki_zimit, tmp_path, capsys):
    assert main(["graft", "footer", str(wiki_zimit), str(tmp_path / "o.zim")]) == 2
    assert "licence" in capsys.readouterr().err
    assert main(["graft", "footer", str(wiki_zimit), str(tmp_path / "o.zim"),
                 "--unknown-licence", "--licence", "X"]) == 2


# --------------------------------------------------------------------------- inspect facsimile


def test_inspect_facsimile(wiki_zimit, tmp_path, capsys):
    rules = tmp_path / "chrome.txt"
    rules.write_text(CHROME, encoding="utf-8")
    r = check(wiki_zimit, rules=load_rules([rules]))
    assert r["problems"] == {"footer": 3, "chrome": 3} and r["articles"] == 3
    assert r["html_pages"] == 5
    # the off-host embed is not an article (F3)
    assert r["host"] == HOST and r["off_host_skipped"] == 1
    assert check(wiki_zimit, all_hosts=True)["problems"]["footer"] == 4

    stripped = tmp_path / "s.zim"
    prune_chrome(wiki_zimit, stripped, load_rules([rules]), log=lambda s: None)
    done = tmp_path / "d.zim"
    graft_footer(stripped, done, licence=LIC, log=lambda s: None)
    assert main(["inspect", "facsimile", str(done), "--rules", str(rules),
                 "--live-host", HOST, "--wiki-name", "Example Wiki"]) == 0
    printed = capsys.readouterr().out
    assert "PASS" in printed and "1 on other hosts not checked" in printed
    assert main(["inspect", "facsimile", str(done), "--live-host", "other.org", "--json"]) == 1
    assert json.loads(capsys.readouterr().out)["problems"] == {"footer-host": 3}

    unknown = tmp_path / "u.zim"
    graft_footer(stripped, unknown, licence=footer.Licence(), log=lambda s: None)
    assert check(unknown)["problems"] == {"footer-licence": 3}
    assert check(unknown, unknown_licence=True)["ok"]

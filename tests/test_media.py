"""hydrate media: players put back into a novid-style ZIM, against a local mock wiki."""

from __future__ import annotations

import hashlib
import html
import json
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from libzim.writer import Creator

from conftest import UA
from zimrose.cli import main
from zimrose.hydrate.media import align, choose_sources, live_embeds, zim_slots
from zimrose.inspect.changes import compare
from zimrose.testing.synthzim import _Item
from zimrose import __version__
from zimrose.zimio import Manifest, metadata_text, open_archive, read

FILES = {
    "/images/a/a1/Ghost.wav": b"RIFF" + b"\x01" * 400,
    "/images/transcoded/a/a1/Ghost.wav/Ghost.wav.mp3": b"ID3" + b"\x02" * 200,
    "/images/transcoded/a/a1/Ghost.wav/Ghost.wav.ogg": b"OggS" + b"\x03" * 200,
    "/images/b/b1/Wraith.ogg": b"OggS" + b"\x04" * 300,
    "/images/c/c1/Atronach.mp4": b"\x00\x00\x00\x18ftypmp42" + b"\x05" * 500,
    "/images/d/d1/Lore.pdf": b"%PDF-1.4" + b"\x06" * 100,
    "/images/e/e1/Song.mid": b"MThd" + b"\x07" * 50,
    "/images/transcoded/e/e1/Song.mid/Song.mid.ogg": b"OggS" + b"\x08" * 60,
}
ORIGINALS = {"Ghost.wav": "/images/a/a1/Ghost.wav", "Wraith.ogg": "/images/b/b1/Wraith.ogg",
             "Atronach.mp4": "/images/c/c1/Atronach.mp4", "Lore.pdf": "/images/d/d1/Lore.pdf",
             "Song.mid": "/images/e/e1/Song.mid"}


def audio(name, srcs, width=200):
    s = "".join(f'<source src="{u}" type="{t}"{" data-transcodekey=" + chr(34) + k + chr(34) if k else ""} '
                f'data-bandwidth="64000" />' for u, t, k in srcs)
    return (f'<div class="mediaContainer" style="width:{width}px"><audio id="mwe_player_0" controls="" '
            f'preload="none" style="width:{width}px" data-durationhint="2.1" data-mwtitle="{name}">'
            f'{s}</audio></div>')


def live_pages(host):
    g = f"//{host}/images"
    ghost = audio("Ghost.wav", [(f"{g}/transcoded/a/a1/Ghost.wav/Ghost.wav.ogg", 'audio/ogg; codecs=&quot;vorbis&quot;', "ogg"),
                                (f"{g}/a/a1/Ghost.wav", "audio/wav", None),
                                (f"{g}/transcoded/a/a1/Ghost.wav/Ghost.wav.mp3", "audio/mpeg", "mp3")])
    wraith = audio("Wraith.ogg", [(f"{g}/b/b1/Wraith.ogg", "audio/ogg", None)], 180)
    song = audio("Song.mid", [(f"{g}/e/e1/Song.mid", "audio/midi", None),
                              (f"{g}/transcoded/e/e1/Song.mid/Song.mid.ogg", "audio/ogg", "ogg")])
    payload = (f'<div class="mediaContainer" style="width:282px"><video poster="{g}/thumb/x.jpg" '
               f'controls="" style="width:282px;height:480px" data-durationhint="8" '
               f'data-mwtitle="Atronach.mp4"><source src="{g}/c/c1/Atronach.mp4" type="video/mp4" '
               f'data-width="352" data-height="600"/></video></div>')
    popup = (f'<div id="mwe_player_1" class="PopUpMediaTransform" style="width:117px;" '
             f'videopayload="{html.escape(payload)}"><img src="{g}/thumb/x.jpg"/>'
             f'<a href="{g}/c/c1/Atronach.mp4" title="Play media" target="new"><span class="play-btn-large">'
             f'<span class="mw-tmh-playtext">Play media</span></span></a></div>')
    return {
        "Arena:Ghost": f"<h2>Ghost<span class=\"mw-editsection\"><span>[</span>edit</span></span></h2>"
                       f"<p>Sound</p>{ghost}<p>Loot</p>",
        # the live page has a player the ZIM never had a slot for: it goes to the Media section
        "Online:Ahmat": f"<p>Greeting:</p>{wraith}<p>Farewell:</p>{wraith}<p>Song:</p>{song}"
                        f'<p>Read the <a href="{g}/d/d1/Lore.pdf">lore</a>.</p>',
        "Blades:Flame_Atronachs": f"<p>Gallery</p>{popup}",
    }


def zim_page(title, body):
    return (f"<!DOCTYPE html><html><head><meta charset=\"utf-8\"><title>{title}</title></head><body>"
            f"<h1>{title}</h1><div id=\"mw-content-text\">{body}</div>"
            f"<div class=\"mw-footer\">This article is issued from the wiki.</div></body></html>")


@pytest.fixture
def mediawiki():
    state = {"requests": [], "pages": None}

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            state["requests"].append(self.path)
            u = urllib.parse.urlsplit(self.path)
            if u.path == "/w/api.php":
                q = {k: v[0] for k, v in urllib.parse.parse_qs(u.query).items()}
                if q.get("action") == "parse":
                    title = q.get("page") or {"101": "Arena:Ghost", "102": "Online:Ahmat",
                                              "103": "Blades:Flame_Atronachs"}[q["oldid"]]
                    body = {"parse": {"revid": int(q.get("oldid", 1)), "text": state["pages"][title]}}
                elif q.get("prop") == "revisions":
                    rev = {"Arena:Ghost": 101, "Online:Ahmat": 102, "Blades:Flame_Atronachs": 103}
                    assert q["rvstart"] == "2026-12-01T23:59:59Z"
                    body = {"query": {"pages": [{"title": q["titles"],
                                                 "revisions": [{"revid": rev[q["titles"]]}]}]}}
                else:
                    pages = []
                    for t in q["titles"].split("|"):
                        n = t.split(":", 1)[1]
                        if n in ORIGINALS:
                            data = FILES[ORIGINALS[n]]
                            pages.append({"title": t, "imageinfo": [{
                                "url": f"{state['url']}{ORIGINALS[n]}", "size": len(data),
                                "sha1": hashlib.sha1(data).hexdigest(),
                                "mime": {"wav": "audio/wav", "ogg": "application/ogg", "mp4": "video/mp4",
                                         "pdf": "application/pdf", "mid": "audio/midi"}[n.rsplit(".", 1)[1]]}]})
                    body = {"query": {"pages": pages}}
                self._send(200, "application/json", json.dumps(body).encode())
            elif u.path in FILES:
                self._send(200, "application/octet-stream", FILES[u.path])
            else:
                self._send(404, "text/plain", b"no")

        def _send(self, code, ctype, data):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    host = f"127.0.0.1:{srv.server_address[1]}"
    state["url"] = f"http://{host}"
    state["host"] = host
    state["pages"] = live_pages(host)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield state
    srv.shutdown()


@pytest.fixture
def novid_zim(tmp_path, mediawiki):
    """What mwoffliner's novid leaves: empty wrappers, a pop-up with a local poster, a live PDF link."""
    g = f"//{mediawiki['host']}/images"
    pages = {
        "Arena:Ghost": "<h2>Ghost</h2><p>Sound</p><div class=\"mediaContainer\" style=\"width:200px\"></div><p>Loot</p>",
        "Online:Ahmat": "<p>Greeting:</p><div class=\"mediaContainer\" style=\"width:180px\"></div>"
                        "<p>Song:</p><div class=\"mediaContainer\" style=\"width:200px\"></div>"
                        f"<p>Read the <a href=\"{g}/d/d1/Lore.pdf\">lore</a>.</p>",
        "Blades:Flame_Atronachs": "<p>Gallery</p><div id=\"mwe_player_1\" class=\"PopUpMediaTransform\" "
                                  "style=\"width:117px;\"><img src=\"./_assets_/abc/x.jpg\"/>"
                                  f"<a href=\"{g}/c/c1/Atronach.mp4\" title=\"Play media\">"
                                  "<span class=\"play-btn-large\"><span class=\"mw-tmh-playtext\">Play media"
                                  "</span></span></a></div>",
        "Main_Page": "<p>Welcome</p>",
    }
    out = tmp_path / "novid.zim"
    c = Creator(str(out)).config_verbose(False)
    with c.set_mainpath("Main_Page") as c:
        for p, body in pages.items():
            c.add_item(_Item(p, p, "text/html", zim_page(p, body), front=True))
        c.add_item(_Item("_assets_/abc/x.jpg", "", "image/jpeg", b"\xff\xd8\xff" + b"0" * 20))
        for k, v in {"Name": "test_en_novid", "Title": "Test", "Date": "2026-12-01",
                     "Language": "eng", "Creator": "Test", "Publisher": "t", "Description": "t",
                     "Tags": "_pictures:yes;_videos:no;_details:yes",
                     "Scraper": "mwoffliner 2.1.1"}.items():
            c.add_metadata(k, v)
    return out


def _args(w, tmp_path, *extra):
    return ["--api", w["url"] + "/w/api.php", "--user-agent", UA, "--cache",
            str(tmp_path / "cache"), "--delay", "0", *extra]


def test_parsers_on_tmh_markup(mediawiki):
    pages = live_pages("h")
    es = live_embeds(pages["Arena:Ghost"])
    assert [(e.kind, e.form, e.width, e.name) for e in es] == [("audio", "container", 200, "Ghost.wav")]
    keep = choose_sources(es[0], ("mp3",))
    assert [s.transcode for s in keep] == [None, "mp3"]          # the WAV original plus MP3
    song = live_embeds(pages["Online:Ahmat"])[2]
    assert [s.transcode for s in choose_sources(song, ("mp3",))] == ["ogg"]   # MIDI: Ogg instead
    pop = live_embeds(pages["Blades:Flame_Atronachs"])
    assert [(e.kind, e.form, e.width, e.name) for e in pop] == [("video", "popup", 117, "Atronach.mp4")]
    vid = live_embeds(audio("V.mp4", [("//h/V.mp4", "video/mp4", None),
                                      ("//h/V.mp4.240p.webm", "video/webm", "240p.webm"),
                                      ("//h/V.mp4.480p.webm", "video/webm", "480p.webm")]).replace("audio", "video"))[0]
    for s, bw in zip(vid.sources, (1, 2, 3)):
        s.bandwidth = bw
    assert [s.transcode for s in choose_sources(vid, ("mp3",))] == ["480p.webm", None]   # WebM first


def test_alignment_survives_an_extra_live_player():
    live = live_pages("h")["Online:Ahmat"]
    zim = ("<p>Greeting:</p><div class=\"mediaContainer\" style=\"width:180px\"></div>"
           "<p>Song:</p><div class=\"mediaContainer\" style=\"width:200px\"></div>")
    pairs = align(zim_slots(zim), live_embeds(live))
    assert pairs == [(0, 0), (1, 2)]


def test_plan(novid_zim, mediawiki, tmp_path, capsys):
    assert main(["hydrate", "media", str(novid_zim), "--plan", *_args(mediawiki, tmp_path)]) == 0
    s = json.loads(capsys.readouterr().out)
    assert s["slots"] == 4 and s["live_players"] == 5 and s["paired"] == 4 and s["to_fallback"] == 1
    assert s["parsed_at"] == "2026-12-01T23:59:59Z"
    # the pop-up's own "Play media" link belongs to its player; only Lore.pdf is a link
    assert s["media_links"] == 1
    assert s["cached_files"] == 0 and s["estimated_new_mb"] == s["estimated_mb"]
    assert not any("/images/" in r and "api.php" not in r for r in mediawiki["requests"])


def test_hydrate_media(novid_zim, mediawiki, tmp_path):
    out = tmp_path / "out.zim"
    assert main(["hydrate", "media", str(novid_zim), str(out), *_args(mediawiki, tmp_path)]) == 0
    a = open_archive(out)
    ghost = read(a, "Arena:Ghost").decode()
    assert '<div class="mediaContainer" style="width:200px"><audio controls=""' in ghost
    assert ghost.index('src="_assets_/media/Ghost.wav"') < ghost.index('src="_assets_/media/Ghost.wav.mp3"')
    assert "Ghost.wav.ogg" not in ghost
    assert read(a, "_assets_/media/Ghost.wav") == FILES["/images/a/a1/Ghost.wav"]
    assert not a.has_entry_by_path("_assets_/media/Ghost.wav.ogg")

    ahmat = read(a, "Online:Ahmat").decode()
    assert ahmat.count("<audio") == 3                      # two slots and one in the Media section
    assert '<h2 id="zimrose-media">Media</h2>' in ahmat
    assert ahmat.index("zimrose-media") < ahmat.index("mw-footer")
    assert 'href="_assets_/media/Lore.pdf"' in ahmat
    assert a.get_entry_by_path("_assets_/media/Lore.pdf").get_item().mimetype == "application/pdf"
    assert 'src="_assets_/media/Song.mid.ogg"' in ahmat and 'src="_assets_/media/Song.mid"' not in ahmat

    blades = read(a, "Blades:Flame_Atronachs").decode()
    assert "PopUpMediaTransform" not in blades and "Play media" not in blades
    assert '<video controls="" preload="none" style="width:117px;height:auto" poster="./_assets_/abc/x.jpg"' in blades

    m = Manifest.load(Manifest.default_path(out))
    n = m.notes["hydrate_media"]
    assert n["inserted"] == 4 and n["fallback"] == 1 and n["links_rewritten"] == 1
    assert n["media_links"] == n["links_rewritten"] + n["links_without_files"]
    assert n["pages"]["Online:Ahmat"] == {"slots": 2, "live": 3, "inserted": 2, "fallback": 1,
                                          "left_empty": 0, "links": 1, "revid": 102}
    assert not n["failed_downloads"] and not n["sha1_differs"]
    assert sorted(m.metadata_edited) == ["Scraper", "Tags"]
    assert metadata_text(a, "Tags") == "_pictures:yes;_videos:yes;_details:yes"
    assert metadata_text(a, "Scraper") == f"mwoffliner 2.1.1 + zimrose {__version__}"
    assert compare(novid_zim, out, m).ok


def test_rerun_uses_the_cache(novid_zim, mediawiki, tmp_path):
    main(["hydrate", "media", str(novid_zim), str(tmp_path / "1.zim"), *_args(mediawiki, tmp_path)])
    before = len(mediawiki["requests"])
    main(["hydrate", "media", str(novid_zim), str(tmp_path / "2.zim"), *_args(mediawiki, tmp_path)])
    assert len(mediawiki["requests"]) == before


def test_page_filter_and_user_agent(novid_zim, mediawiki, tmp_path, capsys):
    assert main(["hydrate", "media", str(novid_zim), "--plan", "--page", "Arena:Ghost",
                 *_args(mediawiki, tmp_path)]) == 0
    assert json.loads(capsys.readouterr().out)["slots"] == 1
    bad = ["--api", mediawiki["url"] + "/w/api.php", "--user-agent", "nobody",
           "--cache", str(tmp_path / "c2")]
    assert main(["hydrate", "media", str(novid_zim), "--plan", *bad]) == 2


def test_popup_with_raw_payload_mwoffliner2():
    """mwoffliner 2.x keeps videopayload with raw < and > inside the quotes."""
    payload = ('<div class=&quot;mediaContainer&quot; style=&quot;width:282px&quot;><video '
               'data-mwtitle=&quot;A.mp4&quot;><source src=&quot;//h/a/A.mp4&quot;/></video></div>')
    doc = (f'<div class="thumb"><div id="mwe_player_0" class="PopUpMediaTransform" style="width:117px;" '
           f'videopayload="{payload}"><img src="./_assets_/x/A.mp4.jpg"/><a href="//h/a/A.mp4" '
           f'title="Play media"><span>Play media</span></a></div></div><p>after</p>')
    s = zim_slots(doc)
    assert [(x.form, x.name, x.width, x.poster_src) for x in s] == \
        [("popup", "A.mp4", 117, "./_assets_/x/A.mp4.jpg")]
    assert doc[s[0].end:].startswith("</div><p>after")


def test_max_mb_counts_only_files_not_yet_cached(novid_zim, mediawiki, tmp_path, capsys):
    tiny = ["--max-mb", "0.0001"]
    assert main(["hydrate", "media", str(novid_zim), str(tmp_path / "0.zim"),
                 *_args(mediawiki, tmp_path, *tiny)]) == 2
    assert "not yet in the cache" in capsys.readouterr().err
    assert main(["hydrate", "media", str(novid_zim), str(tmp_path / "1.zim"),
                 *_args(mediawiki, tmp_path)]) == 0
    capsys.readouterr()
    # everything is cached now: the same tiny cap no longer refuses, and the plan says so
    assert main(["hydrate", "media", str(novid_zim), "--plan", *_args(mediawiki, tmp_path)]) == 0
    s = json.loads(capsys.readouterr().out)
    assert s["cached_files"] == s["files"] and s["estimated_new_mb"] == 0
    assert main(["hydrate", "media", str(novid_zim), str(tmp_path / "2.zim"),
                 *_args(mediawiki, tmp_path, *tiny)]) == 0
    assert f"{s['files']} files: {s['files']} already in the cache, 0 to download" in capsys.readouterr().err


def test_counters_agree_when_links_are_left(novid_zim, mediawiki, tmp_path, capsys):
    """A link whose file fails is counted as left, so the counts still add up (F16)."""
    lore = f"//{mediawiki['host']}/images/d/d1/Lore.pdf"
    from zimrose.hydrate import media
    real = media.WikiClient.download

    def download(self, url, dest, **kw):
        if url.endswith("Lore.pdf"):
            raise media.ZimRoseError(f"HTTP 404 for {url}")
        return real(self, url, dest, **kw)

    media.WikiClient.download = download
    try:
        out = tmp_path / "out.zim"
        assert main(["hydrate", "media", str(novid_zim), str(out), *_args(mediawiki, tmp_path)]) == 0
    finally:
        media.WikiClient.download = real
    err = capsys.readouterr().err
    assert "1 links to media files on the file hosts, on 1 pages" in err
    n = Manifest.load(Manifest.default_path(out)).notes["hydrate_media"]
    assert (n["media_links"], n["links_rewritten"], n["links_without_files"]) == (1, 0, 1)
    assert lore in read(open_archive(out), "Online:Ahmat").decode()

"""Build a small synthetic ZIM shaped like an mwoffliner capture.

The ZIM is made from scratch, so tests never depend on a real wiki or on
captured content. It carries what ZimRose commands act on:

* articles with a main page, internal links, a redirect and the
  mwoffliner per-article footer ("This article is issued from ...");
* thumbnails under ``_assets_/`` with ``srcset`` and a link to the file page,
  a still PNG, an animated GIF and a JPEG;
* a stylesheet and a script under ``_mw_/``;
* a sortable table, a collapsible block and an element with a hover title;
* a full metadata set and a 48x48 illustration.

:func:`build_zimit_zim` writes a second, smaller ZIM shaped like a zimit
(warc2zim) capture instead: entry paths that start with the host, a main page
on a query-string path with the replay bootstrap, a third-party script, and a
page that refers to an image the capture lacks.

Faults can be switched on to give the inspect commands something to find:
``broken-link`` (an internal link to a missing entry) and ``local-host``
(a reference to a local development host left in a page).

Run it directly to write one::

    python -m zimrose.testing.synthzim out.zim [--faults broken-link,local-host]
"""

from __future__ import annotations

import argparse
import io
from dataclasses import dataclass, field
from pathlib import Path

from libzim.writer import Creator, Hint, Item, StringProvider
from PIL import Image, ImageDraw

from zimrose import __version__

FAULTS = ("broken-link", "local-host")

SITE = "Synthetic Wiki"
LIVE = "https://wiki.example.org"
LICENCE = ("CC BY-SA 4.0", "https://creativecommons.org/licenses/by-sa/4.0/")

# path -> (title, body html). Bodies use {img:<name>} placeholders.
ARTICLES: dict[str, tuple[str, str]] = {
    "Main_Page": (
        "Main Page",
        "<p>Welcome to the <a href=\"Rose\">Rose</a> wiki. See also "
        "<a href=\"Grafting\">grafting</a> and <a href=\"Pruning\">pruning</a>.</p>"
        "{img:Rose.jpg}",
    ),
    "Rose": (
        "Rose",
        "<p>A rose is a woody perennial. <a href=\"Grafting\">Grafting</a> joins a "
        "scion onto a rootstock.</p>{img:Rose.jpg}{img:Rose_diagram.png}"
        "<table class=\"wikitable sortable\"><tr><th>Name</th><th>Colour</th></tr>"
        "<tr><td>Alba</td><td>white</td></tr><tr><td>Gallica</td><td>red</td></tr></table>"
        "<p>Class: <span class=\"rose-class\" title=\"Old garden rose\">OGR</span></p>",
    ),
    "Grafting": (
        "Grafting",
        "<p>Grafting joins two plants. Back to the <a href=\"Rose\">rose</a>.</p>"
        "{img:Bud_union.gif}",
    ),
    "Pruning": (
        "Pruning",
        "<p>Pruning removes dead wood. <a href=\"Main_Page\">Main page</a>.</p>"
        "<div class=\"mw-collapsible\"><p>Collapsible detail.</p></div>",
    ),
}

REDIRECTS = {"Roses": ("Roses", "Rose")}

# name -> (full size, thumbnail width)
IMAGES = {
    "Rose.jpg": ((1200, 900), 220),
    "Rose_diagram.png": ((800, 600), 200),
    "Bud_union.gif": ((240, 240), 120),
}


@dataclass
class SynthSpec:
    """What to put in the synthetic ZIM."""

    name: str = "synthetic_en"
    title: str = SITE
    language: str = "eng"
    date: str = "2026-12-04"
    faults: tuple[str, ...] = ()
    extra_metadata: dict[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        unknown = set(self.faults) - set(FAULTS)
        if unknown:
            raise ValueError(f"unknown faults {sorted(unknown)}; known: {FAULTS}")


class _Item(Item):
    def __init__(self, path: str, title: str, mimetype: str, content: bytes | str,
                 front: bool = False, compress: bool = True) -> None:
        super().__init__()
        self._path, self._title, self._mime = path, title, mimetype
        self._content = content.encode() if isinstance(content, str) else content
        self._hints = {Hint.FRONT_ARTICLE: front, Hint.COMPRESS: compress}

    def get_path(self) -> str:
        return self._path

    def get_title(self) -> str:
        return self._title

    def get_mimetype(self) -> str:
        return self._mime

    def get_contentprovider(self) -> StringProvider:
        return StringProvider(self._content)

    def get_hints(self) -> dict:
        return self._hints


def _picture(size: tuple[int, int], seed: int) -> Image.Image:
    w, h = size
    im = Image.new("RGB", size, (250 - seed * 30, 235, 230))
    d = ImageDraw.Draw(im)
    for i in range(6):
        r = (min(w, h) // 3) * (6 - i) // 6
        d.ellipse((w // 2 - r, h // 2 - r, w // 2 + r, h // 2 + r),
                  fill=(200 - i * 25, 30 + i * 10, 60 + seed * 20))
    return im


def _encode(name: str, size: tuple[int, int], seed: int) -> bytes:
    buf = io.BytesIO()
    if name.endswith(".gif"):
        frames = [_picture(size, (seed + k) % 4).convert("P") for k in range(4)]
        frames[0].save(buf, "GIF", save_all=True, append_images=frames[1:],
                       duration=200, loop=0)
    elif name.endswith(".png"):
        _picture(size, seed).save(buf, "PNG")
    else:
        _picture(size, seed).save(buf, "JPEG", quality=85)
    return buf.getvalue()


def _mime(name: str) -> str:
    return {"gif": "image/gif", "png": "image/png"}.get(name.rsplit(".", 1)[-1], "image/jpeg")


def _thumb_path(name: str, width: int) -> str:
    return f"_assets_/thumb/{width}px-{name}"


def _img_html(name: str) -> str:
    (fw, fh), tw = IMAGES[name]
    th = round(fh * tw / fw)
    return (
        f"<figure class=\"mw-default-size\"><a href=\"{LIVE}/wiki/File:{name}\">"
        f"<img src=\"./{_thumb_path(name, tw)}\" width=\"{tw}\" height=\"{th}\" "
        f"data-file-width=\"{fw}\" data-file-height=\"{fh}\" alt=\"{name}\"></a>"
        f"<figcaption>{name}</figcaption></figure>"
    )


def _page(path: str, title: str, body: str, spec: SynthSpec) -> str:
    for name in IMAGES:
        body = body.replace("{img:" + name + "}", _img_html(name))
    if path == "Grafting" and "broken-link" in spec.faults:
        body += "<p>See <a href=\"Budding\">budding</a>.</p>"
    if path == "Pruning" and "local-host" in spec.faults:
        body += "<p><a href=\"http://localhost:8080/index.php?title=Pruning\">edit</a></p>"
    footer = (
        f"<div class=\"mw-footer\">This article is issued from "
        f"<a href=\"{LIVE}/wiki/{path}\">{spec.title}</a>. The text is licensed by "
        f"<a href=\"{LICENCE[1]}\">{LICENCE[0]}</a>.</div>"
    )
    return (
        "<!DOCTYPE html><html><head><meta charset=\"utf-8\">"
        f"<title>{title}</title>"
        "<link rel=\"stylesheet\" href=\"./_mw_/style.css\">"
        "<script src=\"./_mw_/script.js\"></script></head>"
        f"<body><h1>{title}</h1><div id=\"mw-content-text\">{body}</div>{footer}</body></html>"
    )


def build_synthetic_zim(out: str | Path, spec: SynthSpec | None = None) -> Path:
    """Write the synthetic ZIM to ``out`` and return its path."""
    spec = spec or SynthSpec()
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    if out.exists():
        out.unlink()

    icon = io.BytesIO()
    _picture((48, 48), 0).save(icon, "PNG")

    creator = Creator(str(out)).config_verbose(False).config_indexing(True, spec.language)
    with creator.set_mainpath("Main_Page") as c:
        for path, (title, body) in ARTICLES.items():
            c.add_item(_Item(path, title, "text/html", _page(path, title, body, spec), front=True))
        for path, (title, target) in REDIRECTS.items():
            c.add_redirection(path, title, target, {Hint.FRONT_ARTICLE: True})
        for seed, (name, ((fw, fh), tw)) in enumerate(IMAGES.items()):
            th = round(fh * tw / fw)
            c.add_item(_Item(_thumb_path(name, tw), name, _mime(name),
                             _encode(name, (tw, th), seed), compress=False))
        c.add_item(_Item("_mw_/style.css", "", "text/css",
                         "body{font-family:sans-serif}.mw-footer{font-size:small}"))
        c.add_item(_Item("_mw_/script.js", "", "application/javascript",
                         "/* no MediaWiki modules in this capture */"))

        metadata = {
            "Name": spec.name,
            "Title": spec.title,
            "Creator": spec.title,
            "Publisher": "openZIM",
            "Date": spec.date,
            "Description": "A synthetic wiki about roses, for tests",
            "LongDescription": "Built from scratch by zimrose.testing; no real content.",
            "Language": spec.language,
            "Source": LIVE + "/",
            "Tags": "_pictures:yes;_videos:no;_details:yes;_ftindex:yes",
            "Scraper": f"zimrose {__version__}",
        }
        metadata.update(spec.extra_metadata)
        for key, value in metadata.items():
            c.add_metadata(key, value)
        c.add_metadata("Illustration_48x48@1", icon.getvalue(), "image/png")
    return out


ZIMIT_HOST = "www.example.org"
ZIMIT_MAIN = ZIMIT_HOST + "/app/?sound=1"
ZIMIT_MISSING_IMAGE = ZIMIT_HOST + "/app/img/missing.png"


def _zimit_page(path: str, title: str, body: str, marker: str = "") -> str:
    depth = path.count("/")
    up = "../" * depth
    if marker:  # warc2zim 2.4 and later
        q = path.replace("'", "\\'")
        boot = (
            "<!-- WB Insert --><script>"
            "const current_url = window.location.href;"
            f"const path = '{q}'.startsWith(wombatSetup.REPLAY_MARKER)"
            f" ? '{q}'.slice(wombatSetup.REPLAY_MARKER.length) : '{q}';"
            "const wbinfo = wombatSetup.getWombatInfo(current_url, 'example.org', 'https',"
            " 'https://example.org/', current_url.substring(0, current_url.length - path.length));"
            "</script><!-- End WB Insert -->"
        )
    else:
        boot = (
            "<!-- WB Insert --><script>"
            "var current_url = window.location.href;"
            f"wombatSetup(current_url.substring(0, current_url.length - (\"{path}\".length)));"
            "</script><!-- End WB Insert -->"
        )
    return (
        "<!DOCTYPE html><html><head><meta charset=\"utf-8\">"
        f"<title>{title}</title>{boot}"
        f"<script src=\"{up}_zim_static/wombat.js\"></script>"
        # warc2zim percent-encodes the query of a rewritten URL
        f"<script async src=\"{up}{marker}www.googletagmanager.com/gtag/js%3Fid=G-TEST\"></script>"
        f"</head><body>{body}</body></html>"
    )


def build_zimit_zim(out: str | Path, marker: str = "") -> Path:
    """Write a small ZIM shaped like a zimit capture and return its path.

    ``marker="-/"`` gives warc2zim 2.4's layout, every captured path after the
    replay marker; the default gives the earlier one, paths starting with the
    host. The ``ZIMIT_*`` constants are the paths without the marker.
    """
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    if out.exists():
        out.unlink()
    png = io.BytesIO()
    _picture((64, 64), 1).save(png, "PNG")
    m = marker
    pages = {
        m + ZIMIT_MAIN: ("Example app", "<h1>App</h1><img src=\"img/present.png\">"
                     "<img src=\"img/missing.png\"><a href=\"about.html\">About</a>"),
        m + ZIMIT_HOST + "/app/about.html": ("About", "<p>About the app.</p>"
                                         "<a href=\"./%3Fsound=1\">Back</a>"),
    }
    creator = Creator(str(out)).config_verbose(False).config_indexing(True, "eng")
    with creator.set_mainpath(m + ZIMIT_MAIN) as c:
        for path, (title, body) in pages.items():
            c.add_item(_Item(path, title, "text/html", _zimit_page(path, title, body, m), front=True))
        c.add_item(_Item(m + ZIMIT_HOST + "/app/img/present.png", "", "image/png", png.getvalue(),
                         compress=False))
        c.add_item(_Item("_zim_static/wombat.js", "", "text/javascript", "/* replay */"))
        c.add_item(_Item(m + "www.googletagmanager.com/gtag/js?id=G-TEST", "", "text/javascript",
                         "/* tracker */"))
        c.add_item(_Item(m + "www.googletagmanager.com/gtm.js", "", "text/javascript", "/* tracker */"))
        c.add_redirection("index", "Index", m + ZIMIT_MAIN, {Hint.FRONT_ARTICLE: False})
        for key, value in {"Name": "example_app_en", "Title": "Example app",
                           "Creator": "Example", "Publisher": "openZIM",
                           "Date": "2026-12-04", "Description": "A zimit-shaped test capture",
                           "Language": "eng", "Scraper": "zimit (synthetic)"}.items():
            c.add_metadata(key, value)
        c.add_metadata("Illustration_48x48@1", _icon(), "image/png")
    return out


ZIMIT_WIKI = "wiki.example.org"
ZIMIT_CDN = "static.example.net"


def zimit_wiki_images(marker: str = "") -> dict[str, str]:
    """The image entry paths of :func:`build_zimit_wiki_zim`, by file name."""
    m = marker
    return {
        # MediaWiki's thumbnail URL with a cache-busting query, on the wiki's host
        "Rose.jpg": m + ZIMIT_WIKI + "/images/thumb/a/ab/Rose.jpg/220px-Rose.jpg?5f3e",
        # a Fandom-style CDN URL: the file name, then a scaling recipe
        "Rose_diagram.png": (m + ZIMIT_CDN + "/rosewiki/images/c/cd/Rose_diagram.png/revision/"
                             "latest/scale-to-width-down/200?cb=20260101"),
        # an unhashed upload path on the wiki's host
        "Bud_union.gif": m + ZIMIT_WIKI + "/images/120px-Bud_union.gif",
    }


def build_zimit_wiki_zim(out: str | Path, marker: str = "-/", tags: str | None = None) -> Path:
    """Write a zimit capture of a MediaWiki wiki and return its path.

    Its images are :data:`IMAGES` at thumbnail size, on two hosts and in three
    URL shapes (:func:`zimit_wiki_images`); one is inside a link to its file
    page. The replay files under ``_zim_static/`` include an image that is
    not an article image. ``tags`` sets the Tags metadata.
    """
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    if out.exists():
        out.unlink()
    from zimrose.zimio import relative_href

    m = marker
    imgs = zimit_wiki_images(m)
    page = m + ZIMIT_WIKI + "/wiki/Rose"
    main = m + ZIMIT_WIKI + "/wiki/Main_Page"

    def img(name: str, here: str) -> str:
        (fw, fh), tw = IMAGES[name]
        th = round(fh * tw / fw)
        src = relative_href(here, imgs[name])
        return (f"<img src=\"{src}\" width=\"{tw}\" height=\"{th}\" alt=\"{name}\">")

    bodies = {
        main: ("Main Page", "<p>The <a href=\"Rose\">rose</a> wiki.</p>" + img("Rose.jpg", main)),
        page: ("Rose", "<a href=\"File:Rose.jpg\" class=\"image\">" + img("Rose.jpg", page) + "</a>"
               + img("Rose_diagram.png", page) + img("Bud_union.gif", page)
               + f"<img src=\"{relative_href(page, '_zim_static/logo.png')}\" width=\"24\">"),
    }
    creator = Creator(str(out)).config_verbose(False).config_indexing(True, "eng")
    with creator.set_mainpath(main) as c:
        for path, (title, body) in bodies.items():
            c.add_item(_Item(path, title, "text/html", _zimit_page(path, title, body, m), front=True))
        for seed, (name, ((fw, fh), tw)) in enumerate(IMAGES.items()):
            th = round(fh * tw / fw)
            c.add_item(_Item(imgs[name], "", _mime(name), _encode(name, (tw, th), seed),
                             compress=False))
        c.add_item(_Item("_zim_static/wombat.js", "", "text/javascript", "/* replay */"))
        c.add_item(_Item("_zim_static/logo.png", "", "image/png", _icon(), compress=False))
        meta = {"Name": "rosewiki_en", "Title": "Rose wiki", "Creator": "Rose wiki",
                "Publisher": "openZIM", "Date": "2026-12-04",
                "Description": "A zimit-shaped capture of a wiki", "Language": "eng",
                "Scraper": "warc2zim 2.4.0 + zimit 3.2.0"}
        if tags is not None:
            meta["Tags"] = tags
        for key, value in meta.items():
            c.add_metadata(key, value)
        c.add_metadata("Illustration_48x48@1", _icon(), "image/png")
    return out


def _icon() -> bytes:
    b = io.BytesIO()
    _picture((48, 48), 2).save(b, "PNG")
    return b.getvalue()


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Write a small synthetic mwoffliner-style ZIM.")
    p.add_argument("out", help="path of the ZIM to write")
    p.add_argument("--faults", default="", help=f"comma-separated, from {', '.join(FAULTS)}")
    p.add_argument("--zimit", action="store_true", help="write the zimit-shaped ZIM instead")
    p.add_argument("--marker", action="store_true",
                   help="with --zimit: warc2zim 2.4's layout, paths after the -/ replay marker")
    a = p.parse_args(argv)
    faults = tuple(f for f in a.faults.split(",") if f)
    if a.zimit:
        path = build_zimit_zim(a.out, "-/" if a.marker else "")
    else:
        path = build_synthetic_zim(a.out, SynthSpec(faults=faults))
    print(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

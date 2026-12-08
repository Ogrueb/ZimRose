# Using ZimRose from Python

Your own scripts can build on ZimRose; ZimRose never imports them. The
stable parts are `zimrose.zimio`, `zimrose.wiki` and the viewer template.

## A pass with a manifest

```python
from zimrose.zimio import CopyPass

with CopyPass("base.zim", "out.zim") as p:       # manifest: out.zim.manifest.json
    p.replace("Main_Page", new_html)             # bytes, str, a Path, or a callable
    p.add("_extra_/notes.html", html, "text/html", title="Notes", front=True)
    p.add_redirect("Notes", "_extra_/notes.html", "Notes")
    p.remove("Broken_capture")
    p.set_metadata("Description", "A shorter description")
    p.set_illustration(png_bytes)                # 48x48 PNG
    p.set_main_path("Main_Page")

    @p.transform                                 # every copied item goes through it
    def fix(entry):
        if entry.mimetype.startswith("text/html") and b"old" in entry.content:
            return entry.content.replace(b"old", b"new")
        return None                              # unchanged
```

Leaving the block writes the ZIM (through a `.part` file, renamed when
complete) and the manifest, which `zimrose inspect changes` checks against.
The pass keeps paths, titles, mimetypes, front-article flags, redirects,
metadata, all illustrations and the main page, and indexes the output when
the base had a full-text index, in the base's language.

`zimrose.zimio` also has `open_archive`, `iter_entries`, `front_paths`,
`main_path`, `read`, `metadata`, `language`, `relative_href`,
`resolve_href`, `Manifest` and `ZimRoseError`.

A pass that adds content can call `p.mark_hydrated(pictures=..., videos=...)`
to record it the way the hydrate commands do: ZimRose appended to `Scraper`,
and `_pictures:no` or `_videos:no` in `Tags` turned to yes.

On Windows a write expected to exceed 2 GiB is refused, because libzim
writes such files corrupt there; run the Docker image instead.
(`ZIMROSE_ALLOW_LARGE_WINDOWS_WRITE=1` lifts the guard, for testing a
libzim fix.)

## The polite wiki client

```python
from zimrose.wiki import WikiClient

wiki = WikiClient("https://wiki.example.org/w/api.php",
                  "MyArchive/1.0 (you@example.org)", delay=1.5)
info = wiki.imageinfo(["Rose.jpg", "Bud union.gif"])  # name -> imageinfo dict
data = wiki.api({"action": "query", "meta": "siteinfo"})
wiki.download(info["Rose.jpg"]["url"], "cache/rose.jpg")
```

## The viewer template

```python
from zimrose.graft.viewer import VIEWER, render_viewer

page = render_viewer("Rose.jpg", "../../_assets_/full/Rose.jpg")
```

`VIEWER` is the raw template for `str.format(name=..., img=...)`.

## Tests

`zimrose.testing.build_synthetic_zim(path, SynthSpec(...))` writes a small
mwoffliner-shaped ZIM to test your own passes against, and
`zimrose.testing.build_zimit_zim(path)` a zimit-shaped one (paths that start
with the host, a main page on a query-string path, a third-party script);
`build_zimit_zim(path, marker="-/")` gives warc2zim 2.4's layout, with every
captured path after the replay marker. Both are also available as
`python -m zimrose.testing.synthzim OUT.zim [--zimit [--marker]]`.

For zimit ZIMs, `zimrose.zimio.zimit_marker(archive)` tells which layout a
ZIM uses (`"-/"` or `""`) and `strip_marker(path)` gives a path that starts
with the host. `is_zimit(archive)` tells a zimit capture from other ZIMs,
and `image_scope(archive)` gives where its article images live, as a path
prefix and an exclude pattern. `build_zimit_wiki_zim(path)` in
`zimrose.testing` writes a zimit capture of a small wiki with images on two
hosts, for testing image commands.

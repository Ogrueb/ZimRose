"""``zimrose graft viewer``: a full-size image viewer page for article images.

Each article image gets a viewer page at ``_viewer_/<image path>.html`` that
shows the largest copy the ZIM holds: the original under ``_assets_/full/``
when ``zimrose hydrate images --mode full`` added one, otherwise the image
itself. The page has Back, Invert image and Original file controls, and
cancels the Kiwix Android app's night-mode inversion so images do not open
inverted there. Clicking the image toggles between fit-to-screen and
actual size.

Article images are linked to their viewer page:

* an image with no link around it is wrapped in one;
* an image inside a link to its wiki file page (``File:`` or ``Image:``,
  ``--file-link``) has that link pointed at the viewer instead;
* an image inside any other link keeps it, because it leads somewhere
  else on purpose (an icon linking to its article, say);
* images inside an element with a ``--skip-class`` class are left alone.

Running the command again on its own output refreshes the viewer pages from
the current template and links nothing twice.

The template is :data:`VIEWER` (``zimrose/data/viewer.html``); code outside
ZimRose can use :func:`render_viewer` to make the same page.
"""

from __future__ import annotations

import argparse
import html
import posixpath
import re
import sys
from dataclasses import dataclass, field
from importlib import resources

from zimrose.wiki import file_name_candidates
from zimrose.zimio import (CopyPass, EntryView, ZimRoseError, image_scope, iter_entries,
                           relative_href, resolve_href)

VIEWER = resources.files("zimrose").joinpath("data/viewer.html").read_text(encoding="utf-8")
"""The viewer page template, for ``str.format(name=..., img=...)``."""

MARKER = b'id="inv"'
LINK_CLASS = "zimrose-viewer"

_TAG = re.compile(r"<(/?)([A-Za-z][A-Za-z0-9-]*)((?:[^>\"']|\"[^\"]*\"|'[^']*')*)>", re.S)
_ATTR = re.compile(r"""([^\s=/>]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+)))?""")
_VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param",
         "source", "track", "wbr"}
_SKIP_CONTENT = {"script", "style", "template", "noscript"}


def render_viewer(name: str, img: str) -> str:
    """The viewer page for an image called ``name`` at relative URL ``img``."""
    return VIEWER.format(name=html.escape(name, quote=True), img=html.escape(img, quote=True))


def attrs(tag_body: str) -> dict[str, str]:
    out = {}
    for m in _ATTR.finditer(tag_body):
        v = m.group(2) if m.group(2) is not None else m.group(3) if m.group(3) is not None else m.group(4)
        out.setdefault(m.group(1).lower(), html.unescape(v) if v is not None else "")
    return out


@dataclass
class _Open:
    name: str
    start: int
    end: int
    attrs: dict[str, str]


@dataclass
class ViewerOptions:
    prefix: str | tuple[str, ...] | None = None
    """Image paths start with this, or one of these. None: found from the ZIM,
    ``_assets_/`` for mwoffliner and every captured host for zimit."""
    exclude: str | None = None
    """Regular expression of image paths to leave out (with prefix None: ``^_``
    for zimit)."""
    full_prefix: str = "_assets_/full/"
    viewer_prefix: str = "_viewer_/"
    file_link: str = r"(?:^|[/:])(?:File|Image):"
    skip_classes: tuple[str, ...] = ()
    min_width: int = 0
    min_display_width: int = 0
    drop_lazy: bool = False
    link_class: str = LINK_CLASS
    pages: str = r"^[^_]"

    def prefixes(self) -> tuple[str, ...]:
        if self.prefix is None:
            return ("_assets_/",)
        return (self.prefix,) if isinstance(self.prefix, str) else tuple(self.prefix)

    def is_image_path(self, path: str) -> bool:
        if not path.startswith(self.prefixes()):
            return False
        if path.startswith((self.full_prefix, self.viewer_prefix)):
            return False
        return not (self.exclude and re.search(self.exclude, path))

    def for_archive(self, archive) -> ViewerOptions:
        """These options with the image scope filled in from the ZIM when not given."""
        import dataclasses

        if self.prefix is not None:
            return self
        prefix, exclude = image_scope(archive)
        return dataclasses.replace(self, prefix=prefix,
                                   exclude=self.exclude if self.exclude is not None else exclude)


@dataclass
class _Image:
    path: str
    viewer: str
    target: str
    name: str


@dataclass
class _State:
    images: dict[str, _Image] = field(default_factory=dict)
    rewritten: int = 0
    wrapped: int = 0
    repointed: int = 0


def _image_entries(archive, o: ViewerOptions):
    """Image entries usable from a viewer, and the largest copy of each file name."""
    from zimrose.hydrate.images import image_size

    images, full = {}, {}
    for e in iter_entries(archive):
        if e.is_redirect:
            continue
        if e.path.startswith(o.full_prefix):
            full[posixpath.basename(e.path)] = e.path
        elif o.is_image_path(e.path):
            it = e.get_item()
            if it.mimetype.startswith("image/"):
                images[e.path] = it.mimetype
    sizes = {}

    def size(path):
        if path not in sizes:
            sizes[path] = image_size(bytes(archive.get_entry_by_path(path).get_item().content))
        return sizes[path]

    return images, full, size


def rewrite_page(page: str, text: str, o: ViewerOptions, lookup) -> tuple[str, int, int]:
    """Link the images of one HTML page to their viewer pages.

    ``lookup(asset_path, img_attrs)`` returns the viewer path for an image, or
    None to leave it alone. Returns the new text and the counts of images
    wrapped and links repointed.
    """
    file_link = re.compile(o.file_link)
    skip = set(o.skip_classes)
    stack: list[_Open] = []
    edits: list[tuple[int, int, str]] = []
    wrapped = repointed = 0
    skip_until = None
    for m in _TAG.finditer(text):
        closing, name = m.group(1) == "/", m.group(2).lower()
        if skip_until:
            if closing and name == skip_until:
                skip_until = None
            continue
        if closing:
            for i in range(len(stack) - 1, -1, -1):
                if stack[i].name == name:
                    del stack[i:]
                    break
            continue
        if name in _SKIP_CONTENT:
            skip_until = name
            continue
        a = attrs(m.group(3))
        if name != "img":
            if name not in _VOID and not m.group(3).rstrip().endswith("/"):
                stack.append(_Open(name, m.start(), m.end(), a))
            continue
        asset = resolve_href(page, a.get("src", ""))
        if not asset or not o.is_image_path(asset):
            continue
        if skip and any(skip & set(el.attrs.get("class", "").split()) for el in stack):
            continue
        viewer = lookup(asset, a)
        if not viewer:
            continue
        href = relative_href(page, viewer)
        link = next((el for el in reversed(stack) if el.name == "a"), None)
        if link is not None:
            old = link.attrs.get("href", "")
            if resolve_href(page, old) == viewer:
                continue  # already linked to its viewer
            if not file_link.search(old):
                continue  # a link to somewhere else: keep it
            tag = text[link.start:link.end]
            new = _set_attr(tag, "href", href)
            edits.append((link.start, link.end, new))
            link.attrs["href"] = href
            repointed += 1
            continue
        img = m.group(0)
        if o.drop_lazy:
            img = re.sub(r'\sloading=(["\'])lazy\1', "", img)
        edits.append((m.start(), m.end(),
                      f'<a class="{o.link_class}" href="{html.escape(href)}">{img}</a>'))
        wrapped += 1
    if not edits:
        return text, 0, 0
    out, pos = [], 0
    for s, e, new in sorted(set(edits)):
        if s < pos:
            continue
        out.append(text[pos:s])
        out.append(new)
        pos = e
    out.append(text[pos:])
    return "".join(out), wrapped, repointed


def _set_attr(tag: str, name: str, value: str) -> str:
    rx = re.compile(rf"""(\s{name}\s*=\s*)("[^"]*"|'[^']*'|[^\s>]+)""", re.I)
    if rx.search(tag):
        return rx.sub(lambda m: f'{m.group(1)}"{html.escape(value)}"', tag, count=1)
    return tag[:-1] + f' {name}="{html.escape(value)}">'


_NAME_RX = re.compile(r'<span>(.*?)</span><button type="button" id="inv">', re.S)
_IMG_RX = re.compile(r'<a href="([^"]*)">Original file</a>')


def graft_viewer(base, out, *, options: ViewerOptions | None = None, manifest=None,
                 log=print):
    """Write ``out``: ``base`` with viewer pages added and article images linked to them."""
    o = options or ViewerOptions()
    pages_rx = re.compile(o.pages)
    p = CopyPass(base, out, manifest=manifest)
    a = p.archive
    o = o.for_archive(a)
    images, full, size = _image_entries(a, o)
    state = _State()

    def lookup(asset: str, img_attrs: dict) -> str | None:
        if asset not in images:
            return None
        if o.min_display_width:
            try:
                shown = int(img_attrs.get("width") or 0)
            except ValueError:
                shown = 0
            if 0 < shown < o.min_display_width:
                return None
        if o.min_width:
            try:
                declared = int(img_attrs.get("data-file-width") or 0)
            except ValueError:
                declared = 0
            wh = size(asset)
            if max(declared, wh[0] if wh else 0) < o.min_width:
                return None
        got = state.images.get(asset)
        if got:
            return got.viewer
        names = file_name_candidates(asset)
        target = asset
        name = next((n for n in names if not re.match(r"\d+px-", n)), names[0])
        for n in names:
            if n in full:
                target, name = full[n], n
                break
        vp = o.viewer_prefix + asset + ".html"
        state.images[asset] = _Image(asset, vp, target, name.replace("_", " "))
        return vp

    def is_page(path: str, mimetype: str) -> bool:
        return (mimetype.startswith("text/html") and not path.startswith(o.viewer_prefix)
                and bool(pages_rx.search(path)))

    # Pass 1: read the pages to learn which images get a viewer page, and
    # refresh viewer pages a previous run made.
    refreshed = 0
    for e in iter_entries(a):
        if e.is_redirect:
            continue
        it = e.get_item()
        if e.path.startswith(o.viewer_prefix):
            data = bytes(it.content)
            if MARKER in data:
                t = data.decode("utf-8", "replace")
                n, g = _NAME_RX.search(t), _IMG_RX.search(t)
                if n and g:
                    new = VIEWER.format(name=n.group(1), img=g.group(1))
                    if new != t:
                        p.replace(e.path, new.encode("utf-8"))
                        refreshed += 1
            continue
        if is_page(e.path, it.mimetype):
            t = bytes(it.content).decode("utf-8", "replace")
            if "<img" in t:
                rewrite_page(e.path, t, o, lookup)

    for img in state.images.values():
        page = render_viewer(img.name, relative_href(img.viewer, img.target)).encode("utf-8")
        if a.has_entry_by_path(img.viewer):
            if MARKER not in bytes(a.get_entry_by_path(img.viewer).get_item().content):
                raise ZimRoseError(f"{img.viewer} exists and is not a viewer page")
            p.replace(img.viewer, page)
        else:
            p.add(img.viewer, page, "text/html")

    # Pass 2: the copy, linking images as each page goes by.
    @p.transform
    def link_images(e: EntryView):
        if not is_page(e.path, e.mimetype):
            return None
        text = e.text()
        if "<img" not in text:
            return None
        new, w, r = rewrite_page(e.path, text, o, lookup)
        if new == text:
            return None
        state.rewritten += 1
        state.wrapped += w
        state.repointed += r
        return new.encode("utf-8")

    p.notes["graft_viewer"] = notes = {}
    m = p.run()
    notes.update({
        "pages_rewritten": state.rewritten, "images_wrapped": state.wrapped,
        "links_repointed": state.repointed, "viewer_pages": len(state.images),
        "using_full_original": sum(1 for i in state.images.values() if i.target != i.path),
        "refreshed": refreshed})
    m.notes["graft_viewer"] = notes
    m.save(p.manifest_path)
    log(f"viewer: {notes}")
    return m


# --------------------------------------------------------------------------- CLI


def add_arguments(sp: argparse.ArgumentParser) -> None:
    sp.add_argument("base", help="the ZIM to read")
    sp.add_argument("out", help="the ZIM to write")
    sp.add_argument("--manifest", help="where to write the manifest (default: OUT.manifest.json)")
    sp.add_argument("--prefix", action="append", default=None,
                    help="image paths start with this (repeatable; default: _assets_/ for "
                    "mwoffliner, every captured host for zimit). A value starting with - "
                    "such as -/host/ can be given with or without =")
    sp.add_argument("--exclude", help="regular expression of image paths to leave alone "
                    "(default for zimit: ^_, the ZIM's own files)")
    sp.add_argument("--full-prefix", default="_assets_/full/",
                    help="where hydrate images --mode full put originals")
    sp.add_argument("--viewer-prefix", default="_viewer_/", help="where viewer pages go")
    sp.add_argument("--file-link", default=ViewerOptions.file_link,
                    help="regular expression for links to a wiki file page, which are "
                    "pointed at the viewer instead")
    sp.add_argument("--skip-class", action="append", default=[],
                    help="leave images inside an element with this class alone (repeatable)")
    sp.add_argument("--min-width", type=int, default=0,
                    help="no viewer for images narrower than this many pixels")
    sp.add_argument("--min-display-width", type=int, default=0,
                    help="no viewer link for images shown narrower than this (their width "
                    "attribute), such as icons")
    sp.add_argument("--drop-lazy", action="store_true",
                    help="remove loading=lazy from the images it links")
    sp.add_argument("--pages", default=ViewerOptions.pages,
                    help="regular expression of article paths to process (default: paths "
                    "not starting with _)")


def run(args: argparse.Namespace) -> int:
    for rx in (args.file_link, args.pages, args.exclude or ""):
        try:
            re.compile(rx)
        except re.error as e:
            raise ZimRoseError(f"bad regular expression {rx!r}: {e}") from None
    o = ViewerOptions(prefix=tuple(args.prefix) if args.prefix else None,
                      exclude=args.exclude, full_prefix=args.full_prefix,
                      viewer_prefix=args.viewer_prefix, file_link=args.file_link,
                      skip_classes=tuple(args.skip_class), min_width=args.min_width,
                      min_display_width=args.min_display_width,
                      drop_lazy=args.drop_lazy, pages=args.pages)
    graft_viewer(args.base, args.out, options=o, manifest=args.manifest,
                 log=lambda s: print(s, file=sys.stderr))
    print(f"wrote {args.out}", file=sys.stderr)
    return 0

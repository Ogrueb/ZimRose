"""Read, copy and write ZIM files, and record every change in a manifest.

This is the core every writing command is built on, and the stable API that
code outside ZimRose can import. A pass reads a base ZIM, writes a new one,
and declares what it changed::

    from zimrose.zimio import CopyPass

    with CopyPass("base.zim", "out.zim") as p:
        p.replace("Main_Page", new_html)              # new content for an entry
        p.add("_extra_/note.html", html, "text/html")
        p.remove("Old_page")
        p.set_metadata("Title", "Better title")

        @p.transform
        def fix(entry):                               # runs on every copied item
            if entry.mimetype == "text/html":
                return entry.content.replace(b"foo", b"bar")
            return None                               # None: copy unchanged
    # leaving the block writes out.zim and out.zim.manifest.json

Everything not changed is copied as it is: path, title, mimetype, content,
front-article flag, redirects, metadata, illustrations and the main page.
With no changes the manifest is empty and ``zimrose inspect changes`` finds
the output identical to the base.

The base is opened read-only and never written.
"""

from __future__ import annotations

import contextlib
import gc
import json
import os
import re
import shutil
import sys
import time
from collections.abc import Callable, Iterator
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Union

from libzim.reader import Archive
from libzim.writer import Creator, FileProvider, Hint, Item, StringProvider

from zimrose import __version__

Content = Union[bytes, str, os.PathLike, Callable[[], bytes]]

WINDOWS_WRITE_LIMIT = 2**31
"""On Windows, libzim writes ZIMs above this size that do not open again."""

_NO_COMPRESS = ("image/", "video/", "audio/", "font/woff", "application/font-woff",
                "application/zip", "application/gzip", "application/pdf",
                "application/octet-stream")


class ZimRoseError(Exception):
    """A problem the user can fix: bad arguments, a missing entry, a refused write."""


# --------------------------------------------------------------------------- reading


def open_archive(path: str | os.PathLike) -> Archive:
    path = Path(path)
    if not path.is_file():
        raise ZimRoseError(f"no such ZIM: {path}")
    return Archive(path)


def _entry_by_id(archive: Archive, i: int):
    get = getattr(archive, "get_entry_by_id", None) or archive._get_entry_by_id
    return get(i)


def iter_entries(archive: Archive) -> Iterator:
    """Every entry of the archive (items and redirects, not metadata).

    Uses libzim's cluster-order iterator where available, which reads each
    compressed cluster once.
    """
    fast = getattr(archive, "iter_efficient", None)
    if fast is not None:
        yield from fast()
    else:  # pragma: no cover - python-libzim before 4
        for i in range(archive.entry_count):
            yield _entry_by_id(archive, i)


def iter_by_path(archive: Archive) -> Iterator:
    """Every entry in path order, which is the order the directory is stored in.

    Better than :func:`iter_entries` for a pass that reads no content (paths,
    mimetypes): libzim builds the cluster order by reading every directory
    entry first, then reads them all again out of order, which costs a lot
    where file reads are slow (a Docker bind mount, a network drive).
    """
    by_path = getattr(archive, "iter_by_path", None)
    if by_path is not None:
        yield from by_path()
    else:  # pragma: no cover - python-libzim before 4
        for i in range(archive.entry_count):
            yield _entry_by_id(archive, i)


def front_paths(archive: Archive) -> set[str]:
    """Paths of the front articles: the entries in the title index."""
    by_title = getattr(archive, "iter_by_title", None)
    if by_title is not None:
        return {e.path for e in by_title()}
    # pragma: no cover - python-libzim before 4: look each title up, then
    # fill in entries that share a title with another one.
    out, shared = set(), {}
    for e in iter_entries(archive):
        shared.setdefault(e.title, []).append(e)
        if archive.has_entry_by_title(e.title) and archive.get_entry_by_title(e.title).path == e.path:
            out.add(e.path)
    for title, es in shared.items():
        for e in es:
            if len(out) >= archive.article_count:
                break
            if title and len(es) > 1 and not e.is_redirect:
                out.add(e.path)
    return out


def main_path(archive: Archive) -> str | None:
    """Path of the main page, following the main entry's redirect."""
    if not archive.has_main_entry:
        return None
    e = archive.main_entry
    return e.get_redirect_entry().path if e.is_redirect else e.path


REPLAY_MARKER = "-/"
"""warc2zim 2.4 and later (zimit 3.2) start every captured entry's path with
this marker (``-/www.example.com/page``); earlier releases start it with the
host itself."""


def zimit_marker(archive: Archive) -> str:
    """The replay marker this zimit ZIM's paths start with: ``"-/"`` or ``""``."""
    mp = main_path(archive) or ""
    if mp.startswith(REPLAY_MARKER):
        return REPLAY_MARKER
    if mp:
        return ""
    for e in iter_entries(archive):
        if e.path.startswith(REPLAY_MARKER):
            return REPLAY_MARKER
    return ""


def strip_marker(path: str) -> str:
    """A zimit entry path without the replay marker, so it starts with the host."""
    return path[len(REPLAY_MARKER):] if path.startswith(REPLAY_MARKER) else path


def is_zimit(archive: Archive) -> bool:
    """Whether the ZIM is a zimit (warc2zim) capture: it carries the replay
    script, or its Scraper names zimit or warc2zim."""
    if archive.has_entry_by_path("_zim_static/wombat.js"):
        return True
    s = metadata_text(archive, "Scraper").lower()
    return "zimit" in s or "warc2zim" in s


def image_scope(archive: Archive) -> tuple[str, str | None]:
    """Where article images live: ``(path prefix, exclude regex or None)``.

    mwoffliner keeps them under ``_assets_/``. A zimit capture keeps them at
    their URL's path on any host, after the replay marker; paths starting with
    ``_`` are ZIM-side files (replay scripts, ZimRose additions), not captures.
    """
    if is_zimit(archive):
        return zimit_marker(archive), r"^_"
    return "_assets_/", None


def metadata(archive: Archive) -> dict[str, bytes]:
    """All metadata values, illustrations excluded."""
    return {k: bytes(archive.get_metadata(k)) for k in archive.metadata_keys
            if not k.startswith("Illustration_")}


def metadata_text(archive: Archive, key: str, default: str = "") -> str:
    if key not in archive.metadata_keys:
        return default
    return bytes(archive.get_metadata(key)).decode("utf-8", "replace")


def language(archive: Archive) -> str:
    """The first ISO 639-3 code of the Language metadata, or ``eng``."""
    code = metadata_text(archive, "Language").split(",")[0].strip()
    return code or "eng"


def tag_yes(tags: str, name: str) -> str:
    """``Tags`` with ``_<name>:no`` turned to ``_<name>:yes``; otherwise unchanged.

    An absent tag already means yes in the openZIM conventions, so it is not added.
    """
    parts = tags.split(";")
    want = f"_{name}:no"
    return ";".join(f"_{name}:yes" if p.strip() == want else p for p in parts)


def scraper_with_zimrose(scraper: str) -> str:
    """``Scraper`` with ZimRose appended (``mwoffliner 1.14.0 + zimrose 0.4.0``),
    the way zimit appends itself to warc2zim. An earlier ZimRose version is replaced."""
    me = f"zimrose {__version__}"
    rx = re.compile(r"\bzimrose(?:[ /]v?\d[\w.+-]*)?", re.I)
    if rx.search(scraper):
        return rx.sub(me, scraper, count=1)
    return f"{scraper.strip()} + {me}" if scraper.strip() else me


def read(archive: Archive, path: str) -> bytes:
    """Content of the entry at ``path``, following a redirect."""
    e = archive.get_entry_by_path(path)
    if e.is_redirect:
        e = e.get_redirect_entry()
    return bytes(e.get_item().content)


def compress_hint(mimetype: str) -> bool:
    m = mimetype.lower()
    if m.startswith("image/svg"):
        return True
    return not m.startswith(_NO_COMPRESS)


# --------------------------------------------------------------------------- manifest


@dataclass
class Manifest:
    """What a pass changed. Lists hold entry paths.

    ``inspect changes`` accepts exactly these differences between base and
    output and fails on any other.
    """

    base: str = ""
    out: str = ""
    tool: str = f"zimrose {__version__}"
    added: list[str] = field(default_factory=list)
    replaced: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    redirected: list[str] = field(default_factory=list)
    metadata_edited: list[str] = field(default_factory=list)
    main_path: str | None = None
    added_articles: int = 0
    notes: dict = field(default_factory=dict)

    def listed(self) -> set[str]:
        return set(self.added) | set(self.replaced) | set(self.removed) | set(self.redirected)

    def to_dict(self) -> dict:
        d = asdict(self)
        for k in ("added", "replaced", "removed", "redirected", "metadata_edited"):
            d[k] = sorted(d[k])
        return d

    def save(self, path: str | os.PathLike) -> Path:
        path = Path(path)
        path.write_text(json.dumps(self.to_dict(), indent=1, ensure_ascii=False) + "\n",
                        encoding="utf-8")
        return path

    @classmethod
    def load(cls, path: str | os.PathLike) -> Manifest:
        d = json.loads(Path(path).read_text(encoding="utf-8"))
        known = {f for f in cls.__dataclass_fields__}
        m = cls(**{k: v for k, v in d.items() if k in known})
        extra = {k: v for k, v in d.items() if k not in known}
        if extra:
            m.notes = {**extra, **m.notes}
        return m

    @staticmethod
    def default_path(out: str | os.PathLike) -> Path:
        return Path(str(out) + ".manifest.json")


# --------------------------------------------------------------------------- writing


@dataclass
class EntryView:
    """One item of the base, as a transform sees it."""

    path: str
    title: str
    mimetype: str
    front: bool
    _archive: Archive = field(repr=False, default=None)
    _content: bytes | None = field(repr=False, default=None)

    @property
    def content(self) -> bytes:
        if self._content is None:
            self._content = read(self._archive, self.path)
        return self._content

    def text(self) -> str:
        return self.content.decode("utf-8", "replace")


@dataclass
class _Change:
    content: Content | None = None
    mimetype: str | None = None
    title: str | None = None
    front: bool | None = None


Transform = Callable[[EntryView], "bytes | str | tuple[bytes | str, str] | None"]


class _Out(Item):
    def __init__(self, path: str, title: str, mimetype: str, content: Content, front: bool) -> None:
        super().__init__()
        self._p, self._t, self._m, self._c, self._f = path, title, mimetype, content, front

    def get_path(self) -> str:
        return self._p

    def get_title(self) -> str:
        return self._t

    def get_mimetype(self) -> str:
        return self._m

    def get_contentprovider(self) -> StringProvider | FileProvider:
        if isinstance(self._c, os.PathLike):
            # libzim reads the file itself, in pieces, when it writes the
            # cluster: large originals never sit in memory as bytes
            return FileProvider(os.fspath(self._c))
        return StringProvider(_materialise(self._c))

    def get_hints(self) -> dict:
        return {Hint.FRONT_ARTICLE: self._f, Hint.COMPRESS: compress_hint(self._m)}


def _materialise(c: Content) -> bytes:
    if isinstance(c, bytes):
        return c
    if isinstance(c, str):
        return c.encode("utf-8")
    if isinstance(c, os.PathLike):
        return Path(c).read_bytes()
    if callable(c):
        return c()
    raise TypeError(f"unsupported content type {type(c).__name__}")


def _same_content(c: bytes | os.PathLike, item) -> bool:
    """Whether ``c`` equals a base item's content, without loading a file
    whose size already differs."""
    if isinstance(c, os.PathLike):
        if Path(c).stat().st_size != item.size:
            return False
        c = Path(c).read_bytes()
    return c == bytes(item.content)


def _size_hint(c: Content) -> int:
    if isinstance(c, (bytes, str)):
        return len(c)
    if isinstance(c, os.PathLike):
        try:
            return Path(c).stat().st_size
        except OSError:
            return 0
    return 0


@contextlib.contextmanager
def _quiet_stdout():
    """Silence libzim's finishing messages, which it prints to stdout at C level."""
    try:
        fd = sys.stdout.fileno()
    except (AttributeError, OSError, ValueError):
        yield
        return
    sys.stdout.flush()
    saved = os.dup(fd)
    try:
        with open(os.devnull, "wb") as null:
            os.dup2(null.fileno(), fd)
            yield
    finally:
        os.dup2(saved, fd)
        os.close(saved)


# What libzim's Creator leaves next to the file it writes when it cannot
# remove it: the cluster temp file and the Xapian index work folders. On Linux
# libzim removes them itself; on Windows its removal can fail while Xapian
# still holds files open, and libzim ignores the failure (F17).
_CREATOR_LEFTOVERS = ("{}.tmp", "{}_fulltext.idx.tmp", "{}_title.idx.tmp",
                      "{}_fulltext.idx", "{}_title.idx")


def creator_leftovers(target: str | os.PathLike) -> list[Path]:
    """The work files and folders libzim's Creator makes for ``target``."""
    t = Path(target)
    return [t.with_name(f.format(t.name)) for f in _CREATOR_LEFTOVERS]


def remove_creator_leftovers(target: str | os.PathLike, *, attempts: int = 5,
                             delay: float = 0.2) -> list[Path]:
    """Remove what libzim left for ``target``; return what could not be removed.

    Windows keeps a file locked for a moment after its last handle closes
    (and virus scanners open new ones), so each removal is retried.
    """
    left = []
    for p in creator_leftovers(target):
        for i in range(attempts):
            try:
                if p.is_dir() and not p.is_symlink():
                    shutil.rmtree(p)
                elif p.exists() or p.is_symlink():
                    p.unlink()
                break
            except FileNotFoundError:
                break
            except OSError:
                if i + 1 < attempts:
                    gc.collect()
                    time.sleep(delay * (i + 1))
        if p.exists() or p.is_symlink():
            left.append(p)
    return left


def check_windows_write(estimate: int) -> None:
    """Refuse a write that libzim would corrupt on Windows."""
    if sys.platform != "win32" or estimate <= WINDOWS_WRITE_LIMIT:
        return
    if os.environ.get("ZIMROSE_ALLOW_LARGE_WINDOWS_WRITE") == "1":
        return
    raise ZimRoseError(
        f"the output would be about {estimate / 2**30:.1f} GiB. libzim on Windows writes "
        "ZIMs over 2 GiB that do not open again, so ZimRose refuses this write here. "
        "Run the command in the Docker image instead: "
        "docker run --rm -v <folder>:/w ghcr.io/ogrueb/zimrose zimrose ...")


def _cleanup_creator(target: Path) -> None:
    # libzim closes the index databases only when the Creator is freed: the
    # caller drops its references before calling this.
    gc.collect()
    left = remove_creator_leftovers(target)
    if left:
        print("zimrose: could not remove libzim work files: "
              + ", ".join(str(p) for p in left), file=sys.stderr)


class CopyPass:
    """Copy a base ZIM to a new file, applying the declared changes.

    Use as a context manager, or call :meth:`run` yourself. See the module
    docstring for an example.
    """

    def __init__(self, base: str | os.PathLike, out: str | os.PathLike, *,
                 manifest: str | os.PathLike | None = None,
                 overwrite: bool = False) -> None:
        self.base, self.out = Path(base), Path(out)
        if self.base.resolve() == self.out.resolve():
            raise ZimRoseError("the output must be a new file; the base is only read")
        if self.out.exists() and not overwrite:
            raise ZimRoseError(f"{self.out} exists; choose a new name or pass overwrite")
        self.manifest_path = Path(manifest) if manifest else Manifest.default_path(self.out)
        self.archive = open_archive(self.base)
        self._front = front_paths(self.archive)
        self._changes: dict[str, _Change] = {}
        self._added: dict[str, _Change] = {}
        self._redirects: dict[str, tuple[str, str, bool]] = {}
        self._removed: set[str] = set()
        self._meta_set: dict[str, tuple[bytes, str]] = {}
        self._meta_drop: set[str] = set()
        self._illustrations: dict[tuple[int, int, float], bytes] = {}
        self._main: str | None = None
        self._transforms: list[Transform] = []
        self.notes: dict = {}
        self.manifest: Manifest | None = None
        self.progress: Callable[[int, int], None] | None = None

    # -- context manager
    def __enter__(self) -> CopyPass:
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        if exc_type is None:
            self.run()

    # -- declaring changes
    def has(self, path: str) -> bool:
        return (path in self._added or path in self._redirects
                or (self.archive.has_entry_by_path(path) and path not in self._removed))

    def is_front(self, path: str) -> bool:
        return path in self._front

    def replace(self, path: str, content: Content, mimetype: str | None = None,
                title: str | None = None, front: bool | None = None) -> None:
        """New content (and optionally mimetype, title, front flag) for an existing item."""
        if path in self._added:
            self._added[path] = _Change(content, mimetype or self._added[path].mimetype,
                                        title if title is not None else self._added[path].title,
                                        front if front is not None else self._added[path].front)
            return
        if not self.archive.has_entry_by_path(path):
            raise ZimRoseError(f"cannot replace {path}: not in the base")
        if self.archive.get_entry_by_path(path).is_redirect:
            raise ZimRoseError(f"cannot replace {path}: it is a redirect")
        self._changes[path] = _Change(content, mimetype, title, front)

    def add(self, path: str, content: Content, mimetype: str, title: str = "",
            front: bool = False) -> None:
        """A new item. Adding over an existing path replaces it instead."""
        if self.archive.has_entry_by_path(path) and path not in self._removed:
            e = self.archive.get_entry_by_path(path)
            if not e.is_redirect:
                self.replace(path, content, mimetype, title or None, front)
                return
            self._removed.add(path)
        self._added[path] = _Change(content, mimetype, title, front)

    def add_redirect(self, path: str, target: str, title: str = "", front: bool = False) -> None:
        self._redirects[path] = (target, title, front)

    def remove(self, path: str) -> None:
        if path in self._added:
            del self._added[path]
            return
        if not self.archive.has_entry_by_path(path):
            raise ZimRoseError(f"cannot remove {path}: not in the base")
        self._removed.add(path)

    def set_metadata(self, name: str, value: str | bytes,
                     mimetype: str = "text/plain;charset=utf-8") -> None:
        if name.startswith("Illustration_") or name == "Counter":
            raise ZimRoseError(f"{name} cannot be set as plain metadata")
        self._meta_set[name] = (value.encode("utf-8") if isinstance(value, str) else value, mimetype)
        self._meta_drop.discard(name)

    def drop_metadata(self, name: str) -> None:
        self._meta_drop.add(name)
        self._meta_set.pop(name, None)

    def set_illustration(self, png: bytes, width: int = 48, height: int | None = None,
                         scale: float = 1.0) -> None:
        self._illustrations[(width, height or width, float(scale))] = png

    def mark_hydrated(self, *, pictures: bool = False, videos: bool = False) -> None:
        """Record in the metadata that this pass added content: ZimRose is
        appended to ``Scraper``, and ``Tags`` says ``_pictures:yes`` or
        ``_videos:yes`` where it said no and this pass added pictures or videos."""
        a = self.archive

        def current(key: str) -> str:
            if key in self._meta_set:
                return self._meta_set[key][0].decode("utf-8", "replace")
            return metadata_text(a, key)

        self.set_metadata("Scraper", scraper_with_zimrose(current("Scraper")))
        if "Tags" in a.metadata_keys or "Tags" in self._meta_set:
            tags = current("Tags")
            new = tags
            if pictures:
                new = tag_yes(new, "pictures")
            if videos:
                new = tag_yes(new, "videos")
            if new != tags:
                self.set_metadata("Tags", new)

    def set_main_path(self, path: str) -> None:
        self._main = path

    def transform(self, fn: Transform) -> Transform:
        """Register ``fn(entry) -> new content | (content, mimetype) | None``.

        Called for every item copied from the base that has no explicit
        replacement. Usable as a decorator. A result equal to the old
        content is not recorded as a change.
        """
        self._transforms.append(fn)
        return fn

    # -- writing
    def _estimate(self) -> int:
        size = self.archive.filesize
        for c in self._added.values():
            size += _size_hint(c.content)
        for c in self._changes.values():
            size += _size_hint(c.content)
        return size

    def run(self) -> Manifest:
        if self.manifest is not None:
            return self.manifest
        check_windows_write(self._estimate())
        a = self.archive
        m = Manifest(base=str(self.base), out=str(self.out))
        base_main = main_path(a)
        new_main = self._main or base_main
        if self._main and self._main != base_main:
            m.main_path = self._main
        added_front = 0

        self.out.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.out.with_name(self.out.name + ".part")
        if tmp.exists():
            tmp.unlink()
        remove_creator_leftovers(tmp)  # from an earlier run that was cut off
        creator = Creator(str(tmp)).config_verbose(False).config_indexing(
            a.has_fulltext_index, language(a))
        if new_main:
            creator.set_mainpath(new_main)

        total, done = a.entry_count, 0
        base_redirects = []
        c = creator.__enter__()
        try:
            for e in iter_entries(a):
                done += 1
                if self.progress and done % 2000 == 0:
                    self.progress(done, total)
                path = e.path
                if path in self._removed:
                    m.removed.append(path)
                    if path in self._front:
                        added_front -= 1
                    continue
                if path in self._redirects:
                    continue  # redirect over an existing entry: written below
                if e.is_redirect:
                    base_redirects.append(e)
                    continue
                it = e.get_item()
                front = path in self._front
                ch = self._changes.get(path)
                if ch is not None:
                    # a file stays a file: libzim streams it (see _Out)
                    content = ch.content if isinstance(ch.content, os.PathLike) \
                        else _materialise(ch.content)
                    mime = ch.mimetype or it.mimetype
                    title = ch.title if ch.title is not None else e.title
                    new_front = front if ch.front is None else ch.front
                    added_front += int(new_front) - int(front)
                    if (not _same_content(content, it) or mime != it.mimetype
                            or title != e.title or new_front != front):
                        m.replaced.append(path)
                    c.add_item(_Out(path, title, mime, content, new_front))
                    continue
                content, mime = None, it.mimetype
                if self._transforms:
                    view = EntryView(path, e.title, it.mimetype, front, a)
                    for fn in self._transforms:
                        r = fn(view)
                        if r is None:
                            continue
                        if isinstance(r, tuple):
                            r, mime = r
                            view.mimetype = mime
                        view._content = r.encode("utf-8") if isinstance(r, str) else r
                    if view._content is not None:
                        content = view._content
                        if content != bytes(it.content) or mime != it.mimetype:
                            m.replaced.append(path)
                if content is None:
                    content = bytes(it.content)
                c.add_item(_Out(path, e.title, mime, content, front))

            for path, ch in self._added.items():
                c.add_item(_Out(path, ch.title or "", ch.mimetype, ch.content, bool(ch.front)))
                m.added.append(path)
                added_front += int(bool(ch.front))

            for e in base_redirects:
                target = e.get_redirect_entry().path
                if target in self._removed and target not in self._added:
                    raise ZimRoseError(f"redirect {e.path} points to {target}, which this pass "
                                       "removes; remove the redirect too or point it elsewhere")
                c.add_redirection(e.path, e.title, e.get_redirect_entry().path,
                                  {Hint.FRONT_ARTICLE: e.path in self._front})
            for path, (target, title, front) in self._redirects.items():
                c.add_redirection(path, title, target, {Hint.FRONT_ARTICLE: front})
                was = a.has_entry_by_path(path)
                (m.redirected if was else m.added).append(path)
                added_front += int(front) - int(was and path in self._front)

            self._write_metadata(c, m)
            with _quiet_stdout():
                creator.__exit__(None, None, None)
        except BaseException as exc:
            try:
                with _quiet_stdout():
                    creator.__exit__(type(exc), exc, exc.__traceback__)
            except Exception:
                pass
            if tmp.exists():
                tmp.unlink()
            creator = c = None
            _cleanup_creator(tmp)
            raise
        creator = c = None
        _cleanup_creator(tmp)
        os.replace(tmp, self.out)
        m.added_articles = added_front
        m.notes.update(self.notes)
        m.save(self.manifest_path)
        self.manifest = m
        return m

    def _write_metadata(self, c: Creator, m: Manifest) -> None:
        # Illustrations go in with add_metadata under their Illustration_* names,
        # which is what libzim's addIllustration does. python-libzim 4.1's
        # add_illustration_info keeps the GIL while libzim waits for its writer
        # threads, and those threads need the GIL to read content providers: on
        # a large ZIM the write could hang for good. add_metadata releases it.
        from libzim.illustration import IllustrationInfo

        a = self.archive
        base_keys = set(a.metadata_keys)
        for k in a.metadata_keys:
            if k == "Counter" or k.startswith("Illustration_"):
                continue
            if k in self._meta_drop:
                m.metadata_edited.append(k)
                continue
            if k in self._meta_set:
                value, mime = self._meta_set[k]
                if value != bytes(a.get_metadata(k)):
                    m.metadata_edited.append(k)
                c.add_metadata(k, value, mime)
            else:
                c.add_metadata(k, bytes(a.get_metadata(k)), a.get_metadata_item(k).mimetype)
        for k, (value, mime) in self._meta_set.items():
            if k not in base_keys:
                c.add_metadata(k, value, mime)
                m.metadata_edited.append(k)

        written = set()
        for (w, h, s), png in self._illustrations.items():
            name = IllustrationInfo(w, h, s).as_metadata_item_name()
            c.add_metadata(name, png, "image/png")      # see _write_metadata's note
            written.add(name)
            if name not in base_keys or bytes(a.get_metadata(name)) != png:
                m.metadata_edited.append(name)
        for k in a.metadata_keys:
            if k.startswith("Illustration_") and k not in written:
                c.add_metadata(k, bytes(a.get_metadata(k)), "image/png")


def copy(base: str | os.PathLike, out: str | os.PathLike, **kw) -> Manifest:
    """Identity copy: the output must verify identical to the base."""
    with CopyPass(base, out, **kw) as p:
        pass
    return p.manifest


def relative_href(page: str, target: str) -> str:
    """A link from the entry at ``page`` to the entry at ``target``, URL-quoted."""
    import posixpath
    from urllib.parse import quote

    return quote(posixpath.relpath(target, posixpath.dirname(page) or "."), safe="/:")


def resolve_href(page: str, href: str) -> str | None:
    """The entry path an internal ``href`` in ``page`` points to, or None for external ones."""
    import posixpath
    from urllib.parse import unquote, urlsplit

    if not href or href.startswith(("#", "data:", "mailto:", "javascript:", "tel:", "//")):
        return None
    u = urlsplit(href)
    if u.scheme or u.netloc:
        return None
    if not u.path:
        return None
    # A leading "/" or a climb above the root is kept, so it fails to resolve.
    return posixpath.normpath(posixpath.join(posixpath.dirname(page), unquote(u.path)))

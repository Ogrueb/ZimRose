"""Regression test: a ZIM over 2 GiB is written whole and reads back intact.

On Windows, libzim writes ZIMs above 2**31 bytes that fail to open ("Zim
file(s) is of bad size or corrupted"). Seen with python-libzim 3.13.1 and
still present with python-libzim 4.1.0 (C++ libzim 9.8.2) on a GitHub
Windows runner, 4 December 2026. The test is a strict expected failure on
Windows, so a libzim release that fixes it turns the run red as a signal to
lift ZimRose's Windows write guard. This test writes about 2.3 GiB of incompressible
entries, then checks size, checksum and every entry's content.

Slow and disk-hungry (needs ~2.5 GB free), so it runs only with
ZIMROSE_SLOW=1. Set ZIMROSE_SLOW_DIR to choose where the file goes and
ZIMROSE_SLOW_MB to change its size.
"""

import hashlib
import os
import random
import sys

import pytest

pytestmark = [
    pytest.mark.slow,
    pytest.mark.skipif(os.environ.get("ZIMROSE_SLOW") != "1", reason="set ZIMROSE_SLOW=1"),
    pytest.mark.xfail(sys.platform == "win32", strict=True, raises=RuntimeError,
                      reason="libzim on Windows writes a corrupt ZIM over 2 GiB"),
]

ENTRY_MB = 50


def _blob(i: int, chunk: int) -> bytes:
    return random.Random(i * 1_000_003 + chunk).randbytes(1 << 20)


def test_write_over_2gib(tmp_path):
    from libzim.reader import Archive
    from libzim.writer import Blob, ContentProvider, Creator, Hint, Item

    size_mb = int(os.environ.get("ZIMROSE_SLOW_MB", "2350"))
    n = -(-size_mb // ENTRY_MB)
    folder = os.environ.get("ZIMROSE_SLOW_DIR") or str(tmp_path)
    out = os.path.join(folder, "zimrose-large-write.zim")

    class Provider(ContentProvider):
        def __init__(self, i):
            super().__init__()
            self.i, self.chunk = i, 0

        def get_size(self):
            return ENTRY_MB << 20

        def feed(self):
            if self.chunk >= ENTRY_MB:
                self.cur = Blob(b"")
            else:
                self.cur = Blob(_blob(self.i, self.chunk))
                self.chunk += 1
            return self.cur

    class Big(Item):
        def __init__(self, i):
            super().__init__()
            self.i = i

        def get_path(self):
            return f"big/{self.i:04d}"

        def get_title(self):
            return f"big {self.i}"

        def get_mimetype(self):
            return "application/octet-stream"

        def get_contentprovider(self):
            return Provider(self.i)

        def get_hints(self):
            return {Hint.COMPRESS: False}

    try:
        creator = Creator(out).config_verbose(False).config_indexing(False, "eng")
        with creator.set_mainpath("big/0000") as c:
            for i in range(n):
                c.add_item(Big(i))
            for key in ("Title", "Creator", "Publisher", "Description", "Name"):
                c.add_metadata(key, "large write test")
            c.add_metadata("Language", "eng")
            c.add_metadata("Date", "2026-12-04")

        disk = os.path.getsize(out)
        assert disk > n * (ENTRY_MB << 20), f"only {disk} bytes written"
        if size_mb > 2048:
            assert disk > 2**31
        z = Archive(out)
        assert z.filesize == disk
        assert z.check(), "libzim integrity check failed"
        for i in range(n):
            want = hashlib.sha256()
            for chunk in range(ENTRY_MB):
                want.update(_blob(i, chunk))
            got = hashlib.sha256(bytes(z.get_entry_by_path(f"big/{i:04d}").get_item().content))
            assert got.digest() == want.digest(), f"entry {i} differs"
    finally:
        if os.path.exists(out):
            os.remove(out)

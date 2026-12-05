"""``zimrose prune png``: recompress still PNGs losslessly with oxipng.

Every ``image/png`` entry without an animation chunk is run through
`oxipng <https://github.com/oxipng/oxipng>`_ (``-o 2 --strip all`` by
default), and the result replaces the entry only when it is smaller and is
still a PNG. Animated PNGs and every other entry are copied byte for byte.
The pixels do not change: oxipng is lossless, and ``--strip all`` removes
only metadata chunks such as text and colour profiles (pass ``--strip safe``
to keep the ones that affect rendering).

oxipng runs in parallel (``--workers``). Results go to a work folder
(``--work-dir``, a temporary one by default), keyed by the PNG and the
oxipng options, so an
interrupted run given the same folder resumes where it stopped.

The Docker image carries a pinned oxipng; elsewhere put it on the PATH or
give ``--oxipng``.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from zimrose.zimio import CopyPass, Manifest, ZimRoseError, iter_entries

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
DEFAULT_ARGS = ("-o", "2", "--strip", "all")


def is_apng(data: bytes) -> bool:
    """True when the PNG has an animation control chunk before its image data."""
    i = data.find(b"acTL")
    j = data.find(b"IDAT")
    return i != -1 and (j == -1 or i < j)


def find_oxipng(given: str | None) -> str:
    exe = shutil.which(given or "oxipng")
    if not exe:
        raise ZimRoseError(
            f"oxipng not found ({given or 'oxipng on the PATH'}). Install it "
            "(https://github.com/oxipng/oxipng) or run the command in the Docker image, "
            "which carries it.")
    return exe


def oxipng_version(exe: str) -> str:
    try:
        r = subprocess.run([exe, "--version"], capture_output=True, text=True, timeout=30)
        return (r.stdout or r.stderr).strip()
    except (OSError, subprocess.SubprocessError):
        return "unknown"


def crush(exe: str, data: bytes, args=DEFAULT_ARGS, timeout: float = 600) -> bytes | None:
    """oxipng's output for ``data``, or None when it failed or is not smaller."""
    try:
        r = subprocess.run([exe, *args, "-t", "1", "--stdout", "-"], input=data,
                           capture_output=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError):
        return None
    out = r.stdout
    if r.returncode == 0 and out[:8] == PNG_SIGNATURE and len(out) < len(data):
        return out
    return None


def prune_png(base, out, *, oxipng: str | None = None, args=DEFAULT_ARGS, workers: int = 0,
              work_dir: str | os.PathLike | None = None, min_bytes: int = 0,
              manifest=None, log=print) -> Manifest:
    exe = find_oxipng(oxipng)
    workers = workers or max(1, os.cpu_count() or 1)
    p = CopyPass(base, out, manifest=manifest)
    a = p.archive
    tmp = None
    if work_dir is None:
        tmp = tempfile.TemporaryDirectory(prefix="zimrose-png-")
        work = Path(tmp.name)
    else:
        work = Path(work_dir)
        work.mkdir(parents=True, exist_ok=True)
    st = {"png_entries": 0, "png_smaller": 0, "apng_skipped": 0, "below_min_bytes": 0,
          "png_bytes_before": 0, "png_bytes_after": 0, "failed_or_not_smaller": 0,
          "resumed": 0}
    try:
        jobs = []
        for e in iter_entries(a):
            if e.is_redirect:
                continue
            it = e.get_item()
            if it.mimetype != "image/png":
                continue
            data = bytes(it.content)
            if data[:8] != PNG_SIGNATURE:
                continue
            if is_apng(data):
                st["apng_skipped"] += 1
                continue
            if len(data) < min_bytes:
                st["below_min_bytes"] += 1
                continue
            st["png_entries"] += 1
            st["png_bytes_before"] += len(data)
            key = hashlib.sha256(" ".join(args).encode() + b"\0" + data).hexdigest()
            jobs.append((e.path, len(data), key))

        def one(job):
            path, size, key, data = job
            done, same = work / (key + ".png"), work / (key + ".same")
            if done.exists():
                return path, size, done, True
            if same.exists():
                return path, size, None, True
            new = crush(exe, data, args)
            if new is None:
                same.touch()
                return path, size, None, False
            part = done.with_suffix(".part")
            part.write_bytes(new)
            os.replace(part, done)
            return path, size, done, False

        total, n = len(jobs), 0
        batch = max(64, workers * 8)
        with ThreadPoolExecutor(workers) as pool:
            for start in range(0, total, batch):
                chunk = [(path, size, key, bytes(a.get_entry_by_path(path).get_item().content))
                         for path, size, key in jobs[start:start + batch]]
                for path, size, done, resumed in pool.map(one, chunk):
                    n += 1
                    st["resumed"] += int(resumed)
                    if done is None:
                        st["failed_or_not_smaller"] += 1
                        st["png_bytes_after"] += size
                    else:
                        st["png_smaller"] += 1
                        st["png_bytes_after"] += done.stat().st_size
                        p.replace(path, done)
                if n // 1000 != (n - len(chunk)) // 1000:
                    log(f"png: {n}/{total}")
        p.notes["prune_png"] = {**st, "oxipng": oxipng_version(exe),
                                "args": " ".join(args)}
        m = p.run()
    finally:
        if tmp is not None:
            tmp.cleanup()
    saved = st["png_bytes_before"] - st["png_bytes_after"]
    log(f"png: {st['png_smaller']} of {st['png_entries']} PNGs smaller, "
        f"{saved / 2**20:.1f} MiB saved; {st['apng_skipped']} animated PNGs left alone")
    return m


def add_arguments(sp: argparse.ArgumentParser) -> None:
    sp.add_argument("base", help="the ZIM to read")
    sp.add_argument("out", help="the ZIM to write")
    sp.add_argument("--manifest", help="where to write the manifest (default: OUT.manifest.json)")
    sp.add_argument("--oxipng", help="the oxipng program (default: oxipng on the PATH)")
    sp.add_argument("--level", default="2", help="oxipng optimisation level, 0-6 or max (default 2)")
    sp.add_argument("--strip", default="all", choices=["none", "safe", "all"],
                    help="metadata chunks to strip (default all)")
    sp.add_argument("--workers", type=int, default=0,
                    help="oxipng processes at once (default: one per CPU)")
    sp.add_argument("--work-dir", help="keep results here, so an interrupted run resumes")
    sp.add_argument("--min-bytes", type=int, default=0, help="leave PNGs smaller than this alone")


def run(args: argparse.Namespace) -> int:
    ox_args = ["-o", args.level]
    if args.strip != "none":
        ox_args += ["--strip", args.strip]
    prune_png(args.base, args.out, oxipng=args.oxipng, args=tuple(ox_args),
              workers=args.workers, work_dir=args.work_dir, min_bytes=args.min_bytes,
              manifest=args.manifest, log=lambda s: print(s, file=sys.stderr))
    print(f"wrote {args.out}", file=sys.stderr)
    return 0

"""``zimrose brace metadata``: set or correct metadata values and the illustration.

Everything else is copied as it is. Each key changed is listed under
``metadata_edited`` in the manifest, so ``zimrose inspect changes`` accepts
exactly those edits.

The openZIM metadata conventions (https://wiki.openzim.org/wiki/Metadata)
are checked on the values given here: a Title of at most 30 characters, a
Description of at most 80, a Date as YYYY-MM-DD and a Language as ISO 639-3
codes. A breach is an error unless ``--lenient`` is given.
"""

from __future__ import annotations

import argparse
import io
import re
import sys
from pathlib import Path

from zimrose.zimio import CopyPass, Manifest, ZimRoseError

LIMITS = {"Title": 30, "Description": 80, "LongDescription": 4000}
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_LANG = re.compile(r"^[a-z]{3}(,[a-z]{3})*$")
_NAME = re.compile(r"^[^\s/\\]+$")


def check_value(key: str, value: str) -> str | None:
    """What is wrong with ``value`` for ``key`` under the openZIM conventions, if anything."""
    limit = LIMITS.get(key)
    if limit and len(value) > limit:
        return f"{key} is {len(value)} characters; the limit is {limit}"
    if key == "Date" and not _DATE.match(value):
        return "Date must be YYYY-MM-DD"
    if key == "Language" and not _LANG.match(value):
        return "Language must be ISO 639-3 codes, comma-separated (e.g. eng)"
    if key == "Name" and not _NAME.match(value):
        return "Name must not contain spaces or slashes"
    return None


def illustration_png(path: str | Path, size: int = 48, resize: bool = False) -> bytes:
    """Read a PNG for the illustration; ``size`` x ``size``, resized only on request."""
    from PIL import Image

    data = Path(path).read_bytes()
    try:
        im = Image.open(io.BytesIO(data))
        im.load()
    except Exception as e:
        raise ZimRoseError(f"{path}: not an image ({e})") from None
    if im.size == (size, size) and im.format == "PNG":
        return data
    if not resize:
        raise ZimRoseError(f"{path} is a {im.format} of {im.size[0]}x{im.size[1]}; the "
                           f"illustration must be a {size}x{size} PNG (or pass --resize)")
    im = im.convert("RGBA")
    im.thumbnail((size, size), Image.LANCZOS)
    canvas = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    canvas.paste(im, ((size - im.size[0]) // 2, (size - im.size[1]) // 2))
    out = io.BytesIO()
    canvas.save(out, "PNG", optimize=True)
    return out.getvalue()


def brace_metadata(base, out, *, set_values: dict[str, str] | None = None,
                   drop: list[str] | tuple[str, ...] = (), illustration: bytes | None = None,
                   illustration_size: int = 48, lenient: bool = False,
                   manifest=None) -> Manifest:
    set_values = set_values or {}
    problems = [p for k, v in set_values.items() if (p := check_value(k, v))]
    if problems and not lenient:
        raise ZimRoseError("; ".join(problems) + " (pass --lenient to write it anyway)")
    with CopyPass(base, out, manifest=manifest) as p:
        for k in drop:
            if k not in p.archive.metadata_keys:
                raise ZimRoseError(f"cannot drop {k}: the base has no such metadata")
            p.drop_metadata(k)
        for k, v in set_values.items():
            p.set_metadata(k, v)
        if illustration is not None:
            p.set_illustration(illustration, illustration_size)
        if problems:
            p.notes["lenient"] = problems
    return p.manifest


def add_arguments(sp: argparse.ArgumentParser) -> None:
    sp.add_argument("base", help="the ZIM to read")
    sp.add_argument("out", help="the ZIM to write")
    sp.add_argument("--set", action="append", default=[], metavar="KEY=VALUE",
                    help="set a metadata value, adding the key if missing (repeatable)")
    sp.add_argument("--set-file", action="append", default=[], metavar="KEY=FILE",
                    help="set a metadata value from a UTF-8 text file (repeatable)")
    sp.add_argument("--drop", action="append", default=[], metavar="KEY",
                    help="remove a metadata key (repeatable)")
    sp.add_argument("--illustration", type=Path, help="PNG to use as the 48x48 illustration")
    sp.add_argument("--resize", action="store_true",
                    help="scale and pad the --illustration image to 48x48")
    sp.add_argument("--lenient", action="store_true",
                    help="write values that break the openZIM conventions anyway")
    sp.add_argument("--manifest", help="where to write the manifest (default: OUT.manifest.json)")


def _pairs(items: list[str], flag: str) -> dict[str, str]:
    out = {}
    for item in items:
        if "=" not in item:
            raise ZimRoseError(f"{flag} expects KEY=VALUE, got {item!r}")
        k, v = item.split("=", 1)
        if not k:
            raise ZimRoseError(f"{flag} needs a key in {item!r}")
        out[k] = v
    return out


def run(args: argparse.Namespace) -> int:
    values = _pairs(args.set, "--set")
    for k, f in _pairs(args.set_file, "--set-file").items():
        values[k] = Path(f).read_text(encoding="utf-8").strip()
    png = illustration_png(args.illustration, resize=args.resize) if args.illustration else None
    if not values and not args.drop and png is None:
        raise ZimRoseError("nothing to change: give --set, --set-file, --drop or --illustration")
    m = brace_metadata(args.base, args.out, set_values=values, drop=args.drop,
                       illustration=png, lenient=args.lenient, manifest=args.manifest)
    print(f"edited {', '.join(m.metadata_edited) or 'nothing (values already as given)'}; "
          f"wrote {args.out}", file=sys.stderr)
    return 0

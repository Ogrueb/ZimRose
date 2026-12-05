"""``zimrose inspect gifs``: predict and confirm animated GIFs flattened to one frame.

MediaWiki serves a still (the first frame) in place of an animated thumbnail
when the original's width x height x frame count exceeds
``$wgMaxAnimatedGifArea`` (12,500,000 by default; wikis can change it).
mwoffliner stores the thumbnail the wiki serves, so such a GIF is a still in
the ZIM, and ``zimrose hydrate images --mode full`` can bring the animation
back. Four subcommands:

``predict``
    Lists every GIF on the wiki through the API (``list=allimages``, 50 files a
    request) and flags those above the limit. Needs ``--api`` and a
    ``--user-agent`` with your contact details.
``confirm``
    Counts the frames of every GIF in a ZIM. Given a ``--predict`` file, it
    matches by file name and reports where the prediction and the ZIM differ.
``probe``
    For a few named files, fetches the thumbnail the wiki serves at a width
    (``Name.gif:220``) and counts its frames: proof of the cause with a
    handful of requests.
``frames``
    Counts the frames of local GIF files.

Only ``predict`` and ``probe`` contact the wiki, through the polite client.
"""

from __future__ import annotations

import argparse
import json
import struct
import sys
import urllib.parse
from pathlib import Path

from zimrose.zimio import ZimRoseError, iter_entries, open_archive

DEFAULT_LIMIT = 12_500_000
"""MediaWiki's default ``$wgMaxAnimatedGifArea``."""


def count_frames(b: bytes) -> int:
    """Image frames in a GIF, by walking its block structure (no decoding)."""
    if b[:3] != b"GIF" or len(b) < 13:
        raise ValueError("not a GIF")
    flags = b[10]
    i = 13
    if flags & 0x80:
        i += 3 * (2 << (flags & 7))
    n = 0
    while i < len(b):
        t = b[i]
        if t == 0x3B:
            break
        if t == 0x21:  # extension: label, then sub-blocks
            i += 2
            while i < len(b) and b[i]:
                i += 1 + b[i]
            i += 1
        elif t == 0x2C:  # image descriptor
            n += 1
            if i + 9 >= len(b):
                break
            f = b[i + 9]
            i += 10
            if f & 0x80:
                i += 3 * (2 << (f & 7))
            i += 1  # LZW minimum code size
            while i < len(b) and b[i]:
                i += 1 + b[i]
            i += 1
        else:
            break
    return n


def gif_size(b: bytes) -> tuple[int, int]:
    return struct.unpack("<HH", b[6:10])


def meta_frames(meta) -> int | None:
    """frameCount from MediaWiki file metadata, in either API format."""
    if isinstance(meta, dict):
        v = meta.get("frameCount")
    else:
        v = next((m.get("value") for m in meta or [] if m.get("name") == "frameCount"), None)
    try:
        return int(v) if v is not None else None
    except (TypeError, ValueError):
        return None


def _norm(name: str) -> str:
    return urllib.parse.unquote(name).replace(" ", "_")


def predict(client, limit: int = DEFAULT_LIMIT, log=print) -> dict:
    rows, cont = [], {}
    while True:
        d = client.api({"action": "query", "list": "allimages", "aimime": "image/gif",
                        "ailimit": "50", "aiprop": "url|size|mime|metadata", **cont})
        for im in d.get("query", {}).get("allimages", []):
            fc = meta_frames(im.get("metadata"))
            w, h = im.get("width"), im.get("height")
            area = w * h * fc if (fc and w and h) else None
            rows.append({"name": im["name"], "w": w, "h": h, "frames": fc, "area": area,
                         "bytes": im.get("size"), "url": im.get("url"),
                         "predicted_flat": bool(area and fc > 1 and area > limit)})
        if "continue" not in d:
            break
        cont = d["continue"]
        if len(rows) % 1000 < 50:
            log(f"gifs: {len(rows)} listed")
    flat = [r for r in rows if r["predicted_flat"]]
    return {"api": client.api_url, "limit": limit, "gifs": len(rows),
            "animated": sum(1 for r in rows if (r["frames"] or 0) > 1),
            "predicted_flat": len(flat),
            "without_frame_count": sum(1 for r in rows if r["frames"] is None),
            "rows": rows}


def confirm(zim, predicted: dict | None = None) -> dict:
    a = open_archive(zim)
    res = []
    for e in iter_entries(a):
        if e.is_redirect:
            continue
        it = e.get_item()
        if it.mimetype != "image/gif":
            continue
        b = bytes(it.content)
        try:
            w, h = gif_size(b)
            n = count_frames(b)
        except (ValueError, struct.error):
            continue
        res.append({"path": e.path, "name": _norm(e.path.rsplit("/", 1)[-1]), "w": w, "h": h,
                    "frames": n, "bytes": len(b)})
    out = {"zim": str(zim), "gifs": len(res),
           "single_frame": sum(1 for r in res if r["frames"] == 1), "rows": res}
    if predicted:
        from zimrose.wiki import file_name_candidates

        by_name = {_norm(r["name"]): r for r in predicted.get("rows", [])}
        mismatches = []
        for r in res:
            m = next((by_name[c] for c in file_name_candidates(r["path"]) if c in by_name), None)
            if not m:
                continue
            r["original_frames"] = m["frames"]
            r["predicted_flat"] = m["predicted_flat"]
            r["flattened"] = (m["frames"] or 1) > 1 and r["frames"] == 1
            if r["predicted_flat"] != r["flattened"]:
                mismatches.append(r["path"])
        out["flattened"] = sum(1 for r in res if r.get("flattened"))
        out["mismatches"] = mismatches
    return out


def probe(client, items: list[str], limit: int = DEFAULT_LIMIT) -> list[dict]:
    out = []
    for item in items:
        name, _, width = item.partition(":")
        q = {"action": "query", "titles": "File:" + name.replace("_", " "), "prop": "imageinfo",
             "iiprop": "url|size|metadata"}
        if width:
            q["iiurlwidth"] = width
        d = client.api(q)
        pages = d.get("query", {}).get("pages", [])
        ii = (pages[0].get("imageinfo") or [None])[0] if pages else None
        if not ii:
            out.append({"name": name, "error": "no such file"})
            continue
        fc = meta_frames(ii.get("metadata"))
        url = ii.get("thumburl") or ii["url"]
        url = urllib.parse.urljoin(client.api_url, url)
        n = count_frames(client.get(url))
        area = ii["width"] * ii["height"] * fc if fc else None
        out.append({"name": name, "w": ii["width"], "h": ii["height"], "frames": fc,
                    "area": area, "served": "thumbnail" if ii.get("thumburl") else "original",
                    "url": url, "served_frames": n,
                    "flattened": n == 1 and (fc or 1) > 1,
                    "above_limit": bool(area and area > limit)})
    return out


# --------------------------------------------------------------------------- CLI


def add_arguments(sp: argparse.ArgumentParser) -> None:
    sub = sp.add_subparsers(dest="gifs_cmd", metavar="<step>")

    def wiki_args(p):
        p.add_argument("--api", required=True, help="the wiki's api.php URL")
        p.add_argument("--user-agent", required=True,
                       help="User-Agent with your contact details, e.g. 'MyArchive/1.0 (you@example.org)'")
        p.add_argument("--delay", type=float, default=1.0, help="seconds between requests (default 1)")
        p.add_argument("--limit", type=int, default=DEFAULT_LIMIT,
                       help=f"the wiki's $wgMaxAnimatedGifArea (default {DEFAULT_LIMIT:,})")

    p = sub.add_parser("predict", help="list the wiki's GIFs and flag those above the limit")
    wiki_args(p)
    p.add_argument("--out", required=True, help="write the prediction JSON here")

    p = sub.add_parser("confirm", help="count the frames of every GIF in a ZIM")
    p.add_argument("zim", help="the ZIM to read")
    p.add_argument("--predict", help="a prediction file from 'predict' to check against")
    p.add_argument("--out", help="write the full result as JSON here")

    p = sub.add_parser("probe", help="count the frames the wiki serves for a few files")
    wiki_args(p)
    p.add_argument("files", nargs="+", metavar="NAME[:WIDTH]",
                   help="file name without File:, optionally with a thumbnail width")

    p = sub.add_parser("frames", help="count the frames of local GIF files")
    p.add_argument("files", nargs="+", help="GIF files")


def _client(args):
    from zimrose.wiki import WikiClient

    return WikiClient(args.api, args.user_agent, delay=args.delay)


def run(args: argparse.Namespace) -> int:
    cmd = getattr(args, "gifs_cmd", None)
    err = lambda s: print(s, file=sys.stderr)  # noqa: E731
    if cmd == "predict":
        r = predict(_client(args), args.limit, log=err)
        Path(args.out).write_text(json.dumps(r, indent=1, ensure_ascii=False) + "\n",
                                  encoding="utf-8")
        print(f"{r['gifs']} GIFs, {r['animated']} animated, {r['predicted_flat']} predicted "
              f"flat (area > {r['limit']:,})")
        for row in r["rows"]:
            if row["predicted_flat"]:
                print(f"  {row['name']}: {row['w']}x{row['h']} x {row['frames']} = {row['area']:,}")
        if r["without_frame_count"]:
            print(f"  {r['without_frame_count']} files have no frameCount in their metadata")
        return 0
    if cmd == "confirm":
        pred = json.loads(Path(args.predict).read_text(encoding="utf-8")) if args.predict else None
        r = confirm(args.zim, pred)
        print(f"{r['gifs']} GIFs in the ZIM, {r['single_frame']} single-frame")
        if pred:
            print(f"{r['flattened']} flattened; {len(r['mismatches'])} differ from the prediction")
            for p in r["mismatches"]:
                print(f"  MISMATCH {p}")
        for row in r["rows"]:
            if row.get("flattened"):
                print(f"  flattened: {row['path']} ({row['original_frames']} frames on the wiki)")
        if args.out:
            Path(args.out).write_text(json.dumps(r, indent=1, ensure_ascii=False) + "\n",
                                      encoding="utf-8")
        return 1 if pred and r["mismatches"] else 0
    if cmd == "probe":
        for r in probe(_client(args), args.files, args.limit):
            if "error" in r:
                print(f"{r['name']}: {r['error']}")
                continue
            state = "FLAT" if r["flattened"] else "animated" if r["served_frames"] > 1 else "single"
            print(f"{r['name']}: original {r['w']}x{r['h']}, {r['frames']} frames, area "
                  f"{r['area'] or 0:,}; served {r['served']} has {r['served_frames']} frames "
                  f"[{state}; above limit: {r['above_limit']}]")
        return 0
    if cmd == "frames":
        for f in args.files:
            b = Path(f).read_bytes()
            try:
                print(f"{f}: {count_frames(b)} frames, {'x'.join(map(str, gif_size(b)))}")
            except ValueError as e:
                print(f"{f}: {e}")
        return 0
    raise ZimRoseError("choose a step: predict, confirm, probe or frames "
                       "(zimrose inspect gifs --help)")

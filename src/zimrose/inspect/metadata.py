"""``zimrose inspect metadata``: check a ZIM's metadata against rules.

Rules are a YAML file. Each top-level key names a metadata key and the checks
its value must pass; a few top-level keys are special::

    required: [Title, Name, Description, Language, Date, Creator, Publisher, Source]
    Name:         {pattern: '^[a-z0-9]+_[a-z]{2}$'}
    Description:  {max: 80, forbid: [offline]}
    Publisher:    {equals: openZIM}
    Flavour:      {empty: true}
    Source:       {pattern: '^https://'}
    any_key:      {forbid: [devbox, mylaptop]}  # every metadata value
    Tags:         {match_content: true}         # _pictures/_videos agree with the entries
    illustration: {reject_placeholder: true}    # not blank, one colour or MediaWiki's logo
    filename:     '{Title}_en_{date}.zim'

Checks on a metadata key:

``pattern``       a regular expression the value must contain a match for
``max``, ``min``  length limits, in characters (combining marks not counted)
``forbid``        words the value must not contain (whole words, any case)
``equals``        the exact value; ``one_of``: a list of allowed values
``empty``         true: absent or empty; false: present and not empty
``differs_from``  another key whose value this one must not repeat
``match_content`` (Tags) ``_pictures`` and ``_videos`` agree with the image
                  and video entries; a mapping may set ``ignore`` (path
                  prefixes not counted), ``min_pictures`` and ``min_videos``
``warn``          true: report a breach as a warning that does not fail

``illustration`` takes ``valid`` (a 48x48 PNG) and ``reject_placeholder``
(fully transparent, a single colour, or MediaWiki's default logo).
``filename`` is a template for the ZIM's file name: ``{Key}`` stands for
that metadata value (a space in it may be written as space, ``_``, ``-`` or
nothing) and ``{date}`` for the Date as YYYY-MM-DD or YYYY-MM.

``--rules`` is repeatable. ``--rules openzim`` names the bundled openZIM
conventions, which are what runs when no rules are given. Exit status 0
when nothing fails (warnings allowed), 1 otherwise.
"""

from __future__ import annotations

import argparse
import io
import json
import re
import unicodedata
from dataclasses import asdict, dataclass
from importlib import resources
from pathlib import Path

from zimrose.progress import Progress, quiet
from zimrose.zimio import ZimRoseError, iter_by_path, open_archive

ILLUSTRATION = "Illustration_48x48@1"
BUNDLED = {"openzim": "metadata-openzim.yaml"}

KEY_CHECKS = {"pattern", "max", "min", "forbid", "equals", "one_of", "empty",
              "differs_from", "match_content", "warn"}
ILLUSTRATION_CHECKS = {"valid", "reject_placeholder", "warn"}
CONTENT_DEFAULT_IGNORE = ("_mw_/", "_res_/", "_zim_static/")

# 64-bit difference hashes of MediaWiki's default logos, as _dhash() computes
# them: the "Set $wgLogo" placeholder of 1.27 and earlier, the "Set $wgLogos"
# sunflower of 1.31 onwards (PNG and SVG), and the MediaWiki sunflower.
PLACEHOLDER_HASHES = {
    "MediaWiki default logo (1.27 and earlier)": 0xA0B4E574944DE870,
    "MediaWiki default logo (1.31 and later)": 0x71F0CC9696CCE870,
    "MediaWiki default logo (SVG)": 0x70E0CC9696CCE879,
    "MediaWiki logo": 0x70C08C96868CE870,
}
PLACEHOLDER_DISTANCE = 5


@dataclass
class Finding:
    source: str
    key: str
    check: str
    message: str
    level: str = "error"


# --------------------------------------------------------------------------- rules


def load_rules(spec: str) -> tuple[str, dict]:
    """Read one rules file, or a bundled set by name. Returns (label, rules)."""
    try:
        import yaml
    except ImportError:  # pragma: no cover - PyYAML is a dependency
        raise ZimRoseError("reading rules needs PyYAML: pip install pyyaml") from None
    if spec in BUNDLED and not Path(spec).exists():
        text = resources.files("zimrose.data").joinpath(BUNDLED[spec]).read_text(encoding="utf-8")
        label = spec
    else:
        path = Path(spec)
        if not path.is_file():
            raise ZimRoseError(f"no such rules file: {spec} (bundled: {', '.join(BUNDLED)})")
        text, label = path.read_text(encoding="utf-8"), path.name
    try:
        rules = yaml.safe_load(text) or {}
    except yaml.YAMLError as e:
        raise ZimRoseError(f"{label}: not valid YAML ({e})") from None
    if not isinstance(rules, dict):
        raise ZimRoseError(f"{label}: rules must be a mapping of keys to checks")
    validate_rules(rules, label)
    return label, rules


def validate_rules(rules: dict, label: str = "rules") -> None:
    """Refuse unknown checks and wrong types, so a typo is not a silent pass."""
    def bad(msg: str):
        raise ZimRoseError(f"{label}: {msg}")

    for key, value in rules.items():
        if key == "required":
            if not isinstance(value, list) or not all(isinstance(k, str) for k in value):
                bad("'required' must be a list of key names")
        elif key == "filename":
            if not isinstance(value, str):
                bad("'filename' must be a template string")
        elif key == "illustration":
            if not isinstance(value, dict):
                bad("'illustration' must be a mapping of checks")
            if unknown := set(value) - ILLUSTRATION_CHECKS:
                bad(f"unknown illustration checks {sorted(unknown)}; "
                    f"known: {sorted(ILLUSTRATION_CHECKS)}")
        else:
            if not isinstance(value, dict):
                bad(f"'{key}' must be a mapping of checks, e.g. {{pattern: '...'}}")
            if unknown := set(value) - KEY_CHECKS:
                bad(f"unknown checks for '{key}': {sorted(unknown)}; known: {sorted(KEY_CHECKS)}")
            if "match_content" in value and key != "Tags":
                bad("match_content applies to Tags only")
            for opt in ("max", "min"):
                if opt in value and not isinstance(value[opt], int):
                    bad(f"'{key}.{opt}' must be a whole number")
            for opt in ("forbid", "one_of"):
                if opt in value and not isinstance(value[opt], list):
                    bad(f"'{key}.{opt}' must be a list")
            if "pattern" in value:
                try:
                    re.compile(str(value["pattern"]))
                except re.error as e:
                    bad(f"'{key}.pattern' is not a valid regular expression ({e})")


# --------------------------------------------------------------------------- helpers


def text_length(value: str) -> int:
    """Characters as a reader counts them: combining marks and joiners are not counted."""
    return sum(1 for ch in unicodedata.normalize("NFC", value)
               if not unicodedata.combining(ch) and ch not in "\u200d\ufe0e\ufe0f")


def _word_rx(word: str) -> re.Pattern:
    return re.compile(rf"(?<![A-Za-z0-9]){re.escape(str(word))}(?![A-Za-z0-9])", re.I)


def parse_tags(value: str) -> dict[str, str]:
    """``_pictures:no;_videos:yes;foo`` as ``{"_pictures": "no", "_videos": "yes", "foo": ""}``."""
    out = {}
    for tag in value.split(";"):
        tag = tag.strip()
        if tag:
            k, _, v = tag.partition(":")
            out[k] = v
    return out


def _flatten(png: bytes):
    from PIL import Image

    im = Image.open(io.BytesIO(png))
    im.load()
    return im.convert("RGBA")


def _dhash(im) -> int:
    """64-bit difference hash, on white, cropped to the drawn part."""
    from PIL import Image

    bg = Image.new("RGBA", im.size, (255, 255, 255, 255))
    bg.alpha_composite(im)
    g = bg.convert("L")
    box = g.point(lambda v: 255 if v < 245 else 0).getbbox()
    if box:
        g = g.crop(box)
    px = g.resize((9, 8), Image.Resampling.LANCZOS).tobytes()
    bits = 0
    for y in range(8):
        for x in range(8):
            bits = (bits << 1) | (px[y * 9 + x] > px[y * 9 + x + 1])
    return bits


def placeholder_reason(png: bytes) -> str | None:
    """Why this illustration is a placeholder, or None if it looks like a real logo."""
    im = _flatten(png)
    lo_hi = im.getextrema()
    if lo_hi[3][1] == 0:
        return "fully transparent"
    if all(hi - lo <= 8 for lo, hi in lo_hi):
        return "a single colour"
    h = _dhash(im)
    for name, ref in PLACEHOLDER_HASHES.items():
        if bin(h ^ ref).count("1") <= PLACEHOLDER_DISTANCE:
            return name
    return None


def filename_regex(template: str, meta: dict[str, str]) -> tuple[re.Pattern | None, list[str]]:
    """The file-name template as a regex; also the placeholders the ZIM has no value for."""
    parts, missing, pos = [], [], 0
    for m in re.finditer(r"\{([^{}]+)\}", template):
        parts.append(re.escape(template[pos:m.start()]))
        pos = m.end()
        name = m.group(1)
        if name == "date":
            d = meta.get("Date", "")
            if not d:
                missing.append("Date")
                continue
            alts = {d, d[:7]}
            parts.append("(?:" + "|".join(re.escape(a) for a in sorted(alts, key=len,
                                                                        reverse=True)) + ")")
        elif meta.get(name):
            words = re.split(r"\s+", meta[name].strip())
            parts.append("(?:[ _-]+|)".join(re.escape(w) for w in words))
        else:
            missing.append(name)
    parts.append(re.escape(template[pos:]))
    if missing:
        return None, missing
    return re.compile("^" + "".join(parts) + "$"), []


# --------------------------------------------------------------------------- checks


class _Facts:
    """What the checks read from the ZIM, gathered once."""

    def __init__(self, zim, progress: Progress | None = None) -> None:
        self.path = Path(zim)
        self._progress = progress
        a = open_archive(zim)
        self.keys = set(a.metadata_keys)
        self.meta = {k: bytes(a.get_metadata(k)).decode("utf-8", "replace")
                     for k in a.metadata_keys if not k.startswith("Illustration_")}
        self.illustration = bytes(a.get_metadata(ILLUSTRATION)) if ILLUSTRATION in self.keys else None
        self._archive = a
        self._content: dict | None = None

    def content(self, ignore: tuple[str, ...]) -> dict:
        if self._content is None:
            imgs, vids = [], []
            prog = self._progress or quiet("match_content")
            prog.total, prog.unit = self._archive.entry_count, "entries"
            for n, e in enumerate(iter_by_path(self._archive), 1):
                if n % 1000 == 0:
                    prog.update(n)
                if e.is_redirect:
                    continue
                mime = e.get_item().mimetype.lower()
                if mime.startswith("image/"):
                    imgs.append(e.path)
                elif mime.startswith("video/"):
                    vids.append(e.path)
            prog.update(self._archive.entry_count)
            prog.finish()
            self._content = {"pictures": imgs, "videos": vids}
        return {k: [p for p in v if not p.startswith(ignore)] for k, v in self._content.items()}


def check(zim, rules: dict, source: str = "rules", facts: _Facts | None = None) -> list[Finding]:
    """Every breach of ``rules`` in the ZIM's metadata."""
    f = facts or _Facts(zim)
    out: list[Finding] = []

    def add(key, chk, msg, level="error"):
        out.append(Finding(source, key, chk, msg, level))

    for key in rules.get("required", []):
        k = ILLUSTRATION if key.lower() == "illustration" else key
        if k == ILLUSTRATION:
            if f.illustration is None:
                add(key, "required", "missing")
        elif not f.meta.get(k, "").strip():
            add(key, "required", "missing" if k not in f.meta else "empty")

    for key, checks in rules.items():
        if key in ("required", "filename", "illustration"):
            continue
        targets = sorted(f.meta) if key == "any_key" else [key]
        level = "warn" if checks.get("warn") else "error"
        for k in targets:
            out += [Finding(source, k, c, m, level) for c, m in _check_value(k, checks, f)]

    if "illustration" in rules:
        ill = rules["illustration"]
        level = "warn" if ill.get("warn") else "error"
        if f.illustration is None:
            if ill.get("valid") or ill.get("reject_placeholder"):
                add("illustration", "valid", f"no {ILLUSTRATION}", level)
        else:
            try:
                im = _flatten(f.illustration)
            except Exception as e:
                add("illustration", "valid", f"not a readable image ({e})", level)
            else:
                if ill.get("valid") and im.size != (48, 48):
                    add("illustration", "valid", f"{im.size[0]}x{im.size[1]}, not 48x48", level)
                if ill.get("valid") and not f.illustration.startswith(b"\x89PNG"):
                    add("illustration", "valid", "not a PNG", level)
                if ill.get("reject_placeholder") and (why := placeholder_reason(f.illustration)):
                    add("illustration", "reject_placeholder", f"placeholder: {why}", level)

    if "filename" in rules:
        rx, missing = filename_regex(rules["filename"], f.meta)
        name = f.path.name
        if missing:
            add("filename", "filename",
                f"template names {', '.join(missing)}, which this ZIM has no value for")
        elif not rx.match(name):
            expected = rules["filename"]
            for k, v in sorted(f.meta.items()):
                expected = expected.replace("{" + k + "}", v.strip())
            expected = expected.replace("{date}", f.meta.get("Date", "")[:7] + "[-DD]")
            add("filename", "filename", f"{name!r} does not fit the template; expected {expected!r}")
    return out


def _check_value(key: str, c: dict, f: _Facts):
    present = key in f.meta
    v = f.meta.get(key, "")
    if "empty" in c:
        if c["empty"] and v.strip():
            yield "empty", f"must be empty, is {v!r}"
        elif not c["empty"] and not v.strip():
            yield "empty", "must not be empty"
    if "equals" in c and v != str(c["equals"]):
        yield "equals", f"is {v!r}, must be {str(c['equals'])!r}" if present else \
            f"missing, must be {str(c['equals'])!r}"
    if "one_of" in c and v not in [str(x) for x in c["one_of"]]:
        yield "one_of", f"is {v!r}, must be one of {c['one_of']}" if present else \
            f"missing, must be one of {c['one_of']}"
    if not present:
        return
    if "pattern" in c and not re.search(str(c["pattern"]), v):
        yield "pattern", f"{v!r} does not match {c['pattern']!r}"
    n = text_length(v)
    if "max" in c and n > c["max"]:
        yield "max", f"{n} characters; at most {c['max']}"
    if "min" in c and n < c["min"]:
        yield "min", f"{n} characters; at least {c['min']}"
    for word in c.get("forbid", []):
        if m := _word_rx(word).search(v):
            yield "forbid", f"contains {m.group(0)!r}"
    if (other := c.get("differs_from")) and f.meta.get(other) is not None \
            and v.strip() == f.meta[other].strip():
        yield "differs_from", f"repeats {other}"
    if mc := c.get("match_content"):
        opts = mc if isinstance(mc, dict) else {}
        ignore = tuple(opts.get("ignore", CONTENT_DEFAULT_IGNORE))
        found = f.content(ignore)
        tags = parse_tags(v)
        for tag, kind, least in (("_pictures", "pictures", opts.get("min_pictures", 1)),
                                 ("_videos", "videos", opts.get("min_videos", 1))):
            says_no = tags.get(tag, "").lower() == "no"
            has = len(found[kind]) >= least
            sample = ", ".join(found[kind][:3])
            if says_no and has:
                yield "match_content", (f"{tag}:no but the ZIM has {len(found[kind])} "
                                        f"{kind} entries ({sample}...)")
            elif not says_no and not has:
                yield "match_content", (f"{tag}:{tags.get(tag) or '(unset, meaning yes)'} but "
                                        f"the ZIM has {len(found[kind])} {kind} entries")


def check_all(zim, specs: list[str], progress: Progress | None = None) -> list[Finding]:
    facts = _Facts(zim, progress)
    out: list[Finding] = []
    for spec in specs or ["openzim"]:
        label, rules = load_rules(spec)
        out += check(zim, rules, label, facts)
    return out


# --------------------------------------------------------------------------- CLI


def add_arguments(sp: argparse.ArgumentParser) -> None:
    sp.add_argument("zim")
    sp.add_argument("--rules", action="append", default=[], metavar="FILE",
                    help="YAML rules file, or 'openzim' for the bundled conventions "
                    "(repeatable; default: openzim)")
    sp.add_argument("--json", action="store_true", help="print the findings as JSON")
    sp.add_argument("--quiet", "-q", action="store_true",
                    help="no progress lines on stderr while match_content reads the entries")


def run(args: argparse.Namespace) -> int:
    findings = check_all(args.zim, args.rules,
                         Progress("match_content", every=-1 if args.quiet else 15.0))
    errors = [x for x in findings if x.level == "error"]
    if args.json:
        print(json.dumps({"zim": str(args.zim), "rules": args.rules or ["openzim"],
                          "findings": [asdict(x) for x in findings], "ok": not errors},
                         indent=1, ensure_ascii=False))
        return 0 if not errors else 1
    for x in findings:
        tag = "FAIL" if x.level == "error" else "warn"
        print(f"  {tag} [{x.source}] {x.key} ({x.check}): {x.message}")
    warns = len(findings) - len(errors)
    if errors:
        print(f"FAIL: {len(errors)} problem(s)" + (f", {warns} warning(s)" if warns else ""))
        return 1
    print("PASS" + (f" with {warns} warning(s)" if warns else ""))
    return 0

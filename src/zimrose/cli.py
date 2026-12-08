"""The ``zimrose`` command.

One command with five verbs, sorted by what they do to the ZIM, plus the
``proxy`` capture helper. Each verb has its own subcommands. Subcommands that
are not built yet are listed with the release they are planned for, so
``zimrose <verb> --help`` already shows the whole map.
"""

from __future__ import annotations

import argparse
import importlib
import platform
import sys
from dataclasses import dataclass

from zimrose import __version__
from zimrose.zimio import ZimRoseError


@dataclass(frozen=True)
class Planned:
    name: str
    help: str
    release: str
    module: str | None = None  # set once built: the module with add_arguments() and run()


VERBS: dict[str, tuple[str, list[Planned]]] = {
    "hydrate": (
        "add content the source has but the scraper left out",
        [
            Planned("images", "fetch larger originals of thumbnailed images", "0.1", "zimrose.hydrate.images"),
            Planned("warc", "add files of any type recovered from WARC files", "0.4", "zimrose.hydrate.warc"),
            Planned("warc-images", "add images recovered from WARC files (warc limited to images)", "0.2", "zimrose.hydrate.warc_images"),
            Planned("media", "put audio and video players back and fetch linked media files", "0.4", "zimrose.hydrate.media"),
        ],
    ),
    "graft": (
        "add behaviour or parts the ZIM never carried",
        [
            Planned("viewer", "add the full-size image viewer page and link images to it", "0.1", "zimrose.graft.viewer"),
            Planned("widgets", "add offline collapsibles, infobox tabs and sortable tables", "0.2", "zimrose.graft.widgets"),
            Planned("tooltips", "replace native hover titles with script tooltips", "0.2", "zimrose.graft.tooltips"),
            Planned("footer", "add mwoffliner's per-article footer to a non-mwoffliner build", "0.4", "zimrose.graft.footer"),
            Planned("next-shim", "let a captured Next.js site run offline", "experimental"),
            Planned("zimit-pages", "join zimit-captured pages onto an mwoffliner ZIM", "experimental"),
        ],
    ),
    "prune": (
        "remove what is extraneous, broken or overgrown",
        [
            Planned("png", "recompress still PNGs losslessly with oxipng", "0.2", "zimrose.prune.png"),
            Planned("entries", "drop entries matching given paths, patterns or hosts", "0.2", "zimrose.prune.entries"),
            Planned("warc", "drop unwanted records from a WARC", "0.2", "zimrose.prune.warc"),
            Planned("chrome", "strip site navigation, header and service footer by selector", "0.4", "zimrose.prune.chrome"),
            Planned("rules", "print the path of the bundled zimit block rules", "0.2", "zimrose.prune.rules"),
        ],
    ),
    "brace": (
        "repair a structural fault, adding and removing nothing",
        [
            Planned("main-page", "move a zimit main page off a query-string path", "0.2", "zimrose.brace.main_page"),
            Planned("metadata", "set or correct metadata values and the illustration", "0.1", "zimrose.brace.metadata"),
            Planned("local-names", "replace a local wiki copy's host and names with the live wiki's", "0.4", "zimrose.brace.local_names"),
        ],
    ),
    "inspect": (
        "read-only checks",
        [
            Planned("changes", "fail on any difference the manifest does not list", "0.1", "zimrose.inspect.changes"),
            Planned("links", "check that every internal reference resolves", "0.1", "zimrose.inspect.links"),
            Planned("leaks", "search for local hosts, private IPs, paths and given names", "0.1", "zimrose.inspect.leaks"),
            Planned("info", "show metadata and counts", "0.1", "zimrose.inspect.info"),
            Planned("metadata", "check metadata against openZIM conventions or your own rules", "0.4", "zimrose.inspect.metadata"),
            Planned("find", "search entries, and which pages use an image", "0.1", "zimrose.inspect.find"),
            Planned("gifs", "predict and confirm flattened animated GIFs", "0.2", "zimrose.inspect.gifs"),
            Planned("facsimile", "check every article has the footer and no chrome is left", "0.4", "zimrose.inspect.facsimile"),
            Planned("render", "load pages in headless Chromium with the network blocked", "0.3", "zimrose.inspect.render"),
        ],
    ),
}

PROXY = Planned("proxy", "caching, retrying proxy for interrupted mwoffliner runs", "0.3", "zimrose.proxy")


def version_text() -> str:
    try:
        from libzim.version import get_libzim_version

        libzim = get_libzim_version()
    except Exception:  # pragma: no cover - libzim missing or broken
        libzim = "unavailable"
    return (
        f"zimrose {__version__} "
        f"(libzim {libzim}, Python {platform.python_version()}, {sys.platform})"
    )


def _not_yet(cmd: str, planned: Planned):
    def run(_args: argparse.Namespace) -> int:
        when = (
            "is experimental and not built yet"
            if planned.release == "experimental"
            else f"is planned for release {planned.release} and not built yet"
        )
        print(f"zimrose: '{cmd}' {when}.", file=sys.stderr)
        return 2

    return run


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="zimrose",
        description="Cultivate ZIM files made by mwoffliner and zimit. "
        "Commands that write always produce a new ZIM and leave the base untouched.",
    )
    parser.add_argument("--version", action="version", version=version_text())
    verbs = parser.add_subparsers(dest="verb", metavar="<verb>")

    for verb, (verb_help, commands) in VERBS.items():
        vp = verbs.add_parser(verb, help=verb_help, description=verb_help)
        subs = vp.add_subparsers(dest="command", metavar="<command>")
        for planned in commands:
            label = planned.help + (
                " [experimental]" if planned.release == "experimental"
                else f" [planned for {planned.release}]"
            )
            if planned.module:
                mod = importlib.import_module(planned.module)
                sp = subs.add_parser(planned.name, help=planned.help,
                                     description=(mod.__doc__ or planned.help).strip(),
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
                mod.add_arguments(sp)
                sp.set_defaults(func=mod.run)
                continue
            sp = subs.add_parser(planned.name, help=label, description=label)
            sp.set_defaults(func=_not_yet(f"{verb} {planned.name}", planned))
        vp.set_defaults(func=lambda _a, vp=vp: (vp.print_help(), 1)[1])

    mod = importlib.import_module(PROXY.module)
    pp = verbs.add_parser(PROXY.name, help=PROXY.help, description=(mod.__doc__ or PROXY.help).strip(),
                          formatter_class=argparse.RawDescriptionHelpFormatter)
    mod.add_arguments(pp)
    pp.set_defaults(func=mod.run)
    return parser


def join_dash_values(argv: list[str]) -> list[str]:
    """``--prefix -/host/`` as ``--prefix=-/host/``.

    argparse reads a value that starts with ``-`` as an option of its own.
    zimit paths start with ``-/``, which no option does, so such a value is
    joined to the long option before it.
    """
    out: list[str] = []
    for tok in argv:
        if (tok.startswith("-/") and out and out[-1].startswith("--")
                and "=" not in out[-1] and out[-1] != "--"):
            out[-1] = f"{out[-1]}={tok}"
        else:
            out.append(tok)
    return out


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(join_dash_values(sys.argv[1:] if argv is None else list(argv)))
    if not getattr(args, "func", None):
        parser.print_help()
        return 1
    try:
        return int(args.func(args) or 0)
    except ZimRoseError as e:
        print(f"zimrose: {e}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("zimrose: interrupted", file=sys.stderr)
        return 130


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())

"""``zimrose prune rules``: the bundled crawl-time block rules for zimit.

ZimRose ships ``thirdparty-block.yaml``, Browsertrix Crawler block rules that
keep analytics, ad networks, social widgets and consent managers out of a
zimit capture in the first place. This command prints the file's path, so it
can be mounted into a zimit run::

    docker run -v "$(zimrose prune rules):/cfg/block.yaml:ro" -v "$PWD:/output" \\
      ghcr.io/openzim/zimit zimit --seeds https://wiki.example.org/ --name example \\
      --config /cfg/block.yaml --blockAds 1

``--show`` prints the rules themselves, and ``--copy FILE`` writes them to a
file of your own to edit. Read the comments in the file before use: the
consent-manager rule must be removed for sites that hide content until their
consent script runs.
"""

from __future__ import annotations

import argparse
import shutil
import sys
from importlib import resources
from pathlib import Path

from zimrose.zimio import ZimRoseError

NAME = "thirdparty-block.yaml"


def rules_path() -> Path:
    return Path(str(resources.files("zimrose").joinpath("data/" + NAME)))


def add_arguments(sp: argparse.ArgumentParser) -> None:
    sp.add_argument("--show", action="store_true", help="print the rules instead of the path")
    sp.add_argument("--copy", metavar="FILE", help="write the rules to FILE to edit")


def run(args: argparse.Namespace) -> int:
    path = rules_path()
    if args.copy:
        dst = Path(args.copy)
        if dst.exists():
            raise ZimRoseError(f"{dst} exists; choose a new name")
        shutil.copyfile(path, dst)
        print(f"wrote {dst}", file=sys.stderr)
    elif args.show:
        sys.stdout.write(path.read_text(encoding="utf-8"))
    else:
        print(path)
    return 0

# ZimRose

ZimRose enriches a ZIM file made by an existing scraper such as
[mwoffliner](https://github.com/openzim/mwoffliner) or
[zimit](https://github.com/openzim/zimit). It adds items the scraper left out,
cuts extraneous ones, repairs structural faults and inspects the result,
with every change recorded in a manifest.

Extends mwoffliner, zimit and zim-tools; not a replacement.

> **Status: alpha.** Every command in the table below works; the experimental
> grafts (`next-shim`, `zimit-pages`) are not built yet and say so when run.
> Provided as-is, without a support commitment.

ZimRose is an independent project. It is not part of openZIM or Kiwix and is
not endorsed by them.

## Commands

One command, `zimrose`, with five verbs.

| Verb | Effect on the ZIM |
|---|---|
| `hydrate` | Adds content the source has but the scraper left out |
| `graft` | Adds behavior or parts the ZIM never carried |
| `prune` | Removes what is extraneous, broken or overgrown |
| `brace` | Repairs a structural fault |
| `inspect` | Reads only |

`zimrose proxy` is a capture helper outside the five verbs,
adding a net that retains data from interrupted scrapes.

| Command | What it does | Release |
|---|---|---|
| `hydrate images` | Fetches larger originals of thumbnailed images | 0.1 |
| `hydrate warc` | Adds files of any type recovered from WARC files (`warc-images`: images only) | 0.4 (0.2) |
| `hydrate media` | Puts audio and video players back and fetches linked media and PDF files | 0.4 |
| `graft viewer` | Adds the full-size image viewer page and links images to it | 0.1 |
| `graft widgets` | Adds offline collapsibles, infobox tabs and sortable tables | 0.2 |
| `graft tooltips` | Replaces native hover titles with script tooltips | 0.2 |
| `graft footer` | Adds mwoffliner's per-article footer to zimit, local-copy and custom builds | 0.4 |
| `prune png` | Recompresses still PNGs losslessly with oxipng | 0.2 |
| `prune entries` | Drops entries matching given paths, patterns or hosts | 0.2 |
| `prune rules` | Prints the bundled zimit block rules | 0.2 |
| `prune warc` | Drops unwanted records from a WARC | 0.2 |
| `prune chrome` | Strips a site's navigation, header and service footer, by a per-wiki selector file | 0.4 |
| `brace main-page` | Moves a zimit main page off a query-string path | 0.2 |
| `brace metadata` | Sets or corrects metadata values and icons | 0.1 |
| `brace local-names` | Replaces a local wiki copy's host and names with the live wiki's | 0.4 |
| `inspect changes` | Fails on any difference the manifest does not list | 0.1 |
| `inspect links` | Checks that every internal reference resolves | 0.1 |
| `inspect leaks` | Searches for local hosts, private IPs, paths and given names | 0.1 |
| `inspect info`, `inspect find` | Metadata, counts, search, image use | 0.1 |
| `inspect metadata` | Checks metadata against the openZIM conventions or a rules file of your own | 0.4 |
| `inspect facsimile` | Checks every article has the footer and no site chrome is left | 0.4 |
| `inspect gifs` | Predicts and confirms flattened animated GIFs | 0.2 |
| `inspect render` | Loads pages in headless Chromium with the network cut off and exercises the widgets | 0.3 |
| `proxy serve`, `proxy certs` | Caching, retrying proxy for interrupted mwoffliner runs | 0.3 |

## Quick start

With Docker (recommended, and the only supported way to write large ZIMs on
Windows):

```sh
docker run --rm -v "$PWD":/w ghcr.io/ogrueb/zimrose zimrose --version
```

The `-render` tags (`ghcr.io/ogrueb/zimrose:latest-render`) add Chromium for
`zimrose inspect render`.

A typical run on an mwoffliner ZIM:

```sh
zimrose hydrate images wiki.zim wiki-full.zim --mode full \
  --api https://wiki.example.org/w/api.php \
  --user-agent "MyArchive/1.0 (you@example.org)" --cache ./cache
zimrose graft viewer wiki-full.zim wiki-viewer.zim
zimrose brace metadata wiki-viewer.zim wiki-final.zim --set "Title=Example Wiki"
zimrose inspect changes wiki-viewer.zim wiki-final.zim
zimrose inspect links wiki-final.zim
zimrose inspect leaks wiki-final.zim --live-host wiki.example.org
zimrose inspect metadata wiki-final.zim --rules openzim --rules my-rules.yaml
```

A zimit capture of a wiki takes other steps:

```sh
zimrose prune entries site.zim site-trim.zim --host googletagmanager.com --dry-run
zimrose prune entries site.zim site-trim.zim --host googletagmanager.com
zimrose graft viewer site-trim.zim site-viewer.zim   # no options needed for zimit
zimrose graft widgets site-viewer.zim site-widgets.zim
zimrose graft tooltips site-widgets.zim site-tips.zim
zimrose prune png site-tips.zim site-final.zim
zimrose inspect render site-final.zim --sample 200   # needs the render extra or the -render image
```

A long mwoffliner capture behind the caching proxy, so an outage or a crash
costs nothing on the rerun (see [docs/proxy.md](https://github.com/Ogrueb/ZimRose/blob/main/docs/proxy.md)):

```sh
zimrose proxy certs ./certs wiki.example.org
zimrose proxy serve --origin https://wiki.example.org --cache ./cache \
  --listen-https 443 --cert certs/leaf.pem --key certs/leaf.key
```

Each writing step leaves its input untouched and writes a manifest beside its
output. See [docs/](https://github.com/Ogrueb/ZimRose/blob/main/docs/README.md) for every command and for
[using ZimRose from Python](https://github.com/Ogrueb/ZimRose/blob/main/docs/library.md).

With pip (Python 3.12 or newer):

```sh
pip install zimrose            # core
pip install "zimrose[warc]"    # adds warcio and lxml
pip install "zimrose[render]"  # adds Playwright; then: playwright install chromium
zimrose --version
```

## Design rules

- **The base is only read.** Every change produces a new file.
- **Every change is declared** in a manifest, and `zimrose inspect changes`
  fails on anything else.
- **Polite by construction.** Commands that contact a wiki require a
  User-Agent with contact details, space their requests, back off on 429 and
  5xx, and resume from a cache.
- **No bypassing.** The proxy forwards the scraper's own headers, solves no
  challenges and never caches block pages.
- **Archives mirror the source.** ZimRose adds what the live site has; it does
  not correct or remove the site's content.
- **Nothing site-specific in the code.** Wiki addresses, names and ignore
  lists are arguments or user files.

## Platforms

Linux and the Docker image are fully supported. On Windows, reading works;
writing a ZIM over 2 GiB will be refused with a pointer to the image, because
older libzim releases wrote corrupt files there. The test suite carries a
regression test for that case (`ZIMROSE_SLOW=1 pytest tests/test_large_write.py`).

## Tested versions

| Component | Version |
|---|---|
| python-libzim | 4.1.0 (libzim 9.8.2) |
| oxipng (image) | 10.2.1 |
| Playwright (render image) | 1.65 with its Chromium |
| mwoffliner | 2.1.1: `wikipedia_en_ray-charles_maxi_2026-10` and `riskofrain2_en_all_maxi_2026-10` from the Kiwix library; `inspect render` also on ZIMs from mwoffliner 1.17.5 and 2.0.0 |
| zimit | 3.2.0 with warc2zim 2.4.0: `tobyrush.com_en_music-theory_2026-11` from the Kiwix library |

The commands rely on mwoffliner's layout: articles at the root, images under
`_assets_/<hash>/<File_name>`, styles and scripts under `_mw_/`. The zimit
commands rely on warc2zim 2's layout: entry paths that start with the host,
or from warc2zim 2.4 on with the `-/` replay marker and then the host;
queries percent-encoded in rewritten links; and the replay bootstrap that
`brace main-page` edits, in both its forms. The test suite builds synthetic
ZIMs of both shapes.

`hydrate images` was run against a live wiki (Risk of Rain 2 on wiki.gg) in
both modes, followed by `graft viewer`, `inspect changes`, `links` and
`leaks`.

`hydrate media` was run on a 20-page UESP capture made with mwoffliner 2.1.1
`--format novid` through `zimrose proxy`: all 394 empty players were put back
and 393 played in headless Chromium with the network blocked. The one that
didn't is an HEVC video with no WebM transcode on the wiki.

Before 0.4.0 the toolkit was run on full-size captures: `hydrate images` and
`graft viewer` on a 7.3 GB, 378,000-entry mwoffliner ZIM of the Old School
RuneScape Wiki, then `inspect changes` and `links` on the 18 GB result;
`hydrate media` on the UESP maxi ZIM, putting back 3,530 of its 3,534 empty
players; a full mwoffliner run through `zimrose proxy`, stopped and resumed;
`brace local-names` on a capture of a local wiki copy; and the facsimile
pass (`prune chrome`, `graft footer`, `inspect facsimile`) on a zimit
capture of a Wikidot wiki. The results were read in Kiwix desktop, Kiwix JS
and headless Chromium. On native Windows, `inspect render` works with
Playwright's headless shell (`--chromium`).

python-libzim 4.1 keeps the GIL in `add_illustration_info` while libzim
waits for its writer threads, which can hang a large write. ZimRose writes
illustrations through `add_metadata` instead, which releases it; code that
builds on `zimrose.zimio` gets the same.

## Development

```sh
python -m venv .venv && . .venv/bin/activate
pip install -e ".[test]"
pytest
python -m zimrose.testing.synthzim /tmp/synthetic.zim   # the test ZIM, on its own
```

## Roadmap

- **Reader-compatibility conversions for unsupported codecs.** `hydrate
  media` stores the wiki's files unmodified. A video that only exists in a
  codec Kiwix readers can't play (HEVC, for example) stays unplayable
  offline. An opt-in step could add a converted copy (WebM, made with
  ffmpeg) as an extra source next to the original, recorded in the manifest
  as a ZimRose addition. The same could apply to audio such as MIDI with no
  transcode on the wiki.
- The experimental grafts `next-shim` and `zimit-pages`.

## Releases

Each release is a tagged commit in this repository, with the Docker images
(`ghcr.io/ogrueb/zimrose:<version>` and `:<version>-render`) and the PyPI
package built from it. See [CHANGELOG.md](https://github.com/Ogrueb/ZimRose/blob/main/CHANGELOG.md).

## Licence

GPL-3.0-or-later. See [LICENSE](https://github.com/Ogrueb/ZimRose/blob/main/LICENSE).

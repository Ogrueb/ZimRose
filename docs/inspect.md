# inspect

Reads only. Exit status 0 means the check passed, 1 that it found problems,
2 a usage error.

## inspect changes

```sh
zimrose inspect changes BASE.zim OUT.zim [MANIFEST.json | --none]
```

Compares every entry (path, item or redirect, title, mimetype, content by
SHA-256, redirect target), the main page, metadata, illustrations and the
number of front articles. Any difference the manifest does not declare is a
failure. `--none` checks that two ZIMs are identical. Manifests from older
tools with the keys `added`, `replaced`, `removed`, `redirected`,
`metadata_edited`, `main_path` and `added_articles` are read as well.

## inspect links

```sh
zimrose inspect links ZIM [--ignore known.tsv] [--report unresolved.tsv]
```

Every internal reference in every HTML page (`href`, `src`, `poster`,
`data`, each `srcset` candidate, CSS `url()` in style attributes and
elements) and in every stylesheet must resolve to an entry. Links that are
broken on the live site stay broken in an archive; list them in `--ignore`
(`page<TAB>reference`, or a bare reference) to accept them.

## inspect leaks

```sh
zimrose inspect leaks ZIM [--name LOCALNAME ...] [--names-file F] [--live-host wiki.example.org] \
  [--db-name wikidb] [--ignore reviewed.tsv] [--report leaks.json]
```

Searches every path, title, redirect target, metadata value and text entry
for private IP addresses, local host names, URLs to dotless hosts,
filesystem paths, and the names you give. With `--live-host`, canonical
links must point to the live site; with `--db-name`, MediaWiki configuration
in the scripts must carry that database name. The Scraper metadata must be
tool names with versions only. Paths that drawing programs record inside SVG
files (`sodipodi:` and `inkscape:` attributes) come from the source wiki and
are not reported. Reviewed false positives go in `--ignore` as
`rule<TAB>exact match`.

## inspect info

```sh
zimrose inspect info ZIM [--json] [--quick]
```

Metadata, entry and article counts, main page, indexes, checksum,
illustrations, and counts by mimetype and top-level folder.

## inspect find

```sh
zimrose inspect find ZIM search "bud union"
zimrose inspect find ZIM title "Gra"
zimrose inspect find ZIM page Grafting [--html]
zimrose inspect find ZIM images Grafting
zimrose inspect find ZIM used-by Rose.jpg
zimrose inspect find ZIM path _assets_/full/
zimrose inspect find ZIM extract _assets_/h/Rose.jpg rose.jpg
```

`used-by` tries the full-text index first and reads every page when that
finds nothing (or with `--scan`), because file names are often not indexed.

## inspect gifs

```sh
zimrose inspect gifs predict --api https://wiki.example.org/w/api.php \
  --user-agent "MyArchive/1.0 (you@example.org)" --out gifs.json [--limit 12500000]
zimrose inspect gifs confirm BUILT.zim [--predict gifs.json] [--out result.json]
zimrose inspect gifs probe --api ... --user-agent ... Name.gif:220 [Other.gif ...]
zimrose inspect gifs frames a.gif b.gif
```

MediaWiki serves the first frame instead of an animated thumbnail when the
original's width x height x frame count exceeds `$wgMaxAnimatedGifArea`
(12,500,000 unless the wiki changed it; give the wiki's own value with
`--limit`). mwoffliner stores what the wiki serves, so those GIFs are stills
in the ZIM. `zimrose hydrate images` can bring the originals in.

- `predict` lists every GIF on the wiki (`list=allimages`, 50 a request,
  through the polite client) with its size and frame count, and flags those
  above the limit.
- `confirm` counts the frames of every GIF in a ZIM. With `--predict`, it
  matches files by name, marks those that have more frames on the wiki than
  in the ZIM as flattened, and exits 1 when that differs from the prediction.
- `probe` fetches what the wiki serves for a few files at a width and counts
  its frames: proof of the cause in a handful of requests.
- `frames` counts the frames of local files.

## inspect render

```sh
zimrose inspect render BUILT.zim [--sample 200 | --page PATH ... | --pages-file FILE]
  [--all-html] [--no-widgets] [--ignore REGEX ...] [--out report.json]
  [--shots DIR --shot PATH ...] [--server http://localhost:8080/content/<book>/]
```

Loads pages in headless Chromium with the network cut off, the way an offline
reader sees them. The ZIM is served by a small built-in server on 127.0.0.1
(or by a running kiwix-serve with `--server`). For every page it reports:

| Finding | Meaning |
|---|---|
| `script-error` | an uncaught exception on the page |
| `console-error` | an error the page logged (failed loads are reported as `failed-request` instead) |
| `failed-request` | a request for an entry that answered 4xx/5xx or failed, such as a missing image |
| `external` | a request that tried to leave the ZIM; it is blocked, as it would fail offline |
| `script-not-run` | the page links the `graft widgets` script but kept its `client-nojs` class |
| `widget` | a collapsible, tab set or sortable table that does not behave (below) |
| `load-failed` | the page did not load within `--timeout` seconds |

On pages with widgets it also clicks through them: a collapsible must start in
the state its markup gives (`mw-collapsed` or not) and its toggle must hide
and show it; only the first PortableInfobox tab pane shows at start and each
tab shows exactly its pane; a sortable header sorts ascending, then
descending, and keeps the same rows. Widgets no script set up are counted as
not driven, not failed. `--no-widgets` skips this.

By default every front article is loaded; `--sample N` spreads N pages over
the ZIM for a quick look at a large one. Exit status is 1 when anything is
reported. Faults the live site has too stay in the archive; leave them out
of the report with `--ignore REGEX` (matched against the finding's text,
such as a URL) or `--ignore-file`.

It needs Playwright and a Chromium: `pip install "zimrose[render]"` and
`playwright install chromium`, `--chromium PATH` (or `ZIMROSE_CHROMIUM`) for a
browser already installed, or the `-render` image:

```sh
docker run --rm -v "$PWD":/w ghcr.io/ogrueb/zimrose:latest-render \
  zimrose inspect render /w/BUILT.zim --sample 200
```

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
zimrose inspect links ZIM [--ignore known.tsv] [--report unresolved.tsv] \
  [--skip-viewer] [--exclude EXPR ...] [--jobs N] [--progress SECONDS | --quiet]
```

Every internal reference in every HTML page (`href`, `src`, `poster`,
`data`, each `srcset` candidate, CSS `url()` in style attributes and
elements) and in every stylesheet must resolve to an entry. Links that are
broken on the live site stay broken in an archive; list them in `--ignore`
(`page<TAB>reference`, or a bare reference) to accept them.

On a large ZIM this is the slowest inspect command, so it reads the pages in
`--jobs` worker processes (default: the CPU count, at most 8), looks
references up in a list of every entry path made in its first pass rather
than in the ZIM, and prints a progress line with an estimate of the time left
to stderr every 15 seconds (`--progress` to change, `--quiet` for none).
`--skip-viewer` leaves out the viewer pages `graft viewer` added (one per
image, all made from the same template; give a prefix if you set
`--viewer-prefix` there), and `--exclude` any other pages. Links to the left-out
pages from the pages that are checked must still resolve, and the summary
counts the pages left out.

## inspect leaks

```sh
zimrose inspect leaks ZIM [--name LOCALNAME ...] [--names-file F] [--live-host wiki.example.org] \
  [--db-name wikidb] [--ignore reviewed.tsv] [--report leaks.json]
```

Searches every path, title, redirect target, metadata value and text entry
for private IP addresses, local host names, URLs to dotless hosts,
filesystem paths, and the names you give. With `--live-host`, canonical
links must point to the live site; with `--db-name`, MediaWiki configuration
in the scripts must carry that database name, and without it, configuration
holding MediaWiki's installer default `my_wiki` is reported (pass
`--db-name my_wiki` if the live wiki really uses it). The Scraper metadata must be
tool names with versions only. Paths that drawing programs record inside SVG
files (`sodipodi:` and `inkscape:` attributes) come from the source wiki and
are not reported.

Reviewed false positives go in `--ignore`: one per line, the rule name as
the report shows it in brackets (not the entry path), a TAB, then the exact
matched text as the report quotes it (without the quotes, and with single
backslashes where the report doubles them). Blank lines and `#` comments are
skipped; a line without a TAB, with an unknown rule or with nothing after
the TAB stops the command with its line number. For example, with `→` for
the TAB:

```
# reviewed 2026-12-08: wiki content, also on the live site
private-ip→192.168.1.1
fs-path→C:\Program
bare-host→http://http
```

The rules are `private-ip`, `local-host`, `bare-host`, `fs-path`,
`local-name`, `canonical-host`, `scraper-nonneutral` and `db-name`. Typos
on the live wiki show up too: a link written `http://http://www.youtube.com/…`
is a `bare-host` match on `http://http`. It is the wiki's own content, so it
stays as it is and goes in the ignore file (the last line above).

For a ZIM built from a local copy of a wiki,
`zimrose brace local-names` fixes what this finds (see [brace](brace.md)).

## inspect info

```sh
zimrose inspect info ZIM [--json] [--quick]
```

Metadata, entry and article counts, main page, indexes, checksum,
illustrations, and counts by mimetype and top-level folder. The counts need a
pass over every entry, which on a large ZIM prints progress lines to stderr
(`--quiet` for none); `--quick` skips it.

## inspect metadata

```sh
zimrose inspect metadata ZIM [--rules openzim] [--rules my-rules.yaml] [--json]
```

Checks the metadata against rules. With no `--rules`, the bundled openZIM
conventions run: the mandatory keys and illustration, Description of at most
80 characters, LongDescription of at most 4000 that does not repeat it, Date
as YYYY-MM-DD, Language as ISO 639-3 codes, and a Title of at most 30
characters (a warning). `--rules` is repeatable, so a project's own file can
run alongside them.

A rules file is YAML. Each key names a metadata key and its checks:

```yaml
required: [Title, Name, Description, Language, Date, Creator, Publisher, Source]
Name:         {pattern: '^[a-z0-9]+_[a-z]{2}$'}
Description:  {max: 80, forbid: [offline]}
Publisher:    {equals: openZIM}
Flavour:      {empty: true}
Source:       {pattern: '^https://'}
any_key:      {forbid: [devbox, mylaptop]}
Tags:         {match_content: true}
illustration: {reject_placeholder: true}
filename:     '{Title}_en_{date}.zim'
```

| Check | Passes when |
|---|---|
| `required` | each key listed is present and not empty (`illustration` names the 48x48 illustration) |
| `pattern` | the value contains a match for the regular expression |
| `max`, `min` | the value's length in characters is within the limit (combining marks not counted) |
| `forbid` | none of the words appears, as a whole word, in any case |
| `equals`, `one_of` | the value is exactly the one given, or one of the list |
| `empty` | `true`: the key is absent or empty; `false`: it has a value |
| `differs_from` | the value does not repeat the named key's value |
| `match_content` | (Tags) `_pictures:no` and `_videos:no` hold only when the ZIM has no image or video entries, and the other way round. Entries under `_mw_/`, `_res_/` and `_zim_static/` are not counted; a mapping can set `ignore`, `min_pictures` and `min_videos` |
| `warn: true` | (with any of the above) a breach is reported but does not fail |

`any_key` applies its checks to every metadata value. `illustration` takes
`valid` (a 48x48 PNG) and `reject_placeholder`: fully transparent, a single
colour, or a MediaWiki default logo, matched by image fingerprint, also when
scaled or padded. `filename` is a template for the ZIM's own file name:
`{Key}` is that metadata value, where a space may be written as a space, `_`,
`-` or nothing, and `{date}` is the Date as YYYY-MM-DD or YYYY-MM. An unknown
check or a value of the wrong type is an error, so a typo does not pass
silently. Exit status 0 when nothing fails, 1 otherwise.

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

## inspect facsimile

```sh
zimrose inspect facsimile ZIM [--rules site-chrome.txt] [--remove SELECTOR ...] \
  [--live-host wiki.example.org] [--wiki-name NAME] [--unknown-licence] \
  [--pages REGEX [--non-front]] [--all-hosts] [--exclude REGEX ...] [--json]
```

Checks a build that did not come from mwoffliner against what mwoffliner
would have captured. Every article (chosen as `graft footer` chooses them:
the front articles that are HTML, in a zimit capture only those on the main
page's host; or `--pages`) must have the "is issued from" footer (`footer`), and the footer
must state a licence (`footer-licence`; "an unknown license" passes only
with `--unknown-licence`). With `--live-host`, the footer must link to that
host (`footer-host`); with `--wiki-name`, its link text must be that name
(`footer-name`). With chrome rules, no HTML page may still have an element
they match (`chrome`).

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
browser already installed, or the `-render` image.

On native Windows, two things tripped up the first runs. A newer pip
Playwright can want a newer browser build than the one `playwright install`
put there earlier; it says so, and `playwright install chromium` again fixes
it. And when a full `chrome.exe` will not start (as happened from a
sandboxed session), point `--chromium` at Playwright's headless shell, which
`playwright install chromium` installs beside it: `chrome-headless-shell.exe`
(`headless_shell.exe` in older builds) in a folder under
`%LOCALAPPDATA%\ms-playwright\chromium_headless_shell-<build>\`.

```sh
docker run --rm -v "$PWD":/w ghcr.io/ogrueb/zimrose:latest-render \
  zimrose inspect render /w/BUILT.zim --sample 200
```

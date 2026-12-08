# prune

Removes what is extraneous, broken or overgrown. Lossless recompression sits
here too, because the intent is a smaller file.

## prune png

```sh
zimrose prune png BASE.zim OUT.zim [--level 2] [--strip all|safe|none] \
  [--workers N] [--work-dir DIR] [--min-bytes N] [--oxipng PATH]
```

Runs every still PNG through [oxipng](https://github.com/oxipng/oxipng)
(`-o 2 --strip all` by default) and keeps the result only when it is smaller
and still a PNG. Animated PNGs (an `acTL` chunk before the image data) and
every other entry are copied byte for byte. The pixels do not change;
`--strip all` removes metadata chunks such as text and colour profiles, and
`--strip safe` keeps those that affect rendering.

oxipng runs in parallel, one process per CPU unless `--workers` says
otherwise. Results are kept in `--work-dir` (a temporary folder by default),
keyed by the PNG and the options, so a run interrupted and restarted with the
same folder picks up where it stopped. The manifest notes give the oxipng
version, the options and the bytes before and after.

The Docker image carries a pinned oxipng. Elsewhere, put it on the PATH or
pass `--oxipng`.

## prune entries

```sh
zimrose prune entries BASE.zim OUT.zim [--path PATH ...] [--paths-file FILE ...] \
  [--match REGEX ...] [--host HOST ...] [--keep REGEX ...] [--dry-run] [--report plan.json]
```

Drops entries by exact path (`--path`, or a `--paths-file` with one path a
line and `#` comments), by a regular expression on the path (`--match`), or,
in zimit ZIMs whose paths start with the host, by host and its subdomains
(`--host googletagmanager.com` drops `www.googletagmanager.com/...`, and
`-/www.googletagmanager.com/...` in the warc2zim 2.4 layout).
`--keep` protects paths whatever matched them.

A redirect to a dropped entry is dropped with it. A rule that would drop the
main page is an error. `--dry-run` prints, for each rule, how many entries
and bytes would go with a few examples, and writes nothing; `--report` saves
the full plan as JSON.

Dropping a third-party file leaves the page tags that referred to it, which
then point at a missing entry: inert offline, and listed by
`zimrose inspect links`. Removing that markup is a separate step.

The command never decides by itself that an entry is unused: pages can build
paths at runtime (`'cache/' + name + '.js'`), so pruning "orphans" would
break them. Name what should go.

## prune warc

```sh
zimrose prune warc WARC_OR_FOLDER... --out-dir DIR [--drop REGEX ...] [--host HOST ...] [--report FILE]
```

Copies WARC files to `--out-dir` without the records whose
`WARC-Target-URI` matches a `--drop` regular expression or lies on a
`--host`: requests, responses, revisits and metadata alike. Run warc2zim on
the copies to make a ZIM without that material. The inputs are only read
and are never written over. The report (`DIR/prune-warc.json` by default)
counts the records and bytes dropped per rule and file.

Needs the `warc` extra (`pip install "zimrose[warc]"`); the Docker image has
it.

## prune rules

```sh
zimrose prune rules            # the path of the bundled file
zimrose prune rules --show     # its contents
zimrose prune rules --copy my-rules.yaml
```

ZimRose ships `thirdparty-block.yaml`, Browsertrix Crawler block rules for
zimit that keep analytics, ad networks, social widgets and consent managers
out of a capture in the first place. Mount the file into the zimit container
and pass it with `--config`, together with `--blockAds 1`:

```sh
docker run -v "$(zimrose prune rules):/cfg/block.yaml:ro" -v "$PWD:/output" \
  ghcr.io/openzim/zimit zimit --seeds https://wiki.example.org/ --name example \
  --config /cfg/block.yaml --blockAds 1
```

With the Docker image the bundled path is inside the container; write a
copy to your folder instead:
`docker run --rm -v "$PWD":/w ghcr.io/ogrueb/zimrose zimrose prune rules --copy /w/block.yaml`.

Read the comments in the file first. In particular, some sites keep content
hidden until their consent-manager script runs: for those, copy the file
with `--copy`, delete the consent-manager rule, and use your copy. Do not set
`--blockMessage`, which would turn each blocked URL into an entry.

## prune chrome

```sh
zimrose prune chrome BASE.zim OUT.zim --rules site-chrome.txt [--remove SELECTOR ...] \
  [--style CSS ...] [--pages REGEX] [--exclude REGEX ...] [--no-hide] [--dry-run]
```

Strips the live site's chrome from a zimit capture, local copy or custom
build: side and top navigation, the logo header, and the host's footer links
(terms of service, privacy policy, support and status links). mwoffliner
never captures these. The rules are site-specific and live in a file of your
own, one per wiki or wiki host:

```text
# wiki.gg chrome
remove  #mw-navigation, #mw-head, .wikigg-header
remove  #footer-places, #footer-icons
style   #content { margin-left: 0 !important; }
```

`remove` takes CSS selectors (type, `#id`, `.class`, attribute tests, the
descendant and child combinators; no pseudo-classes) of elements to cut.
`style` adds a rule that closes the gap the chrome leaves, such as the
content column's margin, so no padding is left where it was. Lines starting
with `#` are comments.

Elements are cut from the page text; the rest of the page stays byte for
byte. The removed selectors are also hidden with `display: none`, with the
`style` rules, in a `<style id="zimrose-chrome">` in each page's head, so
chrome a script adds back at runtime stays hidden (`--no-hide` leaves the
hiding out). Running the command again replaces that element and cuts
nothing more.

Only chrome goes: a broken link in an article is the site's own and stays.
The files the chrome used (a logo, a skin script) are not dropped on their
own; check with `inspect find` and drop them with `prune entries`.
`--dry-run` prints, per selector, how many elements and pages it matches,
and lists the selectors that match nothing. A selector whose elements all
sit inside chrome another selector cuts (`#top-bar` inside `#header`) is
listed apart, as matching only inside removed chrome, both in the dry run
and in a real run's log and manifest: it did match, so it is not a typo,
and its `display: none` rule still hides the element if a script adds it
back.


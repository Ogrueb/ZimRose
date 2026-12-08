# brace

Repairs a structural fault, adding and removing no content.

## brace metadata

```sh
zimrose brace metadata BASE.zim OUT.zim --set "Title=Rose Wiki" --set-file LongDescription=long.txt \
  --drop Flavour --illustration icon.png [--resize]
```

Sets, adds or removes metadata values and replaces the 48x48 illustration.
Everything else is copied unchanged, and each edited key is listed under
`metadata_edited` in the manifest.

Values are checked against the openZIM conventions
(<https://wiki.openzim.org/wiki/Metadata>): Title at most 30 characters,
Description at most 80, LongDescription at most 4000, Date as `YYYY-MM-DD`,
Language as ISO 639-3 codes and Name without spaces or slashes. `--lenient`
writes a value anyway and records the breach in the manifest notes.

The illustration must be a 48x48 PNG; `--resize` scales and pads any image
to fit.

## brace local-names

```sh
zimrose brace local-names BASE.zim OUT.zim --live-url https://wiki.example.org/ \
  --local-host localwiki [--rename LocalSite=LiveSite] [--site-name "Example Wiki"] \
  [--db-name wikidb] [--set Name=example_en --set Creator="Example Wiki"] \
  [--name other-local-name] [--ignore reviewed.tsv] [--report check.json] [--no-check]
```

For a ZIM that mwoffliner built from a local copy of a wiki. Such a ZIM
names the copy's host, site name and database name in many places; this
command puts the live wiki's in their place, so nothing in the archive
points back to the machine it was built on.

`--live-url` is the address of a live page without its title
(`https://wiki.example.org/`, `https://example.org/wiki/`, or with `$1`
where the title goes). `--local-host` is the host mwoffliner fetched from
(repeatable).

- **Canonical links and other links to the local host.** A page URL
  (`http://localwiki/index.php/Title`; `--local-article-path` if the copy
  uses another) becomes the live page by title, encoded as MediaWiki does
  (`Bombie/Encounter`, `Guild_(Oathkeepers)`). Other URLs keep their path
  on the live host. Protocol-relative and JSON-escaped URLs in scripts are
  included.
- **Footer source link.** mwoffliner's "This page is issued from" link to
  the local host plus `oldid` becomes the live page by title, without
  `oldid`. `--site-name` sets the link text. The rest of the footer,
  licence sentence included, is left as it is.
- **MediaWiki configuration.** `wgServerName` becomes the live host.
  `--site-name` also sets `wgSiteName` (in `_mw_/mediawiki.base.js`), so
  give it the live wiki's name exactly as its own pages' `wgSiteName`
  shows it. With `--db-name`, `wgDBname`, `wgWikiID`, the cookie prefix and
  the module-store key become that name. Without `--db-name`, the check
  reports MediaWiki's installer default `my_wiki` if the copy kept it.
- **Names.** `--rename OLD=NEW` replaces every whole-word OLD
  (case-sensitive, plus its lower-case form for MediaWiki's namespace keys)
  in content, entry paths, titles, redirect targets and metadata. Give it
  the local site name: Project pages such as `LocalSite:About` move to
  `LiveSite:About`, and links and redirects follow.
- **Metadata.** `Source` naming the local copy becomes the live address,
  `Tags` loses tags naming it, other values get the rewrites above, and
  `--set KEY=VALUE` sets a value outright. If a value would still name the
  local copy (mwoffliner takes `Name` and `Creator` from the host), the
  command stops before writing and asks for `--set`.

The manifest lists the moved entries and counts each kind of rewrite, so
`inspect changes` accepts the result. Then the output is scanned as
`inspect leaks` would, with the local hosts, OLD names, `--name` values and
replaced database names as local names and the live host as the only
canonical host; exit status 1 if anything is left. The wiki's own content
(a router address on a help page, a path in a FAQ) is never changed: review
it and list it in `--ignore`, in the format shown under
[inspect leaks](inspect.md#inspect-leaks). A bad `--ignore` file stops the
command before it writes anything.

## brace main-page

```sh
zimrose brace main-page BASE.zim OUT.zim [--new-path PATH]
```

For zimit ZIMs whose main page sits on a query-string path, such as
`www.example.org/app/?sound=1`. warc2zim writes the length of each page's
own path into its replay bootstrap, so a reader that shows that URL with a
different escaping (`%3Fsound=1` or `?sound=1`) works out a wrong prefix,
and the page's runtime requests (scripts, data files) miss.

The command copies the page to the same path without the query and makes
the copy the main page. In the copy, the bootstrap's prefix expression
`current_url.substring(0, current_url.length - ("<path>".length))` becomes
`current_url.substring(0, current_url.indexOf("<new path>"))`, which no
escaping can upset. Nothing else in the page changes, and the replay still
reports the original URL, query included, to the page's own script. The old
path becomes a redirect to the copy, and so do redirects that pointed at it.

warc2zim 2.4 (zimit 3.2) puts every captured path after a `-/` replay
marker (`-/www.example.org/app/?sound=1`) and writes the bootstrap as a
`path` constant with `current_url.length - path.length`. That form becomes
`current_url.substring(0, current_url.indexOf("<new path>") + 2)`, so the
prefix still ends after the marker. Give a path that starts with `-/` as
`--new-path=-/...`, with the equals sign, so it is not read as an option.
Keep the new path in the same folder as the old one, so the page's relative
links still resolve.

A page whose bootstrap does not hold exactly one prefix expression is
refused, as is a new path that already exists.

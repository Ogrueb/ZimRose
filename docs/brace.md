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

# graft

Adds behaviour or parts the ZIM never carried.

## graft viewer

```sh
zimrose graft viewer BASE.zim OUT.zim [--min-display-width 48] [--skip-class CLASS ...]
```

Adds a full-size image viewer page for each article image, at
`_viewer_/<image path>.html`, and links the image to it.

The viewer shows the largest copy in the ZIM: the original added by
`zimrose hydrate images --mode full` when there is one, otherwise the image
itself. It has **Back**, **Invert image** and **Original file** controls, and
clicking the image switches between fit-to-screen and actual size.

The Kiwix Android app inverts pages in night mode, which would show images as
negatives. The viewer detects that reader (an Android WebView reporting a dark
colour scheme) and inverts the image back. In every other reader the page is
unchanged, and the **Invert image** button works everywhere. A raw link to the
bare image file is still inverted by the app, because there is no page to
correct it in.

Which images are linked:

- an image with no link around it is wrapped in `<a class="zimrose-viewer">`;
- an image inside a link to its wiki file page (`File:` or `Image:`,
  `--file-link`) has that link pointed at the viewer;
- an image inside any other link keeps that link;
- images inside an element with a `--skip-class` class, images shown
  narrower than `--min-display-width` pixels (icons), and images whose
  original is narrower than `--min-width` are left alone.

Which images: in an mwoffliner ZIM, those under `_assets_/`. In a zimit
capture, images on every captured host, in either warc2zim layout, and
none of the ZIM's own files (paths starting with `_`, such as
`_zim_static/`). `--prefix` narrows this and can be repeated; a zimit value
such as `--prefix -/static.example.net/` works with or without `=`.
`--exclude` leaves out paths matching a regular expression. Originals that
`hydrate images --mode full` added are found by file name in both cases,
including names inside MediaWiki thumbnail and Fandom image URLs.

Pages are the HTML entries whose path matches `--pages` (default: not
starting with `_`). Running the command on its own output refreshes the
viewer pages from the current template and links nothing twice, so it is
also how to bring old viewer pages up to date.

## graft widgets

```sh
zimrose graft widgets BASE.zim OUT.zim [--all-pages] [--force]
```

For ZIMs that carry no MediaWiki JavaScript: zimit captures, local copies
and hand-built ZIMs. Adds one small script at `_res_/offline-widgets.js`
(`--asset-path`) and links it, deferred, from every article page whose HTML
has a widget for it to drive:

- **collapsibles**: `.mw-collapsible` tables and blocks get MediaWiki's
  show/hide toggle (with `data-expandtext` and `data-collapsetext`) and
  start in the live site's state, collapsed when the markup says
  `mw-collapsed`;
- **infobox media tabs**: PortableInfobox `.pi-media-collection` tabs switch;
- **sortable tables**: `table.sortable` headers sort the rows, numerically
  when every cell is a number, honouring `data-sort-value` and `unsortable`,
  with MediaWiki's `headerSort`, `headerSortUp` and `headerSortDown`
  classes. Tables with row or column spans in the body are left unsorted.

It needs no network and no library, and a reader that runs no script still
shows everything expanded. `<html class="client-nojs">` becomes `client-js`
when the script runs, as on the live site.

mwoffliner ZIMs ship MediaWiki's own modules and do not need this. The
command refuses a ZIM that carries them (an entry whose path names
`makeCollapsible` or `tablesorter`) unless `--force` is given, and the script
leaves alone anything MediaWiki's code has already set up.

`--all-pages` tags every page matched by `--pages`, widget or not. Running
the command again refreshes the script and tags no page twice.

## graft tooltips

```sh
zimrose graft tooltips BASE.zim --scan
zimrose graft tooltips BASE.zim OUT.zim [--css theme.css] [--all-pages]
```

The Kiwix desktop reader shows the tooltip cursor over an element with a
`title` attribute but never shows the tooltip. This graft adds a script and
a style sheet (`_res_/title-tooltip.js` and `.css`) that show the title in a
tooltip of their own, and links them from each article page that has such
an element. Links, images and iframes keep their native title.

`--scan` counts the elements that would get a tooltip and writes nothing:
run it first, because a ZIM without titled elements does not need the graft.
`--css` replaces the style sheet with your own, to match a wiki's look; it
styles `#title-tooltip` and `#title-tooltip.on`. Running the command again
refreshes both files (so it is also how to change the theme) and tags no
page twice.

## graft footer

```sh
zimrose graft footer BASE.zim OUT.zim (--licence NAME [--licence-url URL] | --unknown-licence) \
  [--wiki-name NAME] [--live-url TEMPLATE] [--scheme https|http] [--wording article|page] \
  [--pages REGEX [--non-front]] [--all-hosts] [--exclude REGEX ...] [--into SELECTOR] \
  [--refresh]
```

Adds mwoffliner's per-article footer to a ZIM mwoffliner did not write:

> This article is issued from [Wiki name](https://live/page). The text is
> licensed by [licence](https://licence/url). Additional terms may apply for
> the media files.

The link goes to the article's own page on the live wiki. In a zimit ZIM that
is the captured URL itself (the entry path without the `-/` replay marker,
after `https://`). For other ZIMs give `--live-url`, a template with
`{path}` (the entry path) or `{title}` (the title, spaces as underscores,
percent-encoded the way MediaWiki does it), or a plain prefix:
`--live-url https://wiki.example.org/wiki/`.

The licence is required, since the footer must state what the live wiki
declares and nothing else: take it from the wiki's copyright page or the
API's `rightsinfo`. For a wiki that declares none, `--unknown-licence`
writes mwoffliner's "an unknown license". The link text is the ZIM's Title
metadata unless `--wiki-name` says otherwise.

`--wording article` (the default) is mwoffliner 1.x's sentence above;
`--wording page` is mwoffliner 2.x's ("This page is issued from ... The text
is available under ... unless otherwise noted.").

Articles are the front articles that are HTML. In a zimit capture only
those on the main page's host count: the title index also lists documents a
page framed or embedded from other hosts (html-box iframes, sign-in relays,
video players), and those get no footer (`--all-hosts` takes them too; the
run says how many it left alone). `--pages` narrows the front articles to
the paths a regular expression matches, in place of the host test, and
`--non-front` lets it also match HTML entries outside the title index.
`--exclude` drops paths from any of these. The footer goes
before `</body>`, or at the end of the first element `--into` matches
(`--into "#mw-content-text"` is where mwoffliner puts it). It is styled
inline like mwoffliner's, so no file is added. A page that already has a
footer is counted and left alone; `--refresh` replaces it.

The helpers are importable for other passes: `zimrose.footer.footer_html`,
`find_footer`, `footer_link`, `set_footer_link` and `replace_footer`.


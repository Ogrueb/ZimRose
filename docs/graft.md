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

# Changelog

## 0.3.0

First public release.

- **hydrate:** `images` (larger originals of thumbnailed images, in place
  or behind the viewer), `warc-images` (images recovered from WARC files).
- **graft:** `viewer` (full-size image viewer page), `widgets` (offline
  collapsibles, infobox tabs, sortable tables), `tooltips` (script tooltips
  in place of native hover titles).
- **prune:** `png` (lossless oxipng recompression), `entries` (drop by path,
  pattern or host), `warc` (drop WARC records), `rules` (bundled zimit block
  rules).
- **brace:** `metadata` (values and illustration), `main-page` (moves a
  zimit main page off a query-string path).
- **inspect:** `changes`, `links`, `leaks`, `info`, `find`, `gifs`, `render`
  (headless Chromium with the network cut off).
- **proxy:** `serve` and `certs`, a caching, retrying proxy for long
  mwoffliner captures. A full mwoffliner run through it is not yet tested.
- Docker images `ghcr.io/ogrueb/zimrose` and the `-render` variant with
  Chromium.
- Supports warc2zim 2.4's `-/` replay-marker layout as well as the earlier
  one.
- Works around a python-libzim 4.1 hang when writing illustrations.

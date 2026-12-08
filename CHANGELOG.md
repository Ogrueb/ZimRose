# Changelog

## 0.4.0

### New

- **hydrate:** `warc` recovers files of any type from WARCs (images, audio,
  video, PDF and fonts by default; `--mime` to choose). It also keeps 206
  answers that hold the whole file. `warc-images` stays, as `warc` limited
  to images.
- **hydrate:** `media` puts audio and video players back into a ZIM built
  without them (mwoffliner's `novid` formats): empty `mediaContainer`
  wrappers and pop-up video players become native `<audio>`/`<video>`
  players with the original and an MP3 transcode, and links to media and PDF
  files on the wiki's file host point to local copies. Pages are parsed at
  the revision nearest the ZIM's date; a live player with no slot goes in a
  "Media" section, so nothing is dropped silently.
- **facsimile pass** for builds that do not come from mwoffliner (zimit,
  local copies, custom builders), so they read like an mwoffliner capture:
  `prune chrome` strips the site's navigation, logo header and host footer
  links by a per-wiki rules file of CSS selectors, and closes the gap they
  leave; `graft footer` adds mwoffliner's "This article is issued from"
  line, linking the live page, with the licence the wiki declares;
  `inspect facsimile` checks every article has it and no chrome is left.
  Neither adds a file. The footer helpers (`zimrose.footer`) and the
  selector engine (`zimrose.htmlcut`) are importable.
- **brace:** `local-names` replaces a local wiki copy's host, site name and
  database name with the live wiki's in a ZIM mwoffliner built from that
  copy: canonical links, the footer's source link (by title, no `oldid`),
  other links to the local host, `wgServerName`, `wgDBname`/`wgWikiID`, the
  cookie prefix and module-store key, Project-namespace entries and the links
  and redirects to them, and metadata. It then scans the output as
  `inspect leaks` does.
- **inspect:** `metadata` checks metadata against rules in a YAML file:
  required keys, patterns, length limits, forbidden words (in one key or
  every key), exact or allowed values, keys that must stay empty, `Tags`
  that agree with the image and video entries, an illustration that is not
  a placeholder (blank, one colour or MediaWiki's default logo), and a
  file-name template. The openZIM conventions are bundled and run when no
  rules are given. Adds PyYAML as a dependency.

### Changed

- **graft:** `viewer` works on zimit captures with no options: it finds
  images on every captured host (either warc2zim layout) and leaves the
  ZIM's own `_zim_static/` files alone. `--prefix` is repeatable, and a
  value such as `-/host/` no longer needs `=`.
- **hydrate:** `images` finds the images of a zimit capture and reads the
  wiki file name from MediaWiki thumbnail URLs
  (`images/thumb/a/ab/Rose.jpg/220px-Rose.jpg`) and Fandom-style
  `.../Rose.jpg/revision/latest/...` URLs, ignoring cache-busting queries.
  Originals already under `--full-prefix` are not scanned again.
- **hydrate:** every hydrate command that adds content appends ZimRose to
  the `Scraper` metadata (`mwoffliner 2.1.1 + zimrose 0.4.0`) and turns
  `_pictures:no` or `_videos:no` in `Tags` to yes when it added pictures or
  videos. Both show up as declared metadata edits in the manifest.

### Fixes and speed-ups from real-world testing

Found by running 0.4 on full-size
captures (a 7.3 GB mwoffliner ZIM, a 3,500-player media run, a full
mwoffliner run through the proxy, a local wiki copy and a zimit capture).

- **hydrate:** `images --plan` and `--max-mb` count the cache: the plan
  reports cached and new downloads separately, and `--max-mb` caps only the
  new downloads of a run, leaving the rest for a later run instead of
  refusing. New `--cache-only` builds from the cache without any request.
- **hydrate:** `images` looks up other spellings of a file name only for
  images whose first name did not match, logs progress during the lookups,
  and appends API answers to `imageinfo.jsonl` instead of rewriting a growing
  `imageinfo.json` after every chunk. The scan reads only each image's
  header, and Pillow's decompression-bomb warning (and error, over
  178 Mpx) no longer fires for large originals, which are only measured.
- **hydrate:** downloads cut off mid-file resume with an HTTP `Range`
  request from what already arrived, instead of fetching the whole file
  again, and the back-off starts afresh for each file. A file host that
  often cuts transfers short no longer stretches a one-hour media run into
  a day.
- **hydrate:** `media --max-mb` counts only files not yet in the cache, and
  `--plan` reports `cached_files` and `estimated_new_mb`. Link counts agree
  between the log, the plan and the manifest notes (`links_without_files`
  added); a pop-up player's "Play media" link is no longer counted as a link.
- **zimio:** content given as a file is streamed to libzim from disk instead
  of being loaded into memory, so writing large originals no longer holds
  them all in RAM (a test adding 1.8 GB of originals went from 1.9 GB to
  0.47 GB peak).
- **graft / inspect:** `graft footer` and `inspect facsimile` take, in a
  zimit capture, only the front articles on the main page's host by
  default, so framed or embedded documents from other hosts (iframes,
  sign-in relays, video players) get no footer and are not checked
  (`--all-hosts` takes them too). `--pages` now narrows the front articles
  instead of matching every HTML entry; `--non-front` restores matching
  entries outside the title index.
- **prune:** `chrome` no longer reports a selector as matching nothing when
  its elements all sat inside chrome another selector cut; it lists those
  apart as `only_inside_removed`.
- **brace:** `local-names --site-name` also rewrites `wgSiteName` in
  MediaWiki's configuration scripts. Without `--db-name`, `inspect leaks`
  and `local-names` report MediaWiki's installer default `my_wiki`
  (`wgDBname`, `wgWikiID`, cookie prefix, module-store key) as a leak. The
  `--ignore` file is read strictly: a missing file, a line without a TAB or
  an unknown rule name stops with a message naming the line, before
  anything is written.
- **inspect:** `links` is faster on large ZIMs: it looks references up in a
  list of every entry path made in its first pass instead of asking the ZIM
  for each one, caches resolved references, and reads the pages in worker
  processes (`--jobs`, default the CPU count, at most 8). It prints progress
  lines with the time left to stderr (`--progress SECONDS`, `--quiet`).
  `--skip-viewer` leaves out the viewer pages `graft viewer` added and
  `--exclude` any other pages; links to them are still checked.
- **inspect:** `info` and `metadata` (`match_content`) read the entries in
  directory order, which avoids libzim's second, out-of-order read of every
  directory entry, and print progress lines on large ZIMs (`--quiet`).
- **Windows:** a write no longer leaves libzim's work folders
  (`OUT.zim.part_fulltext.idx.tmp`, `OUT.zim.part_title.idx.tmp`) beside
  the output. libzim removes them itself on Linux but can fail on Windows
  while Xapian still holds them open; every pass now frees the writer and
  removes them, retrying a locked folder, and removes any an earlier cut-off
  run left. What still cannot be removed is named on stderr.
- **docs:** `inspect render` on native Windows: Playwright's headless shell
  works with `--chromium` when a full `chrome.exe` will not start.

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

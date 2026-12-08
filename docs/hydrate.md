# hydrate

Adds content the source has but the scraper left out.

## hydrate images

```sh
zimrose hydrate images BASE.zim OUT.zim \
  --api https://wiki.example.org/w/api.php \
  --user-agent "MyArchive/1.0 (you@example.org)" \
  --cache ./originals-cache [--mode replace|full] [--plan]
```

Scrapers keep a thumbnail of most images. This command looks up each image
of the ZIM on the wiki (`action=query&prop=imageinfo`), downloads the
originals that are larger than the ZIM's copy, and writes a new ZIM.

| Mode | What it writes |
|---|---|
| `replace` (default) | The original replaces the thumbnail at the same path. Pages keep their layout because the `<img>` width and height attributes stay. Only raster originals whose dimensions match the wiki's are used; SVG originals are skipped. |
| `full` | The thumbnail stays; the original is added at `_assets_/full/<File_name>`. Run `zimrose graft viewer` next, and the viewer pages show the original. SVG originals are kept. |

Which images it reads: those under `_assets_/` in an mwoffliner ZIM; in a
zimit capture, every image on every captured host (paths after the `-/`
replay marker, or starting with the host in warc2zim before 2.4), leaving
out the ZIM's own files whose path starts with `_`. `--prefix` overrides
this.

How it finds the wiki's file name: mwoffliner stores images as
`_assets_/<hash>/<File_name>`. The name is percent-decoded; a thumbnail
prefix such as `220px-` and the raster extension of a rendered SVG or PDF
(`Map.svg.png`) are tried off as alternatives. In a zimit capture the query
is ignored and the name is read from MediaWiki's hashed folders where the
URL has them, so `images/thumb/a/ab/Rose.jpg/220px-Rose.jpg?5f3e` and
`images/a/ab/Rose.jpg/revision/latest/scale-to-width-down/220` both give
`Rose.jpg`.

Politeness, which cannot be switched off:

- `--user-agent` is required and must include an e-mail address or URL;
- one request at a time, `--delay` seconds apart (default 1.0);
- 429 and 5xx answers and timeouts back off (honouring `Retry-After`) and
  are retried; other errors are not;
- a download cut off mid-file keeps what arrived (`<file>.part`) and asks
  for the rest with an HTTP `Range` request (or fetches it whole again when
  the server ignores ranges); a cut-off that brought bytes does not raise
  the delay, and each file starts from `--delay` again rather than from the
  back-off a previous file left;
- API answers are appended to `CACHE/imageinfo.jsonl` (an
  `imageinfo.json` from an earlier version is still read) and originals are
  kept in `CACHE/originals/<sha1>`, so an interrupted run resumes without
  repeating requests.

Each image's most likely file name is looked up first; other spellings (the
name without a `220px-` prefix, and so on) are asked for only for images
still without a match. A progress line appears every 30 seconds while names
are looked up.

The cache counts as already downloaded:

- `--plan` reports `cached_files` and `cached_mb` beside `to_download_files`
  and `to_download_mb`, the new downloads a run would make
  (`download_mb` stays the size of every larger original);
- `--max-mb N` caps the new downloads of one run at N MB. Cached originals
  cost nothing. Originals that do not fit are left for a later run and keep
  the ZIM's copy (`over_cap_files` in the plan,
  `not_downloaded_over_cap` in the manifest notes); a later, smaller file
  can still fit after a large one is left out. Rerunning with the same cap
  fetches the next batch;
- `--cache-only` makes no requests at all: it uses the cached API answers
  and originals and builds from them. Images whose answer or original is not
  cached keep the ZIM's copy.

Memory: originals are handed to libzim as files, which it reads in pieces
as it writes, so the build no longer holds large originals in memory. The
writer still needs a few hundred MB, and a ZIM with a full-text index needs
more while the index is built (about 0.8 GB for 40,000 pages in a test).

A downloaded original is used only if it opens as an image with the
dimensions the wiki reports. When the served bytes differ from the wiki's
SHA-1 (some CDNs re-encode), the image is still used and listed under
`served_differs` in the manifest notes.

Other options: `--plan` (look up and report only), `--max-mb` and
`--cache-only` (above), `--prefix` and `--exclude` (which images), `--full-prefix`,
`--report FILE` (per-image table as JSON).

Only images already in the ZIM are upgraded; nothing new is fetched for
pages the scraper did not capture.

## hydrate warc

```sh
zimrose hydrate warc BASE.zim OUT.zim WARC_OR_FOLDER... [--mime TYPE]... [--match REGEX] [--referenced-only]
```

Adds files of any type that a crawl fetched but its ZIM lacks. It reads the
WARCs exactly as `warc-images` below does, and adds each file at the path
warc2zim gives its URL.

`--mime` chooses the types: a prefix ending in `/` (`audio/`) or a whole type
(`application/pdf`), repeated or comma-separated. The default is images,
audio, video, Ogg, PDF and fonts, the files warc2zim stores as they are.
`--mime all` takes every type, but pages, style sheets and scripts copied raw
from a WARC miss warc2zim's replay rewriting and will not work in the ZIM.

Besides HTTP 200, a 206 answer that holds the whole file
(`Content-Range: bytes 0-N/N+1`) is kept, since crawlers often record media
that way. Partial 206 answers are skipped and counted. The manifest notes
count the files added by type.

## hydrate warc-images

`hydrate warc --mime image/`, kept under its 0.2 name.


```sh
zimrose hydrate warc-images BASE.zim OUT.zim WARC_OR_FOLDER... [--match REGEX] [--referenced-only]
```

Adds images a crawl fetched but its ZIM lacks: when the conversion ran on
part of the WARCs, or a WARC was damaged when the crawler stopped. The WARCs
(`.warc.gz` or `.warc`, or folders of them) and the base are only read.

Each `.warc.gz` is read one gzip member at a time; a damaged member is
skipped and reading resumes at the next member, so one bad write does not
lose the rest of the file. The manifest notes count the damaged members.

Kept are HTTP 200 responses with an `image/` content type and a complete
payload: the length must match, chunked transfer encoding and gzip content
encoding are decoded, and anything else is skipped and counted. A revisit
record reuses the payload of the response it names. Each image goes to the
path warc2zim gives its URL: the URL without scheme and port, query kept
(`https://www.example.org:8080/a.png?v=2` becomes
`www.example.org/a.png?v=2`). An entry that already exists is left alone.

`--match` keeps only URLs the regular expression finds. `--referenced-only`
adds an image only when a page or style sheet in the ZIM refers to its path
(in `src`, `href`, `srcset`, `poster`, `data-src` or a CSS `url()`), so no
file goes in that nothing uses.

## hydrate media

```sh
zimrose hydrate media BASE.zim OUT.zim \
  --api https://wiki.example.org/w/api.php \
  --user-agent "MyArchive/1.0 (you@example.org)" \
  --cache ./media-cache [--transcodes mp3] [--at zim-date|latest|TIME] \
  [--file-host files.example.org] [--no-links] [--page TITLE]... [--plan] [--report FILE]
```

Puts audio and video back into a ZIM built without them, such as
mwoffliner's `novid` formats. What it looks for in the ZIM:

| In the ZIM | What it becomes |
|---|---|
| An empty player wrapper, `<div class="mediaContainer" style="width:200px"></div>`, left where mwoffliner deleted an `<audio>` or `<video>` | The same wrapper with a native player inside |
| A pop-up video player (`PopUpMediaTransform`): a poster image and a "Play media" link to the live file | An inline `<video>` at the pop-up's width, keeping the ZIM's poster image |
| A link to a media or PDF file on the wiki's file host | The same link, pointing to a local copy |

How players are put back:

1. Each page with a slot is parsed on the wiki (`action=parse`), by default
   at the last revision on or before the ZIM's `Date` (`--at latest` for the
   current one, or an ISO time). The page's players are listed in order.
2. Slots and live players are paired by width and the text between the
   previous player and this one; runs left between pairs are paired in order
   when their lengths and widths agree. Pop-ups are paired by file name. A
   live player with no slot goes in a **Media** section at the end of the
   page content, so nothing is dropped silently. A slot with no live player
   stays as it was.
3. An audio player carries the original file, when browsers can play it,
   plus the transcodes `--transcodes` names (default `mp3`, so readers
   without Ogg support can still play). When browsers can't play the
   original (MIDI, for example) the Ogg transcode takes its place. A video
   player carries the largest WebM transcode first and the original after
   it. MP4 markup doesn't say what the file holds (in the UESP pilot, 8
   videos marked H.264 were HEVC), and Chromium without proprietary codecs,
   which includes Kiwix desktop's Qt WebEngine, plays neither. Files are stored unmodified under `--prefix` (default
   `_assets_/media/`) with their own names.

Each original is checked against the wiki's size and SHA-1; a SHA-1
mismatch with the right size is used and listed under `sha1_differs`. A
download that fails, or that returns a web page, is left out and listed;
the player then has the files that did arrive, or the slot stays empty.

Links are rewritten only for hosts the players' files come from, plus each
`--file-host`; `--no-links` leaves links alone. Only files a changed page
refers to are added.

The manifest notes give, per page, the slots, the live players, those put
back, those in the Media section and the slots left empty, with the
revision parsed. Inserted plus fallback equals the live count on every page.
Links are counted once per linked file and page in the log, the plan
(`media_links`) and the notes, where `media_links` equals `links_rewritten`
plus `links_without_files`. A pop-up player's own "Play media" link belongs
to the player and is not counted as a link.

Politeness is as for `hydrate images`: a User-Agent with contact details,
one request at a time `--delay` apart, back-off on 429 and 5xx, and a cache
(`parse/`, `files/`, `imageinfo.json`) so a rerun resumes. `--plan` parses the
pages and estimates the download without fetching files: `estimated_mb` for
every file, `estimated_new_mb` and `cached_files` for what the cache already
holds. `--page` limits the run to named pages, for a pilot. `--max-mb`
refuses to start when the files not yet in the cache add up to more, so a
rerun over a full cache is never refused.

Not covered yet: wikis whose players are not TimedMediaHandler markup
(UESP's and Wikipedia's are), and audio reduced to a plain file name in
page text.

## Metadata

Every hydrate command that adds or changes content records it in the ZIM's
metadata, and the manifest lists both keys under `metadata_edited`:

- `Scraper` gets ZimRose appended, the way zimit appends itself to warc2zim:
  `mwoffliner 2.1.1` becomes `mwoffliner 2.1.1 + zimrose 0.4.0`. A ZimRose
  version already there is replaced, not repeated.
- `Tags`: `_pictures:no` becomes `_pictures:yes` when the command added
  images, and `_videos:no` becomes `_videos:yes` when it added videos (so
  `hydrate media` on a `novid` ZIM with videos flips it; audio alone does
  not). A tag that is absent already means yes, so none is added.

A run that adds nothing leaves the metadata as it was.


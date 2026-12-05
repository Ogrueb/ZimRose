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

How it finds the wiki's file name: mwoffliner stores images as
`_assets_/<hash>/<File_name>`. The name is percent-decoded; a thumbnail
prefix such as `220px-` and the raster extension of a rendered SVG or PDF
(`Map.svg.png`) are tried off as alternatives.

Politeness, which cannot be switched off:

- `--user-agent` is required and must include an e-mail address or URL;
- one request at a time, `--delay` seconds apart (default 1.0);
- 429 and 5xx answers and timeouts back off (honouring `Retry-After`) and
  are retried; other errors are not;
- API answers are kept in `CACHE/imageinfo.json` and originals in
  `CACHE/originals/<sha1>`, so an interrupted run resumes without repeating
  requests.

A downloaded original is used only if it opens as an image with the
dimensions the wiki reports. When the served bytes differ from the wiki's
SHA-1 (some CDNs re-encode), the image is still used and listed under
`served_differs` in the manifest notes.

Other options: `--plan` (look up and report only), `--max-mb` (stop before
downloading more), `--prefix` and `--exclude` (which images), `--full-prefix`,
`--report FILE` (per-image table as JSON).

Only images already in the ZIM are upgraded; nothing new is fetched for
pages the scraper did not capture.

## hydrate warc-images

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

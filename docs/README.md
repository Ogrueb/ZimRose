# Documentation

One page per verb, plus the library API. The guide arrives later.

- [hydrate](hydrate.md): `hydrate images`, `warc`, `warc-images`, `media`
- [graft](graft.md): `graft viewer`, `widgets`, `tooltips`, `footer`
- [prune](prune.md): `prune png`, `entries`, `warc`, `rules`, `chrome`
- [brace](brace.md): `brace metadata`, `main-page`, `local-names`
- [inspect](inspect.md): `inspect changes`, `links`, `leaks`, `info`, `metadata`, `find`, `gifs`, `facsimile`, `render`
- [Facsimile of an mwoffliner capture](facsimile.md): the recipe for zimit, local-copy and custom builds
- [proxy](proxy.md): `proxy serve`, `certs`, the capture helper
- [Using ZimRose from Python](library.md): `zimrose.zimio`, `zimrose.wiki`, the viewer template

Every writing command takes a base ZIM and a new output path, writes the
output and a manifest beside it (`OUT.zim.manifest.json`, or `--manifest`),
and never touches the base. Check any pass with
`zimrose inspect changes BASE.zim OUT.zim`.

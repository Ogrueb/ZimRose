# Documentation

One page per verb, plus the library API. The guide arrives later.

- [hydrate](hydrate.md): `hydrate images`, `warc-images`
- [graft](graft.md): `graft viewer`, `widgets`, `tooltips`
- [prune](prune.md): `prune png`, `entries`, `warc`, `rules`
- [brace](brace.md): `brace metadata`, `main-page`
- [inspect](inspect.md): `inspect changes`, `links`, `leaks`, `info`, `find`, `gifs`, `render`
- [proxy](proxy.md): `proxy serve`, `certs`, the capture helper
- [Using ZimRose from Python](library.md): `zimrose.zimio`, `zimrose.wiki`, the viewer template

Every writing command takes a base ZIM and a new output path, writes the
output and a manifest beside it (`OUT.zim.manifest.json`, or `--manifest`),
and never touches the base. Check any pass with
`zimrose inspect changes BASE.zim OUT.zim`.

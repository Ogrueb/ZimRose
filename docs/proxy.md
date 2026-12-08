# proxy

`zimrose proxy` is a capture helper outside the five verbs: a caching,
retrying proxy that sits between a scraper and the wiki, so a long mwoffliner
run survives the wiki's outages and a rerun after a crash replays from disk.

## proxy serve

```sh
zimrose proxy serve --origin https://wiki.example.org [--origin https://images.example.org] \
  --cache ./capture-cache --listen-https 443 --cert certs/leaf.pem --key certs/leaf.key \
  [--bind 0.0.0.0] [--max-upstream 4] [--delay 0] [--max-hold 21600] [--deny deny.txt]
```

- A 429, a 5xx (Cloudflare's 52x included), a connection error or a known
  block page never reaches the scraper. The request is held and retried with
  backoff (5 s growing to 2 min, or the `Retry-After` the wiki asks for)
  until the wiki answers, or `--max-hold` seconds pass and the proxy answers
  504.
- While a host is down, one probe (the request that failed, or
  `--probe-path`) checks for its return and the other requests wait.
- `GET` answers 200, 301, 302, 304, 404 and 410 are stored under `--cache`.
  POST, range requests and anything else pass through uncached. A rerun
  with the same command is served from the cache for everything already
  fetched.
- One upstream fetch per URL at a time and at most `--max-upstream` at once,
  each slot waiting `--delay` seconds after its fetch.
- `--deny FILE` takes regular expressions, one per line, matched against the
  host and decoded path. A match gets a local 404 and is never fetched,
  which keeps pages out of the capture in the first place.
- `GET /__proxy_stats` returns the counters (hits, misses, retries, stored,
  denied, gave up) as JSON; they are also logged every `--stats-every`
  seconds.

It is not a way around a site's defences: it forwards the scraper's own
request headers, User-Agent included, solves no challenges and never caches a
block page.

The `Host` header picks the origin, so one proxy can front a wiki and its
image host. A host that is not an `--origin` gets 421; the log names it, so
add it and restart. `--upstream-ip HOST=IP` reaches a host at a fixed address
when the machine's hosts file points that host at the proxy itself.
`--upstream-proxy HOST:PORT` sends upstream requests through an HTTP proxy.

## proxy certs

```sh
zimrose proxy certs ./certs wiki.example.org images.example.org [--days 30]
```

Makes a local CA (`ca.pem`, `ca.key`) and a certificate for the named hosts
(`leaf.pem`, `leaf.key`) with `openssl`, which the image includes. Serve with
the leaf and make the scraper trust the CA.

## With mwoffliner in Docker

```sh
docker network create capnet
zimrose proxy certs ./certs wiki.example.org
docker run -d --name capcache --network capnet -v capcache:/cache -v "$PWD/certs":/certs:ro \
  ghcr.io/ogrueb/zimrose zimrose proxy serve --origin https://wiki.example.org \
  --cache /cache --bind 0.0.0.0 --listen-https 443 --cert /certs/leaf.pem --key /certs/leaf.key
IP=$(docker inspect -f '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}' capcache)
docker run --network capnet --add-host wiki.example.org:$IP -v "$PWD/certs":/certs:ro \
  -e NODE_EXTRA_CA_CERTS=/certs/ca.pem ghcr.io/openzim/mwoffliner mwoffliner \
  --mwUrl https://wiki.example.org/ --adminEmail you@example.org ...
```

The proxy resolves the wiki normally and reaches the real site; only the
mwoffliner container is pointed at the proxy.

As of 0.4 a full mwoffliner 2.1.1 run (about 500 pages and 2,600 files)
has gone through the proxy. Stopped at 79% and with the proxy restarted, the
rerun reused every cached answer and finished; a third run came wholly from
the cache in under 4 minutes instead of 56, with identical content. If
mwoffliner stops, check `docker logs capcache` for an outage and run the same
mwoffliner command again.

Keep the cache on a Docker volume or a Linux file system rather than a
Windows bind mount; it holds the wiki's raw answers, images included, so
budget about the size of the media. Delete it and the certificates once the
ZIM is final.

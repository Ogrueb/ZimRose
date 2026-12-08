Static files that ship inside the package.

- `viewer.html`: the full-size image viewer page used by `zimrose graft viewer`
  (a `str.format` template with `name` and `img`).
- `widgets.js`: the offline collapsibles, infobox tabs and sortable tables
  added by `zimrose graft widgets`.
- `tooltip.js`, `tooltip.css`: the script tooltips added by
  `zimrose graft tooltips`.
- `thirdparty-block.yaml`: Browsertrix Crawler block rules for zimit;
  `zimrose prune rules` prints its path.
- `metadata-openzim.yaml`: the openZIM metadata conventions, the default
  rules of `zimrose inspect metadata` (`--rules openzim`).

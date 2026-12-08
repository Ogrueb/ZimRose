# Facsimile of an mwoffliner capture

A ZIM built some other way (a zimit crawl, a local copy of a wiki, a custom
builder) should read like one mwoffliner captured from the live wiki: no
site chrome, mwoffliner's footer on every article, and no file that no
article uses. Three commands do it, in this order:

```sh
# 1. see what the rules match, then strip the chrome
zimrose prune chrome crawl.zim --rules wikigg-chrome.txt --dry-run
zimrose prune chrome crawl.zim stripped.zim --rules wikigg-chrome.txt

# 2. add the footer, with the licence the live wiki declares
zimrose graft footer stripped.zim footed.zim \
  --licence "CC BY-SA 4.0" --licence-url https://creativecommons.org/licenses/by-sa/4.0/

# 3. check
zimrose inspect facsimile footed.zim --rules wikigg-chrome.txt --live-host wiki.example.gg
zimrose inspect changes stripped.zim footed.zim
```

Neither writing command adds a file: the chrome style and the footer style
are inline. Neither drops one either: archives mirror the source, and a file
the chrome used is dropped only by an explicit `prune entries` after
`inspect find` shows no page uses it.

After the build, look at a few pages in a reader for empty gaps where the
chrome was, and add a `style` rule to the rules file for any you find.

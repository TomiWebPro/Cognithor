# Queue: net (network & web)
Owned app_ids: fetch_url, web_search, html_to_text, source_notebook, feed_reader, http_api.
- [x] fetch_url
- [x] web_search
- [x] html_to_text — strip fetched HTML → clean text + deduped absolute outbound links (proposal: proposals/html_to_text/SPEC.md); rank first — unblocks the core research loop / cleans feed_reader+http_api payloads
- [ ] source_notebook — per-agent research evidence ledger in tab state: add/dedupe/visit sources with claims+quotes, build a citation-ready draft (proposal: proposals/source_notebook/SPEC.md); rank next — consumes html_to_text's clean text + link set, completes research loop (remember + synthesize)
- [x] feed_reader — RSS/Atom poll → tab; reuse fetch_url parsing + destination policy
- [x] http_api — templated REST call with config_schema base_url/headers; generic third-party API caller

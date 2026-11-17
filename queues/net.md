# Queue: net (network & web)
Owned app_ids: fetch_url, web_search, html_to_text, feed_reader, http_api.
- [x] fetch_url
- [x] web_search
- [ ] html_to_text — strip fetched HTML → clean text + deduped absolute outbound links (proposal: proposals/html_to_text/SPEC.md); rank first — unblocks the core research loop / cleans feed_reader+http_api payloads
- [x] feed_reader — RSS/Atom poll → tab; reuse fetch_url parsing + destination policy
- [x] http_api — templated REST call with config_schema base_url/headers; generic third-party API caller

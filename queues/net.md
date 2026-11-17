# Queue: net (network & web)
Owned app_ids: fetch_url, web_search, html_to_text, source_notebook, feed_reader, http_api.
- [x] fetch_url
- [x] web_search
- [x] html_to_text — strip fetched HTML → clean text + deduped absolute outbound links (proposal: proposals/html_to_text/SPEC.md); rank first — unblocks the core research loop / cleans feed_reader+http_api payloads
- [ ] source_notebook — per-agent research evidence ledger in tab state: add/dedupe/visit sources with claims+quotes, build a citation-ready draft (proposal: proposals/source_notebook/SPEC.md); rank next — consumes html_to_text's clean text + link set, completes research loop (remember + synthesize)
- [x] feed_reader — RSS/Atom poll → tab; reuse fetch_url parsing + destination policy
- [x] http_api — templated REST call with config_schema base_url/headers; generic third-party API caller
- [x] Sync 2026-11-17: `git merge main` clean fast-forward (c84699d..efb0f1d). Brought in gate-merged fix/dev/fs/etc. commits (`core/app/app_manager.py`, README/BATCH-QUEUE, issues and proposal updates); net app dirs (fetch_url/web_search/html_to_text/feed_reader/http_api) untouched, no conflicts. No app builds this run (skip done): all 5 owned app_ids already present with manifest.py+handler.py and fully spec-compliant. `feed_reader` + `http_api` re-verified via simulator open→execute→READ context observation (manifests OK; feed_reader fetched a local RSS feed -> 2 items + title rendered in tab; http_api GET -> HTTP 200 JSON body rendered in tab; destination-policy network guard, timeouts/size caps, ~50-line interface truncation via apps/_lib/interface.py, get_action_summary and _app_config honored). Builder idle until ideate ranks a new app into `queues/net.md`.

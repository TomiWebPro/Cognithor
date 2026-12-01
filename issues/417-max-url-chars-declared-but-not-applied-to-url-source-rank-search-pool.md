# [P2] `max_url_chars` is advertised as a URL cap but never applied to the URL in source_rank / search_pool

- Status: done
- Area: waste
- Found: 2026-11-27 by cognithor-audit (run #issue-finder-2026-11-27)
- App/core paths:
  - `apps/source_rank/manifest.py:33` — config_schema: `"Per URL/title/snippet char cap (max 1000)"`, default 300.
  - `apps/source_rank/handler.py:166,181,185-186` — `max_url_chars` is threaded in, but only `title` and `snippet` are `_cap`'d; `norm` (the URL) is stored uncapped as `"url": norm`.
  - `apps/source_rank/handler.py:223,227,281,294,319,371` — the uncapped URL flows into `ranked[*].url`, `best`, `fetch_params`, the `…{row['url']}` and `Fetch: {best['url']}` render lines, and `_update_tabs` params.
  - `apps/search_pool/manifest.py:55-56` — same `"Per URL/title/snippet char cap (max 1000)"` declaration, default 300.
  - `apps/search_pool/handler.py:130-136` — `_normalize_row` caps `title`/`snippet`/`date`/`query` with `max_url_chars` / `max_chars`, but `row = {"url": canonical, …}` is uncapped.
  - `apps/search_pool/handler.py:316-317,362,528` — config value read; uncapped `canonical` persisted via `_update_tabs`.
  - Contrast: `issues/090` (done) adds parse-time URL/title/snippet caps in `web_search`; `issues/235` (done) covers feed *item* fields; `issues/405` is the `Rank:` sketch in `search_pool`. None names this partially-honored cap or these two apps' URL field.

## Problem

Both manifests promise a per-URL character cap, but the cap is only applied to
the `title` and `snippet` fields — never to the URL it names:

```python
# apps/source_rank/handler.py:180-187
normalized.append({
    "url": norm,                                   # no cap
    "title": _cap(item.get("title"), max_url_chars),
    "snippet": _cap(item.get("snippet"), max_url_chars),
    ...
})
# apps/search_pool/handler.py:132-136
title, t_cap = _cap_ex(item.get("title"), max_url_chars)
snippet, s_cap = _cap_ex(item.get("snippet"), max_url_chars)
row = {"url": canonical, "query": label or "(no query)"}   # no cap
```

With `config={"max_url_chars": 300}` and a source whose URL is 50,000 chars,
`ranked[0]["url"]` / the pooled `row["url"]` is still 50,000 chars. That value
is rendered verbatim in the tab (`source_rank/handler.py:294,319`),
persisted into tab params via `_update_tabs` (`:371`, `search_pool:528`), and
re-rendered on every context rebuild. A single oversized source URL therefore
consumes the app's whole interface budget and crowds out every other state
field, while the operator-facing knob that is supposed to bound it does
nothing to the field it names.

This is distinct from the request-echo finding (`issues/416`): here the URL is
a *result/state* field flowing through normalization and `_update_tabs`, and
the defect is a config contract that silently lies about its own scope.

## Why it matters (vision link)

`VISION.md:24-25` — "every wasted token in `generate_interface()` is paid on
EVERY turn. Bloat is the enemy." `VISION.md:33` — waste includes "untruncated
listings". A declared config that does not bound the field it describes is
also an honesty problem: an operator who sets `max_url_chars=300` to control
context cost gets no such control. Both fixes are app-local, so this advances
the extension-only rule (`VISION.md:12-15`) with no core change.

## Suggested fix

One session, app-shaped, no core edit:

1. Decide the contract and make code and manifest agree. Prefer actually
   capping the URL: in `apps/source_rank/handler.py:180-187` wrap `norm` with
   `_cap(norm, max_url_chars)` before storing, and in
   `apps/search_pool/handler.py:130-136` cap `canonical` the same way (keep the
   full URL in the execute result if downstream `fetch_url` handoff needs it —
   only bound what is persisted/rendered in the tab). Add a truncation flag
   consistent with the existing `t_cap`/`s_cap` signals.
2. If capping the URL would break the `fetch_params` handoff, instead correct
   the two `config_schema` descriptions (`source_rank/manifest.py:33`,
   `search_pool/manifest.py:55-56`) to say "Per title/snippet char cap" so the
   contract is honest; do not leave a knob that claims a URL bound it lacks.
3. Do **not** change `execute()` result shape, scoring/dedupe keys, or error
   strings. Verify by observation in `python -m cli_service.server -s`: set
   `max_url_chars=300`, open a tab with a 50,000-char source URL, and confirm
   the rebuilt tab is bounded and the rendered `url` field is ≤300 chars (or,
   under option 2, that the manifest no longer claims a URL cap). Run
   `tests/test_apps_source_rank.py -q` and `tests/test_apps_search_pool.py -q`.

## Builder notes
Batch-C (2519dec, merged dd478df): network fix + regression test in tests/test_batch_c_network_regressions.py or flipped baseline. Targeted 75 + app-smoke green.

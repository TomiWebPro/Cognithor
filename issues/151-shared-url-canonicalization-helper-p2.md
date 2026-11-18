# [P2] URL canonicalization / dedupe-key logic duplicated across five apps (two copies byte-identical, variants already drifting)

- Status: open
- Area: leverage
- Found: 2026-11-18 by cognithor-audit (run #audit-2026-11-18-v2)
- App/core paths:
  - `apps/source_rank/handler.py:69` (`_normalize_url`)
  - `apps/search_pool/handler.py:86` (`_canonical_url`) — byte-for-byte identical to `source_rank`'s apart from the docstring
  - `apps/answer_seed/handler.py:110` (`_canon_url`) — diverging variant (strips `www.`, bare `utm`, sorts query pairs)
  - `apps/source_notebook/handler.py:57` (`_url_key`) — diverging variant (`urlunsplit`, sorted query)
  - `apps/answer_draft/handler.py:60` (`_norm_url`) — variant dropping the query entirely

## Problem
Five apps reimplement "canonicalize an http(s) URL into a dedupe key": lowercase scheme/host, drop fragment and `utm_*`/tracking params, normalize trailing slash/query. Two are verbatim copies:

```python
# source_rank/handler.py:69 and search_pool/handler.py:86 (identical bodies)
parts = urllib.parse.urlsplit(str(value or "").strip())
scheme = parts.scheme.lower()
if scheme not in ("http", "https"): return ""
host = (parts.hostname or "").lower().rstrip(".")
...
query_pairs = [(k, v) for k, v in urllib.parse.parse_qsl(parts.query, keep_blank_values=True)
               if not k.lower().startswith("utm_") and k.lower() not in _TRACKING_PARAMS]
```

The other three are drifting variants (different `www.`/`utm`/sorting/query handling), which already produce different dedupe keys for the same URL — inconsistent behavior across apps. `_TRACKING_PARAMS`/`_TRACKING_KEYS` sets are also maintained separately in `source_rank`, `search_pool`, `answer_seed` and `source_notebook`.

No existing issue covers this: #121 files text-field `_cap`/`norm_key` dedupe helpers, and #098 files network destination-safety helpers — neither is URL canonicalization. A grep of `issues/` and `proposals/_lib-requests.md` found no canonical-url/`_canon_url`/`_url_key` request.

## Why it matters (vision link)
VISION.md leverage lens: "missing shared helpers in `apps/_lib/` that N apps reimplement." Five copies with three already diverging mean the same source URL can dedupe differently depending on which app processes it, and any fix to tracking-param handling must be applied five times.

## Suggested fix
Because `apps/_lib/` is gate-owned, a builder should first record the request in `proposals/_lib-requests.md`, then (after gate lands it) add `apps/_lib/url.py::canonical_url(value, *, drop_www=False, sort_params=False, keep_query=True) -> str` with a single centralized tracking-param set, and migrate all five apps to it **preserving each app's current output** (parameterize the divergent behaviors rather than changing semantics). Observe via `python main.py -s` that each app's existing dedupe smoke still produces its prior keys and that `utm`/fragment/trailing-slash variants still collapse as before.

## Builder notes
(leave empty; builder fills in what it did + commit)

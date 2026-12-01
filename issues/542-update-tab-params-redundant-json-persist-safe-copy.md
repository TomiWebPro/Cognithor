# [P2] The #064 no-op guard deep-copies the stored params a second time on every `update_tab_params()` call

- Status: done
- Area: waste
- Found: 2026-11-30 by cognithor-audit (run #issue-finder-2026-11-30)
- App/core paths:
  - `core/app/app_manager.py:1338-1339` — `persisted = _json_persist_safe(merged)` is the required sanitizing copy; the very next line compares it to `_json_persist_safe(old_params)`, a second full recursive copy of the already-JSON-native stored params.
  - `core/app/app_manager.py:94-126` — `_json_persist_safe()` recursively rebuilds every dict/list and unions a `frozenset` of ancestor ids at each level.
  - `core/app/app_manager.py:1329-1334` — `old_params` is produced exclusively by `json.loads(existing["params"])`, so it is already JSON-native, cycle-free and serializable; sanitizing it again is provably a no-op.
  - `core/app/app_manager.py:947-955` — hot caller: `process_tab_operations()` funnels every app-emitted `_update_tabs` through `update_tab_params()` on each execute in both dispatch paths.
  - `core/app/app_manager.py:1246-1250` — hot caller: `__context_window__` params are rewritten on every context rebuild.
  - `issues/064-skip-noop-tab-interface-and-params-db-writes-p1.md:Builder notes` — the fix that introduced this copy ("run the result through `_json_persist_safe`, and compare against the persisted form"); the redundant second call is not part of the intended fix.

## Problem

The no-op guard added for done #064 sanitizes both sides of the comparison even though only one side can contain app-supplied data:

```python
# core/app/app_manager.py:1329-1339
old_params = {}
if existing["params"]:
    try:
        old_params = json.loads(existing["params"])
    except (json.JSONDecodeError, TypeError):
        pass
merged = {}
merged.update(old_params)
merged.update(params)
persisted = _json_persist_safe(merged)
if persisted == _json_persist_safe(old_params):   # <-- redundant second deep copy
```

`old_params` comes from `json.loads`, so `_json_persist_safe(old_params) == old_params` for every possible stored value: there are no cycles, tuples, sets or custom objects to coerce. The second walk runs on *every* call — no-op and genuine changes alike — and its result is immediately discarded.

Measured read-only against this checkout by importing the real `core.app.app_manager` module and timing the two calls (best of 3 runs):

```text
stored bytes   _json_persist_safe(merged)   redundant _json_persist_safe(old_params)   sanitized == json.loads
       24,700                    0.29 ms                                    0.26 ms                       True
      248,900                    3.07 ms                                    2.64 ms                       True
    1,248,900                   14.02 ms                                   15.22 ms                       True
```

At the multi-megabyte tab sizes already established by open #053/#302/#308, the guard roughly doubles the per-update sanitization cost. Both the simulator and production `AgentRunner` reach this code through `process_tab_operations()` (agent.md rule 3), so a human rehearsing the same app execute pays the same overhead.

This is distinct from #064 (done; the source of the regression, and about avoiding the DB `UPDATE`, not the comparison cost), #531 (the throwaway `_interface_render_key()` SHA-256 in `refresh_interface()`, a different function), #260 (reserved-key bypass via the merge at `:1335-1337`, Area: security), #432 (`_find_tab_by_app_and_label()`'s full-row scan), and #302/#308 (the large blobs that amplify the cost). No open issue body mentions `_json_persist_safe`, `old_params` or `core/app/app_manager.py:1339`.

## Why it matters (vision link)

`VISION.md:27` — "Lean and fast"; `VISION.md:24-25` — "context is rebuilt every turn, so every wasted token in `generate_interface()` is paid on EVERY turn. Bloat is the enemy"; `VISION.md:33` — "Waste: verbose interfaces, untruncated listings, duplicate context." The duplicate recursive copy is pure CPU/allocation with byte-identical output, paid on every tab update in both dispatch paths — the same per-turn-waste class as open #531. It makes a fix that was supposed to reduce per-turn work net more expensive on large tabs.

## Suggested fix

Core change is unavoidable: both the guard and the helper live in frozen `core/app/app_manager.py`, not in an app.

1. At `core/app/app_manager.py:1339`, compare against the already-plain dict: `if persisted == old_params:`. Leave `:1338`'s sanitization of `merged` intact — it is what protects against cycles from app-supplied `_update_tabs` payloads (#097). No behavior change: the equality result is identical for all `json.loads`-derived `old_params`.
2. Observe, don't assert (agent.md rule 1): run `python -m cli_service.server -s` and `python3 tests/sim_observe.py`, read the full output, and confirm the #064 write-spy still reports zero no-op params updates and at least one genuine param change — i.e. the skip decision is unchanged while the redundant walk is gone.

## Builder notes
Batch-M3 (6eaa14c/2c05abc, merged 41650d2): fix + test; test_batch_m3_waste 57 + touched suites + sim_observe green.


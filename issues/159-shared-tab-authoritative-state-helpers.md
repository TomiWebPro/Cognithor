# [P2] parse_cap / agent_key / empty_state / result_base scaffolding copied across ~15 tab-authoritative apps

- Status: open
- Area: leverage
- Found: 2026-11-18 by cognithor-audit (run #audit-2026-11-18)
- App/core paths:
  - `_parse_cap` byte-identical in 6 apps: `apps/answer_outline/handler.py:70`, `apps/answer_seed/handler.py:79`, `apps/claim_drift/handler.py:77`, `apps/generality_audit/handler.py:143`, `apps/question_intake/handler.py:95`, `apps/temporal_audit/handler.py:95`
  - `_agent_key` (`return str(agent_id or "")`) in 15 apps (e.g. `answer_outline:53`, `answer_seed:62`, `claim_cluster:73`, `claim_drift:60`, `metric_reconcile:54`, `question_intake:78`, `temporal_audit:78`, ...)
  - `_empty_state` factory in 11 apps (e.g. `answer_outline:97`, `answer_seed:169`, `claim_cluster:111`, `generality_audit:423`, `temporal_audit:171`, ...)
  - `_result_base` success-dict builder in 5 apps (e.g. `answer_outline:292`, `answer_seed:323`, `claim_cluster:277`, `generality_audit:439`, `temporal_audit:352`)
  - `_row_get` (dict-or-sqlite.Row accessor) in 3 apps (`answer_outline:534`, `claim_drift:528`, `question_intake:509`)

## Problem
The tab-authoritative answer/claim family of apps repeat the same small state/result scaffolding instead of importing pure helpers from `apps/_lib/`. The validating cap is byte-identical across six apps:

```python
# answer_outline/handler.py:70 (identical in all 6)
def _parse_cap(value, default: int, lo: int, hi: int):
    """Return (value, ok). None/'' = default; bad/out-of-range = (default, False)."""
    if value is None or value == "":
        return default, True
    try:
        n = int(value)
    except (TypeError, ValueError):
        return default, False
    if n < lo or n > hi:
        return default, False
    return n, True
```

These apps then repeat `_agent_key`, an `_empty_state()` factory, a `_result_base(...)` builder, and `finalize()`/`failed()` closures that recompute a derived view and stamp the result. The duplication spans ~15 apps and is paid on every rebuild.

This is distinct from: #089 (`coerce_int`-style scalar clamps in FS/net apps, no `ok` flag, disjoint app set); #129 (`_field`/`_capped_value`/`_normalise_tab`/`_find_tab` in five *compose* apps); #115 (a *vision* finding that a global dict is canonical — it argues against a bounded store); and #143 (the raw-SQL `_svc` read). None names these pure construction helpers. A grep confirms `_agent_key`, `_empty_state`, `_result_base`, `_parse_cap`, and `_row_get` appear in zero issues or proposals.

## Why it matters (vision link)
VISION.md:34 "missing shared helpers in `apps/_lib/` that N apps reimplement" and VISION.md:25 (state is rebuilt every turn, so boilerplate is paid everywhere). Hand-maintained copies drift in validation semantics (`ok` flag, range checks) and make the #115/#143 cleanups a many-file change.

## Suggested fix
Gate adds a shared `apps/_lib/state.py` with pure helpers — `parse_cap(value, default, lo, hi) -> (value, ok)`, `agent_key(agent_id)`, `empty_state(...)`, `result_base(...)`, `row_get(row, key, default)` — deliberately **not** a bounded store, then migrates the apps in small batches (one batch per builder run is fine). Preserve exact behavior; observe one smoke per migrated app that caps, state stamping, and results render identically.

## Builder notes
(leave empty; builder fills in what it did + commit)

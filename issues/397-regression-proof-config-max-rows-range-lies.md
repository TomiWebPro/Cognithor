# [P2] regression_proof config_schema advertises max_rows 1-100 but handler clamps to 60

- Status: done
- Area: drift
- Found: 2026-11-26 by cognithor-app-audit (relay A)
- App/core paths: `apps/regression_proof/manifest.py:48`, `apps/regression_proof/manifest.py:24`, `apps/regression_proof/handler.py:33,377-378`

## Problem
The admin-facing config schema declares a wider range than the handler enforces:

- `manifest.py:48` — `config_schema` entry: `"description": "Max transition rows kept (1-100)."`, default 30.
- `manifest.py:24` — the per-call parameter says `"Max transition rows emitted (1-60, default 30)"`.
- `handler.py:33` — `_MAX_ROWS = 60`.
- `handler.py:377-378` — `max_rows = _coerce_int(params.get("max_rows", cfg.get("max_rows", _DEFAULT_MAX_ROWS)), _DEFAULT_MAX_ROWS, 1, _MAX_ROWS)`, i.e. clamped to 1-60.

An admin who sets `max_rows=80` in the app config (a value the config schema
explicitly advertises as valid) is silently clamped down to 60. The two
manifests disagree with each other and with the code.

## Why it matters (vision link)
Vision: admin settings must be honest about their accepted ranges. A settings
panel that offers 1-100 while the engine silently caps at 60 is a
configuration trap — the admin believes a larger row budget is active when it
is not, and the discrepancy is invisible in the tab (only a generic
"(capped: tests/rows/chars)" line appears).

## Suggested fix
One-line app-shaped edit, no core change: in
`apps/regression_proof/manifest.py:48`, change the `config_schema` `max_rows`
description from `"Max transition rows kept (1-100)."` to
`"Max transition rows kept (1-60)."` so it matches `manifest.py:24` and the
`_MAX_ROWS = 60` clamp. (Alternatively, if 100 is the intended ceiling, raise
`_MAX_ROWS` to 100 in `handler.py:33` and update `manifest.py:24` — but the
narrower, code-matching fix is preferred.)

## Builder notes
Batch-M2 (9964643, merged 860cbea): fix + regression test (tests/test_batch_m2_fixes.py, 22 pass); touched suites 74 + parity 46 pass, sim_observe green.

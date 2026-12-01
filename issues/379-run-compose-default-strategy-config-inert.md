# [P2] run_compose "Default Strategy" config is inert — merge always falls back to all_agree

- Status: done
- Area: waste
- Found: 2026-11-26 by cognithor-app-audit-a (app-usefulness audit)
- App/core paths:
  - `apps/run_compose/manifest.py:88-89` — `config_schema` declares `"Default Strategy"` (`strategy`, default `all_agree`)
  - `apps/run_compose/handler.py:188-195` — `_app_config()` loads the app config
  - `apps/run_compose/handler.py:752-753` — only `max_rows` / `max_chars` are consumed from that config
  - `apps/run_compose/handler.py:764-765` — `config` is never passed into the mode engines
  - `apps/run_compose/handler.py:406-407` — `_mode_merge` reads only `p.get('strategy')`, never the config

## Problem

An operator who sets the admin **Default Strategy** config for `run_compose`
gets no effect. The setting is declared in `config_schema` and loaded by
`_app_config()`, but the only config values threaded into the engine are
`max_rows` and `max_chars`. `_mode_merge` takes strategy solely from the
per-call model param:

```python
# apps/run_compose/handler.py:407
strategy = _clean(p.get('strategy'), 24).lower(); strategy = strategy if strategy in _STRATEGIES else 'all_agree'
```

Measured on this checkout with three disagreeing branches (`v = X, Y, X`) and a
field rule naming `v`:

```
config {"strategy":"majority"}, no model param:
  verdict=unresolved  merged_json={}
  conflict_audit ... "strategy":"all_agree","resolved":false,
                     "reason":"values disagree; all_agree requires consensus"
model param strategy="majority" (same merge):
  verdict=ready  merged_json={"v":"X"}
```

So the documented majority/union/by_label/prefer/first_success strategies can
only be selected by the model in the tool call. The admin config UI
(`cli_service/interactive.py:861-883`, `api_service/routers/apps_router.py:57-72`,
as established in #366) offers "Default Strategy" as an editable field, but
editing it changes nothing — a silent no-op that misleads the operator and
produces the wrong merge verdict for an agent that relies on the configured
default. This is the inverse of #366/#370/#374 (those read config fields that
are *not* declared); here the field is declared but *not read*. None of them,
nor #371 (a cap that is declared but never enforced), covers this app or this
failure mode.

## Why it matters (vision link)

VISION.md:32 "Lean and fast" and the config contract: `config_schema` is the
set of knobs an operator can tune at zero context cost. A declared knob that is
never read is worse than no knob — it invites an admin to "fix" merge behaviour
without touching the model-facing params, then silently fails, costing an
extra debugging turn. The agent-visible result (`verdict=unresolved`) is wrong
relative to the operator's configured intent.

## Suggested fix

App-shaped; no core or `apps/_lib/` edits.

1. In `apps/run_compose/handler.py:752`, keep the loaded `config` and pass it
   into the engine map at :764-765 (e.g. add `config` as an argument to
   `_mode_merge`), then at :407 use
   `strategy = _clean(p.get('strategy', config.get('strategy', 'all_agree')), 24).lower()`
   so the admin default applies when the model omits the param. Leave the
   model param as the override.
2. If the team prefers strategy to be model-only, instead delete the `strategy`
   entry from `apps/run_compose/manifest.py:88-89` so the config UI stops
   advertising a dead knob. Do not do both.
3. Do not change the result/interface shapes, caps, clamps, mode list or empty
   hint. No `generate_interface()` prose changes.
4. Observe with `python3 -c` calling `execute_run_compose` twice on the X/Y/X
   branches above — once with `_app_config={'strategy':'majority'}` and no model
   param, once with `strategy='majority'` as a param — and confirm both return
   `verdict=ready`, `merged_json={"v":"X"}`. Then set the field in
   `python -m cli_service.server -s` and confirm a merge with no `strategy`
   param honours it.

## Builder notes
Batch-M3 (6eaa14c/2c05abc, merged 41650d2): fix + test; test_batch_m3_waste 57 + touched suites + sim_observe green.


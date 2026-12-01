# [P2] flaky_detector reads max_runs and max_rows from app config but does not declare them in config_schema

- Status: done
- Area: drift
- Found: 2026-11-26 by cognithor-app-audit-a (app-usefulness audit)
- App/core paths:
  - `apps/flaky_detector/manifest.py:45-50` — `config_schema` declares only `min_flips`, `rerun_count`, `max_tests`, `max_chars`
  - `apps/flaky_detector/manifest.py:20,22` — `max_runs` (default 12, max 30) and `max_rows` (default 30, max 60) exist as per-call params
  - `apps/flaky_detector/handler.py:283,285` — both are read from the app config dict via `_app_config_from` (`:72-83`)
  - `apps/flaky_detector/handler.py:288-289,314-317` — `max_runs` caps consumed runs; `max_rows` caps emitted rows and verdict buckets
  - `cli_service/interactive.py:861-883`, `api_service/routers/apps_router.py:57-72` — both enumerate fields from `config_schema` (as established in #366)
  - Contrast: open #366/#370/#374/#383/#384/#385 file this same defect per-app for `code_scan`, `context_audit`, `field_extract`, `source_diversity`, `test_scaffold`, `agent_chat`; existing flaky_detector issues (#261 handoff, #279/#327 shared helpers, #312 normalize helper, #308 render-cap contrast) are not config-schema drift

## Problem

The scanner flags `undeclared_config` (medium) on `flaky_detector`: two cap
knobs are read at runtime but cannot be set through the supported admin config
surface. The handler reads both from the app config dict:

```python
# apps/flaky_detector/handler.py:283,285
max_runs = _coerce_int(params.get("max_runs", cfg.get("max_runs", 12)), 12, 1, _MAX_RUNS)
max_rows = _coerce_int(params.get("max_rows", cfg.get("max_rows", 30)), 30, 1, _MAX_ROWS)
```

But `apps/flaky_detector/manifest.py:45-50` declares only `min_flips`,
`rerun_count`, `max_tests` and `max_chars` — none named `max_runs` or `max_rows`.
The CLI config flow (`cli_service/interactive.py:883`) and
`GET /apps/{id}/config/schema` (`api_service/routers/apps_router.py:57-72`)
enumerate `config_schema`, so an operator cannot set either cap anywhere in the
admin UI/API. Every caller must pass them as per-call params, which puts the
payload and render caps in the model's request on every analyze instead of
setting them once.

This is not cosmetic. Measured on this checkout (`cl100k_base`): at 12 runs ×
30 tests the agent-supplied `runs` payload is 17,414 tokens and the execute
result is 4,699 tokens; at the hard ceilings the result reaches 22,704 tokens.
`max_runs` bounds the former, `max_rows` the latter. An admin who needs to
tighten either for a lean context budget has no supported channel. The sibling
scanners in the plan's settings pass already declare their read knobs; these
two were missed.

Not already filed: the five issues that mention `flaky_detector` are a dangling
`bug_repro` handoff (#261), three shared-helper requests (#279/#312/#327) and a
render-cap contrast reference (#308) — none is config-schema drift.

## Why it matters (vision link)

`VISION.md:12-15` makes `manifest.py + handler.py` the whole app contract: a
knob that exists only in the handler is not part of the advertised capability.
`VISION.md:24-25` says context is rebuilt every turn and admin config is the
zero-token tuning channel, so a cap that can only be passed as a model param is
paid per call instead of once by an operator. `audits/PLAN.md:39-49` established
the settings pass and declared undeclared knobs in five other apps; this one
was missed.

## Suggested fix

Add two entries to `apps/flaky_detector/manifest.py` `config_schema`
(lines 45-50), matching the per-call params at `manifest.py:20,22` — no handler
or core edit:

- `{"name": "max_runs", "type": "integer", "label": "Max Runs", "description": "Max runs consumed (1-30).", "required": False, "default": 12}`
- `{"name": "max_rows", "type": "integer", "label": "Max Rows", "description": "Max result rows (1-60).", "required": False, "default": 30}`

Verify: `python3 scripts/app_audit.py dossier flaky_detector` no longer shows
`undeclared_config`; the CLI config screen for `flaky_detector` lists six
fields; an admin-config `max_runs=4` / `max_rows=10` with no per-call override
caps the consumed runs and emitted rows. Run
`python3 -m pytest tests/test_apps_flaky_detector.py`.

## Builder notes
Batch-M2 (9964643, merged 860cbea): fix + regression test (tests/test_batch_m2_fixes.py, 22 pass); touched suites 74 + parity 46 pass, sim_observe green.


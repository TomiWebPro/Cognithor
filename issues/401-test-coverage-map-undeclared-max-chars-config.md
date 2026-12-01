# [P2] test_coverage_map reads max_chars from app config but does not declare it in config_schema

- Status: done
- Area: drift
- Found: 2026-11-26 by cognithor-app-audit-a (app-usefulness audit, relay node A)
- App/core paths:
  - `apps/test_coverage_map/manifest.py:39-45` — `config_schema` declares only `working_dir`, `max_files`, `max_symbols`, `max_rows`, `include_private`
  - `apps/test_coverage_map/manifest.py:21` — `max_chars` exists as a per-call param (default 200, max 1000)
  - `apps/test_coverage_map/handler.py:388-389` — `max_chars` is read from the app config dict (`cfg.get("max_chars", 200)` via `_app_config_from`, `:102-113`)
  - `apps/test_coverage_map/handler.py:276,429,441,451,494` — that value caps rendered signatures, issue reasons and the `scaffold_params.code_json` sketch
  - `cli_service/interactive.py:861-883`, `api_service/routers/apps_router.py:57-72` — both enumerate fields from `config_schema`, so an undeclared key is unreachable from the admin UI/API (as established in #366)
  - Contrast: open #383/#384/#385 file this same defect per-app for `source_diversity`, `test_scaffold`, `agent_chat`; existing `test_coverage_map` issues (#141/#160/#166/#177/#181/#221/#245/#327) are shared-helper or jail items, not config-schema drift.

## Problem

The scanner flags `undeclared_config` (medium) on `test_coverage_map`: one cap
knob is read at runtime but cannot be set through the supported admin config
surface. The handler reads it from the app config dict:

```python
# apps/test_coverage_map/handler.py:386-389
max_rows = _coerce_int(
    params.get("max_rows", cfg.get("max_rows", 20)), 20, 1, _MAX_ROWS_CAP)
max_chars = _coerce_int(
    params.get("max_chars", cfg.get("max_chars", 200)), 200, 1, _MAX_CHARS_CAP)
```

`cfg` comes from `_app_config_from` (`:102-113`), so an admin-config value is a
genuine fallback when no per-call `max_chars` is supplied. But
`apps/test_coverage_map/manifest.py:39-45` declares only five settings;
`max_chars` is a real per-call param at `manifest.py:21` (default 200, cap 1000)
and is applied at `handler.py:276,429,441,451,494` to every signature, issue
reason and the ready-to-paste `code_json` sketch. Because the CLI config flow
and `GET /apps/{id}/config/schema` enumerate `config_schema`, an operator cannot
set this cap once — every caller must pass it as a model param on each execute.

Not already filed: the eight issues that mention `test_coverage_map` are
shared-helper requests (`_glob_anchor`, AST signature, split-names, path jail,
`_as_bool`, guarded walker, preview renderer, truncated-summary suffix), none
about config-schema drift.

## Why it matters (vision link)

`VISION.md:12-15` makes `manifest.py + handler.py` the whole app contract: a
knob that exists only in the handler is not part of the advertised capability.
`VISION.md:24-25` says admin config is the zero-token tuning channel, so a cap
that can only be passed as a model param is paid per call instead of once by an
operator. `VISION.md:22-23` (human-drivable simulator) likewise gives no way to
set it in the UI.

## Suggested fix

Add one entry to `apps/test_coverage_map/manifest.py` `config_schema` (no
handler or core edit), matching the param at `manifest.py:21`:

- `{"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per sketch/reason char cap (1-1000).", "required": False, "default": 200}`

Verify: `python3 scripts/app_audit.py dossier test_coverage_map` no longer shows
`undeclared_config`; the CLI config screen for `test_coverage_map` lists six
fields; an admin-config `max_chars=120` with no per-call override shortens the
rendered signatures/reasons and the `code_json` sketch. Run
`python3 -m pytest tests/test_apps_test_coverage_map.py -q`.

## Builder notes
Batch-M2 (9964643, merged 860cbea): fix + regression test (tests/test_batch_m2_fixes.py, 22 pass); touched suites 74 + parity 46 pass, sim_observe green.


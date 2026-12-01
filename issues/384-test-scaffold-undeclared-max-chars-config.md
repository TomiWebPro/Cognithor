# [P2] test_scaffold reads max_chars from app config but does not declare it in config_schema

- Status: done
- Area: drift
- Found: 2026-11-26 by cognithor-app-audit-b (app-usefulness audit)
- App/core paths:
  - `apps/test_scaffold/manifest.py:39-43` — `config_schema` declares only `max_symbols`, `max_cases`, `framework`
  - `apps/test_scaffold/manifest.py:24` — `max_chars` exists as a per-call param (default 800, max 2000)
  - `apps/test_scaffold/handler.py:222` — `max_chars` is read from the app config dict
  - `apps/test_scaffold/handler.py:271` — that value caps every generated case body before it enters `cases` / `test_code` / `write_params`
  - `cli_service/interactive.py:861-883`, `api_service/routers/apps_router.py:57-72` — both enumerate fields from `config_schema` (as established in #366)
  - Contrast: open #366/#370/#374/#383 file this same defect per-app for `code_scan`, `context_audit`, `field_extract`, `source_diversity` with different keys; existing test_scaffold issues (#131/#166/#245/#327) are shared-helper items, not config-schema drift.

## Problem

The scanner flags `undeclared_config` (medium) on `test_scaffold`: one cap
knob is read at runtime but cannot be set through the supported admin config
surface. The handler reads it from the app config dict:

```python
# apps/test_scaffold/handler.py:220-222
max_symbols = _coerce_int(params.get("max_symbols", cfg.get("max_symbols", 10)), 10, 1, _MAX_SYMBOLS)
max_cases = _coerce_int(params.get("max_cases", cfg.get("max_cases", 40)), 40, 1, _MAX_CASES)
max_chars = _coerce_int(params.get("max_chars", cfg.get("max_chars", 800)), 800, 1, _MAX_CHARS)
```

But `apps/test_scaffold/manifest.py:39-43` declares only three settings.
`max_chars` is a real per-call param at `manifest.py:24` (default 800, cap
2000) and is applied at `handler.py:271` to every case body; it therefore
bounds the three copies of the generated code in the execute result (measured
626 tok for one symbol, 6,295 tok for the default 10-symbol call). The CLI
config flow (`cli_service/interactive.py:883`) and
`GET /apps/{id}/config/schema` (`api_service/routers/apps_router.py:57-72`)
enumerate `config_schema`, so an operator cannot set `max_chars` anywhere in
the admin UI/API. Every caller must pass it as a model param on each scaffold,
instead of setting the cap once.

Not already filed: the four issues that mention `test_scaffold`
(#131/#166/#245/#327) are shared-helper requests (`_str_list`, split-names,
preview renderer, truncated-summary suffix), not config-schema drift.

## Why it matters (vision link)

`VISION.md:12-15` makes `manifest.py + handler.py` the whole app contract: a
knob that exists only in the handler is not part of the advertised capability.
`VISION.md:24-25` says context is rebuilt every turn and admin config is the
zero-token tuning channel, so a cap that can only be passed as a model param
is paid per call instead of once by an operator.

## Suggested fix

Add one entry to `apps/test_scaffold/manifest.py` `config_schema` (no handler
or core edit), matching the param at `manifest.py:24`:

- `{"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per-case test-code char cap (1-2000).", "required": False, "default": 800}`

Verify: `python3 scripts/app_audit.py dossier test_scaffold` no longer shows
`undeclared_config`; the CLI config screen for `test_scaffold` lists four
fields; an admin-config `max_chars=120` with no per-call override shortens each
generated case. Run `python3 -m pytest tests/test_apps_test_scaffold.py`.

## Builder notes
Batch-M2 (9964643, merged 860cbea): fix + regression test (tests/test_batch_m2_fixes.py, 22 pass); touched suites 74 + parity 46 pass, sim_observe green.


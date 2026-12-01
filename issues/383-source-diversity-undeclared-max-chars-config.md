# [P2] source_diversity reads max_chars from app config but does not declare it in config_schema

- Status: done
- Area: drift
- Found: 2026-11-26 by cognithor-app-audit-a (app-usefulness audit)
- App/core paths:
  - `apps/source_diversity/manifest.py:41-46` — `config_schema` declares only `max_sources`, `max_field_chars`, `concentration_threshold`, `max_gaps`
  - `apps/source_diversity/manifest.py:21` — `max_chars` exists as a per-call param (default 300, max 1000)
  - `apps/source_diversity/handler.py:258-261` — `max_chars` is read from the app config dict
  - `cli_service/interactive.py:861-883`, `api_service/routers/apps_router.py:57-72` — both enumerate fields from `config_schema` (as established in #366)
  - Contrast: open #365/#366/#370/#374 file this same defect per-app for `claim_audit`, `code_scan`, `context_audit`, `field_extract` with different keys; existing source_diversity issues (#121/#142/#143/#201/#270/#287/#312) are shared-helper items.

## Problem

The scanner flags `undeclared_config` (medium) on `source_diversity`: one cap
knob is read at runtime but cannot be set through the supported admin config
surface. The handler reads it from the app config dict:

```python
# apps/source_diversity/handler.py:258-261
max_chars = _clamp_int(
    params.get("max_chars", config.get("max_chars", _DEFAULT_MAX_CHARS)),
    _DEFAULT_MAX_CHARS, 1, _HARD_MAX_CHARS,
)
```

But `apps/source_diversity/manifest.py:41-46` declares only four settings.
The CLI config flow (`cli_service/interactive.py:883`) and
`GET /apps/{id}/config/schema` (`api_service/routers/apps_router.py:57-72`)
enumerate `config_schema`, so an operator cannot set `max_chars` anywhere in
the admin UI/API. Every caller must pass it as a per-call param, which puts the
reason/gap-query cap in the model's request on every audit instead of setting
it once. `max_chars` bounds the six gap-query lines plus the `Next:` JSON that
the tab replays every turn (measured 320–414 tok/turn on this checkout), so it
is not a cosmetic knob.

Not already filed for this app: the eight existing issues that mention
`source_diversity` are all shared-helper requests, not config-schema drift.

## Why it matters (vision link)

`VISION.md:12-15` makes `manifest.py + handler.py` the whole app contract: a
knob that exists only in the handler is not part of the advertised capability.
`VISION.md:24-25` says context is rebuilt every turn and admin config is the
only zero-token tuning channel, so a cap that can only be passed as a model
param is paid per call instead of once by an operator.

## Suggested fix

Add one entry to `apps/source_diversity/manifest.py` `config_schema` (no handler
or core edit), matching the param at `manifest.py:21`:

- `{"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per query/reason char cap (1-1000).", "required": False, "default": 300}`

Verify: `python3 scripts/app_audit.py dossier source_diversity` no longer shows
`undeclared_config`; the CLI config screen for `source_diversity` lists five
fields; an admin-config `max_chars=80` with no per-call override shortens gap
queries and reasons. Run `python3 -m pytest tests/test_apps_source_diversity.py`.

## Builder notes
Batch-M2 (9964643, merged 860cbea): fix + regression test (tests/test_batch_m2_fixes.py, 22 pass); touched suites 74 + parity 46 pass, sim_observe green.


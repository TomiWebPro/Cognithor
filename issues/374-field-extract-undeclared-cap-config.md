# [P2] field_extract reads max_text_chars and max_pattern_chars from app config but declares neither

- Status: done
- Area: drift
- Found: 2026-11-26 by cognithor-app-audit-a (app-usefulness audit)
- App/core paths:
  - `apps/field_extract/manifest.py:44-48` — `config_schema` declares only `max_fields`, `max_rows`, `max_chars`, `timeout_seconds`
  - `apps/field_extract/handler.py:235-242` — `max_text_chars` (`:236`) and `max_pattern_chars` (`:239-242`) are read via `config.get(...)`
  - `apps/field_extract/manifest.py:24-25` — both knobs exist as per-call params
  - `cli_service/interactive.py:861-883`, `api_service/routers/apps_router.py:57-72` — both enumerate fields from `config_schema`
  - Contrast: open #365/#366/#370 file this same defect per-app for `claim_audit`, `code_scan` and `context_audit` with different keys; not filed for `field_extract` (#121/#124/#142/#143/#161/#185/#208/#222/#270/#284/#287/#312 are helper, ReDoS or state-access items).

## Problem

The scanner flags `undeclared_config` (medium) on `field_extract`: two cap knobs
are read at runtime but cannot be set through the supported admin config
surface.

```python
# apps/field_extract/handler.py:235-242
max_text = _clamp_int(
    params.get("max_text_chars", config.get("max_text_chars", _DEFAULT_MAX_TEXT)),
    _DEFAULT_MAX_TEXT, 1, _HARD_MAX_TEXT,
)
max_pattern = _clamp_int(
    params.get("max_pattern_chars", config.get("max_pattern_chars", _DEFAULT_MAX_PATTERN)),
    _DEFAULT_MAX_PATTERN, 1, _HARD_MAX_PATTERN,
)
```

But `apps/field_extract/manifest.py:44-48` declares only four settings. The CLI
config flow (`cli_service/interactive.py:883`) and `GET /apps/{id}/config/schema`
(`api_service/routers/apps_router.py:57-72`) enumerate `config_schema`, so an
operator cannot set the input-text cap or the per-regex length cap anywhere in
the admin UI/API. Every caller must pass them as per-call params, putting the
ReDoS/text budget in the model's request on every extraction instead of setting
it once. These are the two caps that bound the 1,682-token post-execute tab and
guard against catastrophic regex input, so leaving them admin-invisible is not
cosmetic.

## Why it matters (vision link)

`VISION.md:12-15` makes `manifest.py + handler.py` the whole app contract: a
knob that exists only in the handler is not part of the advertised capability.
`VISION.md:24-25` says context is rebuilt every turn and every wasted token is
paid on EVERY turn — admin config is the only zero-token tuning channel, so caps
that can only be passed as model params are paid per call instead of once by an
operator. `VISION.md:26-27` requires timeouts and caps to be enforced; an
undeclared cap cannot be audited or tightened by an operator.

## Suggested fix

Add two entries to `apps/field_extract/manifest.py` `config_schema` (no handler
or core edit), matching the params at `manifest.py:24-25`:

- `{"name": "max_text_chars", "type": "integer", "label": "Max Text Chars", "description": "Input text char cap (1-20000).", "required": False, "default": 8000}`
- `{"name": "max_pattern_chars", "type": "integer", "label": "Max Pattern Chars", "description": "Per-regex char cap; oversized patterns rejected (1-500).", "required": False, "default": 200}`

Verify: `python3 scripts/app_audit.py dossier field_extract` no longer shows
`undeclared_config`; the CLI config screen for `field_extract` lists all six
fields; an admin-config `max_text_chars=500` with no per-call override truncates
the passage; an admin-config `max_pattern_chars=50` rejects a 60-char pattern.
Run `python3 -m pytest tests/test_apps_field_extract.py`.

## Builder notes
Batch-M2 (9964643, merged 860cbea): fix + regression test (tests/test_batch_m2_fixes.py, 22 pass); touched suites 74 + parity 46 pass, sim_observe green.


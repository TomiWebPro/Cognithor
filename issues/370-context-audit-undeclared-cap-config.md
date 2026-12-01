# [P2] context_audit reads include_fresh, max_chars and max_tabs from app config but declares none of them

- Status: done
- Area: drift
- Found: 2026-11-26 by cognithor-app-audit-a (app-usefulness audit)
- App/core paths:
  - `apps/context_audit/manifest.py:44-48` — `config_schema` declares only `stale_turns`, `oversized_chars`, `max_close`
  - `apps/context_audit/handler.py:444` — `include_fresh=params.get("include_fresh", config.get("include_fresh", False))`
  - `apps/context_audit/handler.py:447` — `max_chars=params.get("max_chars", config.get("max_chars", _DEFAULT_MAX_CHARS))`
  - `apps/context_audit/handler.py:425,445` — `max_tabs` read from `config.get("max_tabs", _DEFAULT_MAX_TABS)`
  - `cli_service/interactive.py:861-883`, `api_service/routers/apps_router.py:57-72` — both enumerate fields from `config_schema` (as established in #366)
  - Contrast: open #366 and #365 file this same defect per-app for `code_scan` and `claim_audit` with different keys; this app is not covered. #291/#293/#323 concern tab scanning, #263 output markers, #158/`#163` shared helpers.

## Problem

The scanner flags `undeclared_config` (medium) on `context_audit`: three cap
knobs are read at runtime but cannot be set through the supported admin config
surface. The handler reads them from the app config dict:

```python
# apps/context_audit/handler.py:444-447
include_fresh=params.get("include_fresh", config.get("include_fresh", False)),
max_tabs=params.get("max_tabs", config.get("max_tabs", _DEFAULT_MAX_TABS)),
max_chars=params.get("max_chars", config.get("max_chars", _DEFAULT_MAX_CHARS)),
```

But `apps/context_audit/manifest.py:44-48` declares only `stale_turns`,
`oversized_chars`, `max_close`. The CLI config flow
(`cli_service/interactive.py:883`) and `GET /apps/{id}/config/schema`
(`api_service/routers/apps_router.py:57-72`) enumerate `config_schema`, so an
operator cannot set these three anywhere; every caller must pass them as
per-call params, putting them in the model's request and in context on each
audit. Two of them bound output that is measured at 3.2k–7.6k tokens per
execute: `max_chars` caps each reason string (`:310`) and `max_tabs` caps the
descriptor intake (`:180`).

Not already filed for this app: #158/#163 are done helper/state-access items;
#263, #291, #293, #323 are open but concern interface markers, `list_open_tabs`
materialization, the double tab scan and ephemeral-tab sizes respectively.

## Why it matters (vision link)

`VISION.md:12-15` makes `manifest.py + handler.py` the whole app contract: a
knob that exists only in the handler is not part of the advertised capability.
`VISION.md:24-25` says context is rebuilt every turn and every wasted token is
paid on EVERY turn — admin config is the only zero-token tuning channel, so
caps that can only be passed as model params are paid per call instead of once
by an operator.

## Suggested fix

Add three entries to `apps/context_audit/manifest.py` `config_schema` (no
handler or core edit), matching the existing params at `manifest.py:20,21,23`:

- `{"name": "include_fresh", "type": "boolean", "label": "Include Fresh", "description": "Include fresh tabs in close_list when oversized/duplicate.", "required": False, "default": False}`
- `{"name": "max_tabs", "type": "integer", "label": "Max Tabs", "description": "Max tab descriptors consumed (1-100).", "required": False, "default": 60}`
- `{"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per reason/label char cap (1-1000).", "required": False, "default": 300}`

Verify: `python3 scripts/app_audit.py dossier context_audit` no longer shows
`undeclared_config`; the CLI config screen for `context_audit` lists all six
fields; an admin-config `max_chars=80` with no per-call `max_chars` yields
shorter reason strings; config `include_fresh=true` closes a fresh duplicate
without passing it per call. Run `python3 -m pytest tests/test_apps_context_audit.py`.

## Builder notes
Batch-M2 (9964643, merged 860cbea): fix + regression test (tests/test_batch_m2_fixes.py, 22 pass); touched suites 74 + parity 46 pass, sim_observe green.

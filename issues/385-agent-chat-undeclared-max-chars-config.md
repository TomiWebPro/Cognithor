# [P2] agent_chat reads max_chars from app config but does not declare it in config_schema

- Status: done
- Area: drift
- Found: 2026-11-26 by cognithor-app-audit-a (app-usefulness audit)
- App/core paths:
  - `apps/agent_chat/manifest.py:32-37` — `config_schema` declares only `max_rows`, `max_body_chars`, `max_kept`, `poll_wait_seconds`
  - `apps/agent_chat/manifest.py:18` — `max_chars` exists as a per-call param (default 400, max 500)
  - `apps/agent_chat/handler.py:117-120` — `max_chars` is read from the app config dict
  - `apps/agent_chat/handler.py:90-100,199-201` — it caps every rendered message body with `truncate_text(..., marker="…")` before the body is echoed into the execute result and the post-execute tab
  - `cli_service/interactive.py:861-883`, `api_service/routers/apps_router.py:57-72` — both enumerate fields from `config_schema` (as established in #366)
  - Contrast: open #366/#370/#374/#383/#384 file this same defect per-app for `code_scan`, `context_audit`, `field_extract`, `source_diversity`, `test_scaffold` with the same key; existing agent_chat issues (#173/#281/#296/#313/#354) are clock/helper/store/wait/vision items, not config-schema drift

## Problem

The scanner flags `undeclared_config` (medium) on `agent_chat`: one cap knob is
read at runtime but cannot be set through the supported admin config surface.
The handler reads it from the app config dict:

```python
# apps/agent_chat/handler.py:117-120
max_chars = _clamp_int(
    params.get("max_chars", config.get("max_chars", _DEFAULT_MAX_CHARS)),
    _DEFAULT_MAX_CHARS, 1, _HARD_MAX_CHARS,
)
```

But `apps/agent_chat/manifest.py:32-37` declares only four settings, none named
`max_chars`. The CLI config flow (`cli_service/interactive.py:883`) and
`GET /apps/{id}/config/schema` (`api_service/routers/apps_router.py:57-72`)
enumerate `config_schema`, so an operator cannot set this render cap anywhere
in the admin UI/API. Every caller must pass it as a per-call param, which puts
the transcript cap in the model's request on every poll instead of setting it
once.

This is not cosmetic: the cap bounds the message bodies that the post-execute
tab replays on **every** context rebuild. Measured on this checkout
(`cl100k_base`, default caps, 20 messages of 400 chars): 854 tok for the rendered
tab and 1,859 tok for the execute result. The neighbouring `max_body_chars`
setting (storage cap, `handler.py:109-112`) *is* declared; the render cap is the
one an operator actually needs to shrink the per-turn transcript.

Not already filed: the five existing issues that mention `agent_chat` are a
done clock fix (#173), a shared time-serializer request (#281), an unbounded
shared-store load (#296), inert `_wait_seconds` (#313), and a Cognithorin UI
gap (#354) — none is config-schema drift.

## Why it matters (vision link)

`VISION.md:12-15` makes `manifest.py + handler.py` the whole app contract: a
knob that exists only in the handler is not part of the advertised capability.
`VISION.md:24-25` says context is rebuilt every turn and admin config is the
zero-token tuning channel, so a cap that can only be passed as a model param is
paid per call instead of once by an operator. `audits/PLAN.md:39-49` already
exposed undeclared knobs in five other apps; this one was missed.

## Suggested fix

Add one entry to `apps/agent_chat/manifest.py` `config_schema` (lines 32-37),
matching the param at `manifest.py:18` — no handler or core edit:

- `{"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per-message char cap in the rendered transcript (1-500).", "required": False, "default": 400}`

Verify: `python3 scripts/app_audit.py dossier agent_chat` no longer shows
`undeclared_config`; the CLI config screen for `agent_chat` lists five fields;
an admin-config `max_chars=80` with no per-call override shortens every rendered
message in the tab and result. Run `python3 -m pytest tests/test_apps_agent_chat.py`.

## Builder notes
Batch-M2 (9964643, merged 860cbea): fix + regression test (tests/test_batch_m2_fixes.py, 22 pass); touched suites 74 + parity 46 pass, sim_observe green.

# [P2] toolchain_probe reads five keys from app config but declares only three in config_schema

- Status: done
- Area: drift
- Found: 2026-11-26 by cognithor-app-audit-a (app-usefulness audit, relay node A)
- App/core paths:
  - `apps/toolchain_probe/manifest.py:41-45` — `config_schema` declares only `max_files`, `max_chars`, `include_convention`
  - `apps/toolchain_probe/manifest.py:16-23` — `op`, `working_dir`, `configs_json`, `tasks`, `max_unknown` are all real per-call params
  - `apps/toolchain_probe/handler.py:504` (`op`), `:341,:366` (`working_dir`), `:343` (`configs_json`), `:528` (`tasks`), `:523` (`max_unknown`) — each reads `cfg.get(...)`
  - `cli_service/interactive.py:861-883`, `api_service/routers/apps_router.py:57-72` — both enumerate `config_schema` (established in #366)
  - Contrast: open #366/#383/#401 file this same defect per-app for `code_scan`, `source_diversity`, `test_coverage_map` with different keys; the seven existing `toolchain_probe` issues (#129/#181/#196/#245/#279/#327/#345) are shared-helper, tab-state and terminal items, not config-schema drift.

## Problem

The scanner flags `undeclared_config` (medium) on `toolchain_probe`: five keys
are read at runtime but cannot be set through the supported admin config
surface. Representative reads:

```python
# apps/toolchain_probe/handler.py:504
op = str(params.get("op") or cfg.get("op") or "probe").strip().lower()
# :523
max_unknown = _coerce_int(params.get("max_unknown", cfg.get("max_unknown", 4)), 4, 1, _MAX_UNKNOWN_CAP)
# :528
tasks_raw = params.get("tasks", cfg.get("tasks", "test,lint,typecheck,build"))
# :341, :366
wd_display = _clean_str(params.get("working_dir") or cfg.get("working_dir") or "", max_chars)
wd_raw = str(params.get("working_dir") or cfg.get("working_dir") or ".").strip() or "."
# :343 (inline offline path)
raw_inline = params.get("configs_json", cfg.get("configs_json", ""))
```

`cfg` comes from `_app_config_from` (`handler.py:126-137`), so each is a genuine
admin-config fallback. But `manifest.py:41-45` declares only three settings, and
the CLI config flow and `GET /apps/{id}/config/schema` enumerate
`config_schema`, so an operator cannot set the project root, task list or
gap-row cap once — every caller must put them in the model's request on every
probe. Two of the five are also actively dangerous as admin config: a configured
`op` would silently turn every call into `list` or `clear`, and a configured
`configs_json` would silently replace disk scanning with a stale inline blob on
every call. Neither is a sensible operator knob.

## Why it matters (vision link)

`VISION.md:12-15` makes `manifest.py + handler.py` the whole app contract: a
knob that exists only in the handler is not part of the advertised capability.
`VISION.md:24-25` says admin config is the zero-token tuning channel, so a cap
that can only be passed as a model param is paid per call instead of once by an
operator. `VISION.md:22-23` (human-drivable simulator) offers no way to set
these keys either.

## Suggested fix

App-shaped, one session:

1. In `apps/toolchain_probe/manifest.py` `config_schema`, add three entries
   matching the per-call params at `:17,:19,:22`:
   - `{"name": "working_dir", "type": "string", "label": "Working Dir", "description": "Path-guarded project root to scan (default agent working dir).", "required": False, "default": ""}`
   - `{"name": "tasks", "type": "string", "label": "Tasks", "description": "Comma list of tasks to discover: test,lint,typecheck,build.", "required": False, "default": "test,lint,typecheck,build"}`
   - `{"name": "max_unknown", "type": "integer", "label": "Max Unknown", "description": "Max unknown-task gap rows (1-10).", "required": False, "default": 4}`
2. In `apps/toolchain_probe/handler.py`, remove the two nonsensical config
   fallbacks: read `op` only from params at `:504`, and `configs_json` only from
   params at `:343` (keep the per-call params unchanged). Optionally fold the
   duplicate `working_dir` reads at `:341` and `:366` onto one resolved value.

Verify: `python3 scripts/app_audit.py dossier toolchain_probe` no longer shows
`undeclared_config`; the CLI config screen for `toolchain_probe` lists six
fields; an admin-config `tasks="test,lint"` with no per-call override returns a
two-task map; a leftover admin-config `op=clear` has no effect. Run
`python3 -m pytest tests/test_apps_toolchain_probe.py -q`.

## Builder notes
Batch-M2 (9964643, merged 860cbea): fix + regression test (tests/test_batch_m2_fixes.py, 22 pass); touched suites 74 + parity 46 pass, sim_observe green. Dangerous knobs (op/configs_json) kept undeclared by design; cfg.get fallbacks removed (params-only).


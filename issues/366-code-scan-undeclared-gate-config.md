# [P2] code_scan reads `fail_on` and `working_dir` from app config but exposes neither in `config_schema`

- Status: done
- Area: drift
- Found: 2026-11-26 by cognithor-app-audit-a
- App/core paths:
  - `apps/code_scan/manifest.py:80-89` — `config_schema` declares only `max_findings`, `max_files`, `max_chars`, `severity_floor`
  - `apps/code_scan/handler.py:152-156` — `_fail_set()` reads `cfg.get("fail_on")`; called at `:1024`
  - `apps/code_scan/handler.py:264`, `:392`, `:582` — each source loader reads `params.get("working_dir") or cfg.get("working_dir", ".")`
  - `cli_service/interactive.py:861-883` and `api_service/routers/apps_router.py:57-72` — `config_schema` is the list of fields the admin config UI/API actually offers

## Problem

The scanner flags `undeclared_config` (medium) on `code_scan`: two config keys are
read at runtime but cannot be set through the supported admin config surface.
The handler reads them from the app config dict:

```python
# apps/code_scan/handler.py:152-156
raw = params.get("fail_on", cfg.get("fail_on"))
...
# apps/code_scan/handler.py:264 (also :392, :582)
wd = str(params.get("working_dir") or cfg.get("working_dir", ".") or ".").strip() or "."
```

But `apps/code_scan/manifest.py:80-89` declares only four settings
(`max_findings`, `max_files`, `max_chars`, `severity_floor`). The CLI config flow
(`cli_service/interactive.py:883`) and `GET /apps/{id}/config/schema`
(`api_service/routers/apps_router.py:57-72`) both enumerate fields from
`config_schema`, so an operator cannot set `fail_on` or `working_dir` there —
the two knobs are dead from the admin's point of view. Every caller must instead
pass them as per-call params, which puts them in the model's request and in
context on every scan.

This is the same concrete defect already filed per-app for other handlers
(cf. open #365, which asks to expose `claim_audit`'s read-but-undeclared
`min_confidence`), but on a different app with different keys. Not already
filed for `code_scan`: #120/#131/#132/#141/#181/#193/#221 are shared-helper
requests; #177 is the path-jail escape; #349 is handler line count.

## Why it matters (vision link)

`VISION.md:12-15` makes `manifest.py + handler.py` the whole app contract: a knob
that exists only in the handler is not part of the advertised capability.
`VISION.md:24-25` says context is rebuilt every turn and every wasted token in
the agent-facing surface is paid on EVERY turn — admin config is the only
zero-token tuning channel, so a gate's fail threshold and scan base dir that
can only be passed as model params are paid per call instead of once by an
operator.

## Suggested fix

Add two entries to `apps/code_scan/manifest.py` `config_schema` (no handler or
core edit):

- `{"name": "fail_on", "type": "list", "label": "Fail On", "description": "Severities that force clean=false (per-mode default when omitted).", "required": False}` — matches the `fail_on` param at `manifest.py:43-44` and the read at `handler.py:153`.
- `{"name": "working_dir", "type": "string", "label": "Working Dir", "description": "Base dir for relative path/paths (default runner working_dir).", "required": False, "default": ""}` — matches the param at `manifest.py:32-33` and the reads at `handler.py:264/392/582`.

Verify: `python3 scripts/app_audit.py dossier code_scan` shows no
`undeclared_config` flag; the CLI config screen for `code_scan` lists both new
fields; a scan with admin-config `fail_on=["critical"]` and no per-call
`fail_on` still reports `clean=false` only for critical findings; relative
`paths` resolve under admin-config `working_dir`. Run `python3 -m pytest
tests/test_apps_code_scan.py`.

## Builder notes
Batch-M2 (9964643, merged 860cbea): fix + regression test (tests/test_batch_m2_fixes.py, 22 pass); touched suites 74 + parity 46 pass, sim_observe green.


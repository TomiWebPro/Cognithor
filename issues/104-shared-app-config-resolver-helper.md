# [P1] `_app_config_from` config-resolution logic copy-pasted across six apps; no shared `_lib` helper

- Status: done
- Area: leverage
- Found: 2026-11-17 by cognithor-audit (run #audit-2026-11-17)
- App/core paths:
  - `apps/code_grep/handler.py:67-78`, `apps/git/handler.py:45-56`, `apps/html_to_text/handler.py:37-48`
  - `apps/python_sandbox/handler.py:101-112`, `apps/source_notebook/handler.py:291-302`, `apps/text_diff/handler.py:34-45`
  - Inline guard variant: `stage_digest:377`, `cron_job:366`, `memory_search:210`, `feed_reader:356`, `notify:358`, `reminder:400`, `http_api:334`, `fetch_url:321`
  - `apps/_lib/` has no config helper; not requested in `proposals/_lib-requests.md` or #089

## Problem
Six apps define a verbatim-identical helper (only the app-id literal differs):

```python
def _app_config_from(params: dict, handler: Optional[AppHandler] = None) -> dict:
    cfg = params.get("_app_config")
    if isinstance(cfg, dict):
        return cfg
    if handler is not None:
        try:
            loaded = handler.ctx.get_app_config(params.get("agent_id", ""), _APP_ID)
            if isinstance(loaded, dict):
                return loaded
        except Exception:
            pass
    return {}
```

Eight more apps inline the same `_app_config` dict guard in `generate_interface`. Apps may not import each other (COORDINATION.md:5), so each copy is independent. #089 covers numeric/string *coercion* and `_update_tabs` snapshot plumbing; its proposed API does not include app-config resolution.

## Why it matters (vision link)
VISION.md:34 "Leverage: missing shared helpers in `apps/_lib/` that N apps reimplement." Six full copies plus eight inline guards is a textbook candidate.

## Suggested fix
Gate adds `apps/_lib/config.py::app_config_from(params, handler=None, app_id=None) -> dict` with the exact precedence/fallback above. Dev dept adopts in `git`, `python_sandbox`, `code_grep`, `text_diff`; net dept in `html_to_text`, `source_notebook`; other apps replace inline guards. Behavior must be identical (injected `_app_config` wins, then `ctx.get_app_config`, then `{}`). Observe one smoke per changed app that config-driven caps still apply. (Gate is sole editor of `apps/_lib`.)

## Builder notes

Shared-helper issue (`apps/_lib/config.py` is gate-owned, so no `_lib/` edit).
Implemented the locally-doable de-drift and filed the helper request (build/test):

- `apps/git/handler.py` — added `_APP_ID = "git"` and switched `_app_config_from`
  from the hardcoded `"git"` literal to `_APP_ID`, making it byte-identical to
  the canonical typed helper used by the other 37 apps.
- `apps/python_sandbox/handler.py` — same treatment: `_APP_ID = "python_sandbox"`
  + `_app_config_from` now resolves via `_APP_ID` instead of the literal.

Precedence/semantics are unchanged in both: injected dict `_app_config` wins,
then `ctx.get_app_config(agent_id, app_id)` when it returns a dict, then `{}`
on absence/exception. The audit's "six copies" has grown to 39; the two named
literal-using apps were the only true drift (the rest differ cosmetically but
are behaviourally equivalent). Full cross-app de-duplication awaits gate landing
the helper: filed `REQUEST: apps/_lib/config.py — app_config_from resolution
helper (issue #104)` in `proposals/_lib-requests.md` with the proposed API, all
39 copy sites, the five cosmetic variants, and a gate-acceptance note
(results/interface byte-identical). It complements (does not duplicate) #089,
#050, #056 and #072 requests. No core/`_lib`/README/BATCH-QUEUE/queue edits.

Verified: `python3 tests/sim_observe.py` exits 0 (`OBSERVE SESSION COMPLETE`);
`python3 -m pytest tests/test_apps_file_search.py -q` shows no new failures.

Commit: `fix: 104-shared-app-config-resolver-helper`

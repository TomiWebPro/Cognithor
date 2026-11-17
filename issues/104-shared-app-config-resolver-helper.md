# [P1] `_app_config_from` config-resolution logic copy-pasted across six apps; no shared `_lib` helper

- Status: open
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

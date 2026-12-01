# [P2] `get_action_summary()` passthrough + failure-line prologue copy-pasted across 24 apps — belongs in `apps/_lib/`

- Status: done
- Area: leverage
- Found: 2026-11-25 by cognithor-test-audit (run #audit-2026-11-25-issue-finder)
- App/core paths:
  - `core/app/app_manager.py:418` — default `AppHandler.get_action_summary()`; `core/agent/runner.py:802-810`, `sim_agent_service/simulator.py:635-644` — the hook is now live (issue #169 fix), so the overrides actually run.
  - Representative copies of the same prologue: `apps/api_diff/handler.py:714-718`, `apps/call_site_audit/handler.py:472`, `apps/change_impact/handler.py:705`, `apps/code_grep/handler.py:358`, `apps/code_outline/handler.py:513`, `apps/commit_message/handler.py:423`, `apps/edit_plan/handler.py:595`, `apps/flaky_detector/handler.py:486`, `apps/git/handler.py:385`, `apps/patch_sketch/handler.py:536`, `apps/python_sandbox/handler.py:447`, `apps/repo_map/handler.py:804`, `apps/test_selector/handler.py:430`, `apps/toolchain_probe/handler.py:738`.
  - 24 handlers contain the full passthrough + `<app> failed: {result.get('error','unknown error')}` pair; only the trailing success line is app-specific.

## Problem

Now that #169 made `get_action_summary()` live, the 72 app overrides share a boilerplate prologue that was copy-pasted instead of factored into `apps/_lib/`:

```python
# apps/api_diff/handler.py:714-718  (one of 24 byte-identical copies of the prologue)
def get_action_summary(self, params, result):
    if result.get("past_action_summary"):
        return result["past_action_summary"]
    if not result.get("success"):
        return f"api_diff failed: {result.get('error', 'unknown error')}"
    return (...app-specific success line...)
```

The first three lines (honour an app-supplied `past_action_summary`, then the standard failed line) are identical across 24 apps; only the success line varies. The duplication is already drifting in the wider family: some of the 48 handlers carrying the failure string use `or` instead of `.get`, and some reorder the success check, so the human-visible `__past_actions__` wording is inconsistent. This is repeated logic that belongs in a shared helper, not in each app.

## Why it matters (vision link)

VISION.md:34 — "missing shared helpers in `apps/_lib/` that N apps reimplement." COORDINATION hard rule 5 — apps import only `AppHandler` + `apps._lib.*`. Factoring the boilerplate into `apps/_lib/interface.py` keeps 24 overrides consistent and makes the next app's override a one-liner, all within extension-only growth (VISION.md:12-15).

## Suggested fix

1. Gate (sole editor of `apps/_lib/`) adds a helper to `apps/_lib/interface.py`, e.g. `action_summary(result, app_id, success_line) -> str`, that performs the `past_action_summary` passthrough and the standard `<app> failed: …` line, leaving the success template to the caller.
2. A builder run then migrates the 24 prologue copies to call it, keeping each app's exact success string so rendered summaries are unchanged. Do not touch `core/` — the hook is already live.
3. Verify by observation in `python -m cli_service.server -s`: for a success and a forced-failure execute on two migrated apps, confirm the rendered `__past_actions__` line is byte-identical before and after.

## Builder notes
Batch-D (ba76b81/31af3cf, merged 2a99367): parity fix + flipped baseline or new batch-d regression test; 194+45 targeted green, sim_observe green.

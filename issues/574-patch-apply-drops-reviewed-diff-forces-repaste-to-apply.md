# [P2] patch_apply drops the reviewed diff from its tab; applying requires re-pasting the whole diff

- Status: done
- Area: waste
- Found: 2026-11-27 by cognithor-app-audit-a (app-usefulness audit)
- App/core paths:
  - `apps/patch_apply/handler.py:444-450` — `_update_tabs` persists only `{"result": stored, "agent_id": ...}`
  - `apps/patch_apply/handler.py:260` — `diff = params.get("diff") or ""`: only the caller-supplied diff is read
  - `apps/patch_apply/handler.py:395-402` — interface shows only `Diff: N chars supplied`, never the diff text
  - `apps/patch_apply/handler.py:341,431` — confirm-gate error and empty-state hint say nothing about reusing the reviewed diff
  - `issues/415-file-watch-ignores-stored-baseline-forces-snapshot-repaste.md` — same anti-pattern, accepted fix shape

## Problem

`patch_apply` is dry-run by default, so a normal patch is a two-step flow: a
dry-run to confirm every hunk matches, then an apply with `confirm=true`. The
first execute persists its result into the labeled tab:

```python
# apps/patch_apply/handler.py:444-450
if tab_label:
    stored = {k: v for k, v in result.items() if not k.startswith("_")}
    result["_update_tabs"] = [{
        "app_id": _APP_ID,
        "tab_label": tab_label,
        "params": {"result": stored, "agent_id": params.get("agent_id", "")},
    }]
```

The `diff` is not part of `stored`, and the next execute reads the diff only
from the caller (`handler.py:260`), never from the tab. The result keys are
`success, dry_run, would_apply, changed, hunks_applied, hunks_failed,
failed_files, written, truncated, verify_hint, past_action_summary` — no diff
text anywhere. So the model must copy the entire reviewed diff out of its last
execute call (or out of the upstream `text_diff`/`git diff` result) and paste it
again in the apply call.

Measured on this checkout with the scanner tokenizer (`cl100k_base`), a valid
15-line single-file diff:

| Surface | Tokens |
|---|---:|
| Diff text itself | 95 |
| Apply call with re-pasted diff | 119 |
| Apply call if diff were stored in tab | 18 |
| Extra cost of the second paste | **+95** |

A multi-file diff from `text_diff`/`git diff` — the app's stated input — is
typically several hundred tokens, so the redundant second paste is the largest
token cost in this app's normal flow. Re-pasting also invites truncated or
altered diffs in small models, which silently change what gets written.

## Why it matters (vision link)

`VISION.md:17` — context is rebuilt every turn, so wasted tokens are paid on
every turn — and the tab-state principle at `VISION.md:3-5`: state should live
in tabs so the agent does not re-state it. `audits/README.md:13-14` names
"holds state the agent must re-paste every turn" as a core anti-pattern; #415
filed the same defect for `file_watch` and the builder accepted an app-shaped
stored-baseline fix. This is an agent-ergonomics/token defect. The path guard,
confirm gate and caps are correct and must not change.

## Suggested fix

App-shaped, inside `apps/patch_apply/handler.py` only; no core or `apps/_lib/`
edit, no new manifest params.

1. At handler.py:444-450, persist `working_dir` and the reviewed `diff`
   alongside the result in `_update_tabs` params, e.g.
   `{"result": stored, "agent_id": ..., "working_dir": params.get("working_dir",""),
   "diff": params.get("diff","")}`. Keep stripping `_`-prefixed keys. Cap the
   stored diff (e.g. 64k chars) so tab params stay bounded.
2. At handler.py:258-260, when `diff` is absent/blank and a labeled tab is open,
   fall back to the tab's stored diff via the existing
   `self.ctx.list_open_tabs(agent_id)` accessor (as in #415), scoped by both
   `agent_id` and tab label, skipping on any parse error. An explicitly
   supplied `diff` remains an override, so existing callers and
   `tests/test_apps_patch_apply.py` keep working.
3. Add `used_stored_diff: true` to the result for observability. Do **not** echo
   the diff text into `generate_interface()` or the execute result — the tab
   already shows `Diff: N chars supplied` at :402, and every added line there is
   paid every turn.
4. Optionally *replace* (not append) the one empty-state hint at :431 with a
   two-step example ending `{"confirm": true, "dry_run": false}` so the apply
   step is discoverable.
5. Verify by observation in `python -m cli_service.server -s`: open a labeled
   tab, dry-run a diff, then execute with only
   `{"confirm": true, "dry_run": false}` — confirm `written: True`,
   `used_stored_diff: True`, the correct `changed` rows, and no diff in the
   second call. Run `python3 -m pytest tests/test_apps_patch_apply.py -q`.

## Builder notes
Batch-M3 (6eaa14c/2c05abc, merged 41650d2): fix + test; test_batch_m3_waste 57 + touched suites + sim_observe green.

# [P2] api_diff echoes the full capped surface JSON twice in every execute result

- Status: done
- Area: waste
- Found: 2026-11-26 by cognithor-app-audit-b (relay node B)
- App/core paths:
  - `apps/api_diff/handler.py:598-599` — `surface_json` and `baseline_json` both assigned the same capped string
  - `apps/api_diff/handler.py:331-335` — `_surface_json` caps at `_MAX_SURFACE_JSON_CHARS = 12000` plus marker
  - `apps/api_diff/handler.py:702-711` — the tab already stores `baseline_json` separately
  - `apps/api_diff/manifest.py:28-45` — `surface_json` is a documented output; `baseline_json` is not

## Problem
`execute_api_diff` builds one capped JSON string and emits it under two keys on
every successful snapshot and diff:

```python
result = {
    ...
    "surface_json": surface_json,
    "baseline_json": surface_json,   # byte-identical duplicate
}
```

Measured on a 30-file / 120-symbol tree: each field is 12,018 chars
(`len(text)//4` = 3,004 tokens), and the whole execute result is 29,564 chars
(~7,391 tokens). Nearly 3,004 of those tokens are the undocumented
`baseline_json` copy. The app already persists the baseline in its own tab
(`handler.py:707`) and reloads it through `_baseline_from`
(`handler.py:517-530`), so no consumer reads the copy in the returned result;
`compact_for_past_action` drops it from past actions too. It is duplicated
context paid on every snapshot and every diff for nothing.

## Why it matters (vision link)
VISION.md:24-25 — "every wasted token in `generate_interface()` is paid on
EVERY turn. Bloat is the enemy." VISION.md:33 — "Waste: verbose interfaces,
untruncated listings, duplicate context." This is literally duplicate context:
the same 12 KB emitted twice in one tool result.

## Suggested fix
App-shaped, ~5 lines, no core/manifest edit. In `ApiDiffHandler.execute()`
(handler.py:692-712), keep copying `result["baseline_json"]` into
`_update_tabs.params` (needed by `_baseline_from`), then remove it from the
returned dict before returning, e.g.:

```python
baseline = result.get("baseline_json", "")
...  # build _update_tabs params with `baseline`
result.pop("baseline_json", None)
return result
```

Or equivalently build the tab params from a local and drop the key from the
shared `result` in `execute_api_diff`. Verify with a simulator snapshot+diff
smoke that the diff still finds a baseline (no `no baseline snapshot` error),
that the tab interface is unchanged, and that the execute result now carries
only one ~12 KB JSON field. Optional follow-up: gate the documented
`surface_json` behind an `include_surface_json=False` param to save the other
3,004 tokens for agents that never transplant state.

## Builder notes
Batch-M3 (6eaa14c/2c05abc, merged 41650d2): fix + test; test_batch_m3_waste 57 + touched suites + sim_observe green.

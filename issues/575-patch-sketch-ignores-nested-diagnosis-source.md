# [P2] patch_sketch ignores source nested in live `diagnose` output; the documented chain fails with "no source"

- Status: done
- Area: vision
- Found: 2026-11-27 by cognithor-app-audit-b (app-usefulness audit)
- App/core paths:
  - `apps/patch_sketch/handler.py:136-137` — only `data.get("source")` (top level) becomes `diag_source`
  - `apps/patch_sketch/handler.py:177-195` — no inline source left, so `_acquire_source` demands a `path`
  - `apps/patch_sketch/handler.py:333-344` — the "no diagnosis" branch only fires when nothing looks like a diagnosis
  - `apps/patch_sketch/manifest.py:16` — documents a `bug_repro`/`traceback_explain` result as `diagnosis_json`
  - `apps/diagnose/handler.py:381-383,387-388` — the surviving diagnosis app puts source in `focus.source` and `frames[].source`, not at top level
  - `issues/261-dangling-app-ids-in-handoffs.md` — already covers the dead `bug_repro` *handoff* at `apps/patch_sketch/handler.py:336-341`; this issue is the input-side shape mismatch and is not a duplicate

## Problem

The only live diagnosis producer, `diagnose`, emits source nested in a focus
dict and in frames. `patch_sketch`'s decoder reads source only from the top
level of `diagnosis_json`, so following the empty tab's instruction
(`{"op":"build","diagnosis_json": <diagnosis result>, "source": "..."}`) with
the *surviving* app's result fails:

```python
# apps/patch_sketch/handler.py:136-137
if isinstance(data.get("source"), str):
    diag_source = data["source"]          # focus.source / frames[-1].source ignored

# apps/diagnose/handler.py:381-382
focus = {"file": fp, "line": focus_frame["line"], "func": focus_frame["func"],
         "source": focus_frame.get("source", "")}
```

Observed on this checkout (direct handler call, `diagnose`-shaped object with
`focus.source` and `frames[0].source`, 12-line source, `cl100k_base`):

| Call | Result |
|---|---|
| `execute({"diagnosis_json": diag})` | `success=False`, error `no source: pass inline 'source' or a path-guarded 'path'`; 126-token failed result |
| `execute({"diagnosis_json": diag, "source": src})` | `success=True`, `focus=src/foo.py:12`, `function=bar`; 364-token result |

The source already present in the diagnosis is 60 tokens here (up to the
8,000-char diag cap in real logs). The agent must re-paste it into a second
param, and a small model that follows the tab example literally gets a failed
turn instead of a sketch. The old producers named in the manifest and empty
tab (`bug_repro`, `traceback_explain`) no longer exist; the consolidated
replacement's shape was never accommodated.

## Why it matters (vision link)

`VISION.md:20-22` — apps are composed into coding loops; the
diagnose → patch_sketch → patch_apply chain is one of the named loops
(`audits/PLAN.md:100-102`). `VISION.md:23-24` — a human rehearsing in
`python -m cli_service.server -s` must be able to pass one app's result to the
next; here the documented handoff errors. `VISION.md:17,33` — the re-pasted
source and the failed result are tokens paid for data the caller already
sent. The fix is app-shaped and changes no caps, guard or interface text.

## Suggested fix

1. In `apps/patch_sketch/handler.py:130-146`, after decoding `data`, when
   `diag_source` is still empty, take `data["focus"]["source"]` when `focus`
   is a dict, else `data["frames"][-1]["source"]` when `frames` is a non-empty
   list of dicts. Only accept `str` values; leave `params["source"]` as the
   explicit override (`_acquire_source:181-184`).
2. Keep the existing `truncate_text` cap, path guard and focus-line checks
   unchanged; do not add a manifest param or interface prose.
3. Verify: pass a real `diagnose` result as `diagnosis_json` with no separate
   `source` and confirm `success=True`, correct `focus`/`function`, and a
   non-empty `sketch` in the simulator; run
   `python3 -m pytest tests/test_apps_patch_sketch.py -q`.

## Builder notes
Batch-M4 (0ed9d1d/7fbe08a/53b681b, merged cfe8b77): fix + new _fix regression test; 59 targeted green, sim_observe green.

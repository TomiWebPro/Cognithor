# [P2] stage_digest tab `Handoff:` line is truncated invalid JSON, paid every turn

- Status: done
- Area: waste
- Found: 2026-11-27 by cognithor-app-audit-a (app-usefulness audit)
- App/core paths:
  - `apps/stage_digest/handler.py:288-289` — `lines.append(f"  Handoff: {_clean_str(res.get('handoff_json'), 600)}")` caps the handoff into the tab
  - `apps/stage_digest/handler.py:230-233` — full `handoff_json` is capped at 6000 chars with `truncate_text`, which appends a marker mid-JSON
  - `apps/stage_digest/handler.py:324-329` — the whole result is written into tab params, so the line re-renders on every context rebuild
  - `apps/_lib/output.py:7-16` — `truncate_text` appends ` (N more chars)` even with `marker=""`, so the capped output is never valid JSON
  - Contrast: `issues/261` tracks this app's dead `source_notebook` recipe id; `issues/382`, `issues/405`, `issues/407` cover other apps' truncated `Next:` JSON. No issue covers `stage_digest`'s `Handoff:` line or `handoff_json`.

## Problem
After execute, the tab renders a ready-to-paste handoff as one line, capped at
600 chars:

```python
# apps/stage_digest/handler.py:288-289
if res.get("handoff_json"):
    lines.append(f"  Handoff: {_clean_str(res.get('handoff_json'), 600)}")
```

At the default `max_tabs=15`, the handoff is 3681 chars, so the tab shows a
629-char / 194-token fragment ending mid-object:

```
  Handoff: [{"app_id":"app_00","tab_label":"label0","key_result":{"success":true,...,"past_action_summary":"step 0"}},...,{"app_id":"app_09","tab_label":"label9","key_result":{"success":true,"status":"ok","match_count":7,"returned_count":7,"path":"/home..." (more chars)
```

`json.loads()` on that payload raises `JSONDecodeError`. The same defect hits
the execute result at larger sizes: with 15 tabs carrying long summaries,
`handoff_json` is cut at the 6000-char cap (1480 tok) and is likewise invalid.

Measured on this checkout with `cl100k_base` and real handler renders (direct
renders omit the ~5-tok scanner-boot `close_tab` affordance):

| Scenario | Post-execute tab | `Handoff:` line | Result `handoff_json` | Delta/turn if line removed |
|---|---:|---:|---:|---:|
| 2 tabs (test case) | 152 tok | 56 tok, valid JSON | 53 tok, valid | -56 |
| 15 tabs (default cap) | 696 tok | 194 tok, **invalid JSON** | 1142 tok, valid | **-194** |
| 15 tabs, long summaries | ~666 tok | 161 tok, **invalid JSON** | 1480 tok, **invalid JSON** | -161 |

The full, valid handoff is already available and paid once in
`execute_result.handoff_json`; only the tab copy is broken and recurring, and
the result copy breaks when its own cap is hit.

## Why it matters (vision link)
`VISION.md:24-25` — every token in `generate_interface()` is paid on EVERY turn;
the broken line costs 194 tok/turn at the default tab cap. `VISION.md:22-23` — a
human stepping into the agent's shoes cannot paste a truncated JSON fragment
from the tab, and the execute result is where the valid handoff belongs. This is
an app-local rendering/serialization defect; no core or `_lib/` change is needed.

## Suggested fix
One session, app-shaped:

1. In `apps/stage_digest/handler.py:288-289`, stop emitting
   `_clean_str(res.get('handoff_json'), 600)`. Render a short pointer instead,
   e.g. `Handoff: full key-result JSON in execute_result.handoff_json`, so the
   tab stays compact and contains no unparseable fragment.
2. In `apps/stage_digest/handler.py:217-233`, build `handoff_json` so it fits
   under `max_chars` by dropping trailing handoff items (and setting the
   existing `truncated` flag) rather than slicing the serialized string. The
   returned field must always parse with `json.loads()`.
3. Do **not** change the digest rows, the present/missing logic, `recipe`,
   `config_schema`, caps, error strings or the empty-tab hint — those are
   correct and the digest is the tab's purpose.
4. Verify in `python -m cli_service.server -s`: open the app, execute over 15
   populated tabs, confirm the rebuilt tab is ~500 tok with no `Handoff:`
   fragment and `json.loads(execute_result.handoff_json)` succeeds; repeat with
   long summaries so the 6000-char cap is hit. Run
   `python3 -m pytest tests/test_apps_stage_digest.py -q`.

## Builder notes
Batch-M3 (6eaa14c/2c05abc, merged 41650d2): fix + test; test_batch_m3_waste 57 + touched suites + sim_observe green.

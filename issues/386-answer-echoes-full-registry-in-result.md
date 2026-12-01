# [P2] answer echoes the full registry into every execute result despite an authoritative tab

- Status: done
- Area: waste
- Found: 2026-11-26 by cognithor-app-audit-b (relay node B)
- App/core paths:
  - `apps/answer/handler.py:517-536` — `_result_base` emits ~22 top-level keys, including every derived artifact
  - `apps/answer/handler.py:873-881` — the same registry is already written into the labeled tab's `params.answer_state`
  - `apps/answer/handler.py:814-838` / `:851-867` — tab state is read back (issue #196/#115), so the tab is authoritative

## Problem
Every execute result re-prints the derived registry, even for a labeled tab
whose params already hold the identical `answer_state` and whose interface
already renders it. Measured with `cl100k_base` (the scanner's encoder,
`scripts/app_audit.py:80-85`) on a real 3-verdict / 2-section / 3-goal flow:

| Stage | Result | Derived state echo inside it |
|---|---:|---:|
| seed | 314 tok | ~200 tok |
| outline | 530 tok | ~390 tok |
| draft | 628 tok | ~500 tok |
| review | **929 tok** | **~726 tok (78%)** |

The review result's breakdown is `fix` 170, `outline` 118, `claims` 89, `draft`
84, `sources` 77, `sections` 70, `issues` 70, `gaps` 27, `goals` 12,
`uncovered` 9 tok. A control-only result (`success`/`stage`/`title`/`ready`/
`truncated`/`summary`/`past_action_summary`) is 67 tok. All of these artifacts are
rendered by `generate_answer_interface` (`:726-780`) from the same `answer_state`
that `_update_tabs` just persisted, so the returned copy has no consumer that the
tab does not already serve. A single seed→outline→draft→review pipeline pays the
duplication four times (~1,900 tok). This is the same miss as open #367
(`api_diff`), #376 (`recipe_book`), #378 (`repo_map`) and #380 (`run_control`).

## Why it matters (vision link)
`VISION.md:3-4` / `agent.md:21`: "State is tabs, not transcript … render live
state in `generate_interface()`." `audits/PLAN.md` Phase 1 #1 defines the rule:
`result.pop(<state key>)` when `tab_label` is set, keep it for tab-less/offline
calls. That pass fixed `diagnose`, `research_loop` and `change_brief`; the four
issues above are the same miss on other apps, and `answer` is another. This is
measured per-execute waste (~726 tok at review), not a style nit.

## Suggested fix
In `AnswerHandler.execute` (`apps/answer/handler.py:845-882`), after
`execute_answer` returns at `:869`, capture `tab_label` as it already does and,
only when `tab_label` is set, pop the derived keys that `_result_base` (`:517-536`)
emits and that the tab already carries:

```python
if tab_label:
    for k in ("fix", "outline", "claims", "draft", "sources", "sections",
              "issues", "gaps", "goals", "uncovered"):
        result.pop(k, None)
```

Keep `_update_tabs.params.answer_state = new_state` at `:873-881` unchanged so
the tab stays authoritative and human-visible, and keep every field for tab-less
/ offline callers. Retain the control keys (`success`, `stage`, `title`, `ready`,
`truncated`), `summary`, `dangling_citations`, `unsupported` where still useful,
and `past_action_summary`. Expected: -200..-726 tok per execute (929 → ~200 at
review); no interface, manifest or core change. Verify by driving seed→review on
an open labeled tab (result has no `fix`/`outline`/`claims`/…, tab params still
do) and by a tab-less execute (fields still present). Run
`python3 -m pytest tests/test_apps_answer.py -q`.

## Builder notes
pop 10 derived registry keys from labeled-tab result. batch-e1 65668e6.

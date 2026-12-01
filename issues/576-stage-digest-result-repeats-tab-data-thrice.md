# [P2] stage_digest execute result repeats the same tab data three times

- Status: done
- Area: waste
- Found: 2026-11-27 by cognithor-audit (run #cognithor-app-audit-b)
- App/core paths: apps/stage_digest/handler.py:190-195, 202-215, 217-233, 237-253, 322-329

## Problem
`execute_stage_digest` renders the exact same set of tab rows three separate
ways into every result: `tabs` (out_rows built at handler.py:190-195), `digest`
(the tab-readable text built from those same rows at handler.py:202-215), and
`handoff_json` (the key-result JSON built from the same rows at handler.py:217-233).
All three are returned at handler.py:237-253 and, when a `tab_label` is present,
the whole result is copied into that tab's params at handler.py:322-329.

Measured with cl100k_base over 15 rich tabs at the default caps (`max_tabs=15`,
`max_chars=6000`):

- execute result total: 3619 tok (12601 chars)
  - `tabs` rows: 1199 tok
  - `digest`: 1032 tok
  - `handoff_json`: 1238 tok
  - `past_action_summary`: 11 tok
- => ~3469 of 3619 tok (96%) is three renderings of one data set.
- 2-tab smoke case: 604 tok total (163 + 175 + 168 in those three fields).

Each field is capped independently at `max_chars` (handler.py:215, 230-233), so
raising the cap multiplies all three copies at once. The result is persisted
into the command result / past actions and re-read by the agent, so a 5-step
workflow pays this several times.

## Why it matters (vision link)
VISION.md:24-25 — context is rebuilt every turn, so wasted tokens are paid
repeatedly; VISION.md:33 lists "duplicate context" as a first-class waste.
The app's own description promises "one compact digest" but emits three.

## Suggested fix
App-shaped, no core change. In `StageDigestHandler.execute` (handler.py:310-330),
when a tab label is present (the tab is authoritative), drop `tabs` from the
returned result — and consider dropping `handoff_json` too, since the tab already
renders both a digest preview and a 600-char handoff preview at
handler.py:278-289. Keep the full three-field shape for tab-less/offline callers
so the pure `tabs` path and `tests/test_apps_stage_digest.py:60-91` are unchanged
(that test executes without a tab label). Separately, remove the duplicate
`Recipe:` line: `request_lines` (handler.py:265) and `success_lines`
(handler.py:273) both emit it, costing 8 tok/turn while the tab is open.
Verify one smoke per path via `python main.py -s` and the existing test.

## Builder notes
drop tabs+handoff_json from labeled result; removed duplicate Recipe: line. batch-e1 65668e6.
(leave empty; builder fills in what it did + commit)

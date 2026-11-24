# [P2] `__past_actions__` re-renders a ~230-char static help block every turn (duplicated in two files)

- Status: done
- Area: waste
- Found: 2026-11-18 by cognithor-audit (run #audit-2026-11-18-v2)
- App/core paths:
  - `core/past_action/past_actions.py:176-183` (`generate_tab_interface`, emitted whenever there are actions)
  - `core/past_action/handler.py:28-38` (empty-state fallback repeats the same sentences)

## Problem
The always-on `__past_actions__` system tab re-emits the same two/three explanatory lines on every context rebuild:

```python
# core/past_action/past_actions.py:179-182
lines.append(f"  Your past actions will be truncated after {max_count} interactions and will be moved out of the window.")
lines.append("  You will no longer be able to see or know that action.")
if agent_can_change:
    lines.append('  To change: {"command": "config", "max_past_actions": <number>}')
```

The same two sentences are repeated verbatim in `core/past_action/handler.py:33-37`. `__past_actions__` is a persistent system tab with no hide flag, so it is present for every agent on every turn; ~230 chars ≈ 58 tokens (plus the `config` hint) are paid every turn, and the block is maintained in two files.

Not already filed: #043 compacted static help only in `TimeHandler`/`DiaryHandler`; #140 compacted only the `__notes__` `NotesCommandHandler`; #093 targets the repeated per-action *lines* (`past_actions.py:188-225`), not this header; #103 targets the duplicated `agent_info` JSON banner. None names the past-actions static help header.

## Why it matters (vision link)
VISION.md: "every wasted token in `generate_interface()` is paid on EVERY turn. Bloat is the enemy" and waste audit lens "verbose interfaces, duplicate context". This is a guaranteed per-turn cost across all agents.

## Suggested fix
Compact the header to a single short line (e.g. `  Window: last N actions` plus the existing `config` hint only when `agent_can_change`), keep the dynamic action lines and observable command form unchanged, and remove the duplicated wording from `core/past_action/handler.py` so both renderers share one compact form. Observe via `python main.py -s`: past actions remain visible/drivable and contribute visibly fewer repeated tokens each turn.

## Builder notes

Fixed on `build/test` (core-only P2 polish; no dept-owned app dirs, no
`apps/_lib/`, README/BATCH-QUEUE/queue edits). Both renderers now share one
source of truth: added module-level `past_actions_help_lines(max_count,
agent_can_change)` in `core/past_action/past_actions.py` and imported it in
`core/past_action/handler.py`. The two-sentence ~230-char explanation in both
files became a single `  Window: last N actions` line; the `config` command hint
is emitted only when `agent_can_change` as before. Dynamic action lines,
collapsing (#093), tab label, empty-state marker and all command JSON are
unchanged.

Observed both paths directly on a temp service stack: the populated tab now
renders `[Past Actions] / Status: Open / Window: last 15 actions / config hint /
YOU: hello world`, and the empty-state handler renders the same compact header
followed by `(no recent actions)` — no duplicated prose remains.

Verified: `python3 tests/sim_observe.py` exits 0; `python3 -m pytest
tests/test_apps_file_search.py -q` → 3 passed, no new failures.

Commit: `fix: 149-past-actions-tab-static-help-per-turn-p2`

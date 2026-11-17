# [P1] Persistent system tabs emit verbose static help every turn (per-turn context bloat)

- Status: open
- Area: waste
- Found: 2026-11-16 by cognithor-audit (run #manual)
- App/core paths:
  - `core/time/time_handler.py:27-77` (`generate_interface` always appends multi-line command usage/help blocks; extra explanatory lines when `ratio != 1.0`)
  - `core/diary/diary_handler.py:24-46` (`generate_interface` always appends long usage description and two command-help lines)
  - `core/app/app_manager.py:545-618` (`get_agent_context` rebuilds full context from all open tab `interface_text` every turn)
  - `core/app/app_manager.py:463-520` (`refresh_interface` regenerates and persists interface text for tabs)

## Problem
Persistent system tabs render static instructional text on every context rebuild, even when the dynamic state is unchanged:

- **Time tab** (`core/time/time_handler.py:27-77`): always includes recall/wait/alarm guidance and a `Commands:` block (4+ lines at ratio 1.0, 5+ lines plus extra clock explanation when simulated ratio differs). This repeats every turn for every agent with `show_time` enabled.
- **Diary tab** (`core/diary/diary_handler.py:24-46`): always includes a long descriptive paragraph ("Use diary to write about big accomplishments...") and static `To write today` / `To list past` command hints, in addition to today's entry content.

Because the harness rebuilds the agent's entire world from tab interfaces on each turn, these repeated instructions are paid on every turn and scale linearly with agent lifetime/turn count, crowding out higher-value dynamic state.

## Why it matters (vision link)
`VISION.md`: "context is rebuilt every turn, so **every wasted token in `generate_interface()` is paid on EVERY turn**. Bloat is the enemy." `agent.md`: "Lean and fast" and waste from verbose interfaces directly hurts small/local models and leaves less room for task-relevant tabs.

## Suggested fix
Reduce per-turn verbosity while preserving operability (inventive, one-session, app-shaped changes):
1. Compact static help in `TimeHandler.generate_interface` and `DiaryHandler.generate_interface` to minimal single-line command hints (or include full help only when essential, e.g. first render / explicit help affordance if already supported) while keeping dynamic state prominent (current time/ratio/alarms, today/date/entry).
2. Keep command forms correct and consistent with simulator/runner parsing (do not change protocol); ensure humans can still see how to operate the tab.
3. Optionally audit other always-on system tabs (notes/past-actions/context window/list apps) for similar static bloat and apply the same compact style if clearly safe.
4. Observe before/after in `python main.py -s` that system tabs remain usable but contribute fewer repeated tokens each turn.

## Builder notes
(leave empty; builder fills in what it did + commit)

# [P2] Tautological `Status: Open` line re-rendered by every tab on every turn

- Status: done
- Area: waste
- Found: 2026-11-25 by cognithor-test-audit (run #audit-2026-11-25-issue-finder)
- App/core paths:
  - Shared app helper: `apps/_lib/interface.py:16-17` (`status_open()` returns `"  Status: Open"`), injected unconditionally at `:44` (`build_interface`)
  - Core persistent system tabs: `core/time/time_handler.py:45,60`; `core/context_window/handler.py:25`; `core/diary/diary_handler.py:40`; `core/past_action/past_actions.py:196`; `core/past_action/handler.py:32`; `core/notes/notes_handler.py:215,238,248,269`; `core/app/app_manager.py:568` (no-handler fallback)
  - `core/app/app_manager.py:1090` (`_apply_context_budget` skips `__`-prefixed system tabs), `:1125-1126,1154-1157` (per-turn interface rebuild), `:1171-1196` (CW fixed-point re-render)
  - Contrast: `apps/run_control/handler.py:207` renders a *real* dynamic run status — that line is not tautological and must be kept

## Problem

A tab is included in `get_agent_context()` if and only if it is open, so the literal `"  Status: Open"` conveys no state and enables no command. It is emitted anyway by all six persistent system tabs and by every open app tab through the shared helper:

```python
# apps/_lib/interface.py:16-17
def status_open() -> str:
    return "  Status: Open"
# :44  lines = [app_header(app_id, tab_label), status_open(), ""]
```

```python
# core/time/time_handler.py:43-46
lines = [
    f"[Time]{label}",
    "  Status: Open",          # constant, always "Open"
    f"  Now: {time_str}",
    ...
]
```

Six persistent system tabs ~90 chars ≈ 23 tokens of pure overhead on every turn; under the unbounded-open-tab scenario (#259) every additional app tab pays it again. It also survives the only budget guardrail: `_apply_context_budget` (`app_manager.py:1090`) exempts `__`-prefixed/persistent tabs, and the CW fixed-point path (`app_manager.py:1171-1196`) regenerates it 3-4× per turn in renders that are later discarded.

Not already filed: #230 removed only the assembly-level `"\n  (persistent tab)"` tag from `_format_section` and its Builder notes show it left handler text untouched; #043/#045/#140/#149/#150 compacted *instructional prose* blocks and #149's Builder notes explicitly show `Status: Open` was **retained** in the post-fix shape; #050/#071 introduced/adopted the shared `status_open()` helper for consistency, preserving the line. No open issue targets this constant itself.

## Why it matters (vision link)

`VISION.md:24-25` — "context is rebuilt every turn, so **every wasted token in `generate_interface()` is paid on EVERY turn**. Bloat is the enemy." `VISION.md:33` names "verbose interfaces / duplicate context" as first-class waste. This is a pure constant paid unconditionally, on the hottest path, for every agent, every turn, with no informational value.

## Suggested fix

Two coordinated steps:

1. Apps (gate-owned `apps/_lib/` → file a `_lib` request per COORDINATION.md hard rule 2): change `status_open()` at `apps/_lib/interface.py:16-17` to return `""` and make `build_interface()` at `:44` filter empty lines. This propagates the saving to the ~60 app handlers using the helper in one place. As an interim app-local step, drop the `status_open()` entry from each handler's `lines` list.
2. Core (unavoidable for the frozen system tabs): delete the constant literal at the ten core sites listed above, including the fallback at `app_manager.py:568`. Leave `[tab N]` numbering, blank separators, dynamic content (time, alarms, note bodies, action lines, token counts) and compact `Commands:` hints byte-identical, and leave `apps/run_control/handler.py:207` dynamic status intact.

Observe via `python -m cli_service.server -s` that rebuilt contexts still list all tabs with correct indices and no status line; run `tests/sim_observe.py` and `tests/test_core_command_set_parity.py` and confirm saved/returned contexts no longer contain `Status: Open`.

## Builder notes
Batch-M3 (6eaa14c/2c05abc, merged 41650d2): fix + test; test_batch_m3_waste 57 + touched suites + sim_observe green.


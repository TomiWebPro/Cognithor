# [P1] Unbounded open-tab count defeats the global context budget (headers survive compaction)

- Status: done
- Area: waste
- Found: 2026-11-25 by cognithor-test-audit
- App/core paths:
  - `core/app/app_manager.py:621-710` — `open_app()` inserts a tab with no per-agent count cap; it is the single choke point for the model `open_app` command, simulator, and app-emitted `_open_tabs`.
  - `core/agent/runner.py:832-850` (`_do_open_app`), `core/app/app_manager.py:928-951` (`process_tab_operations` / `_open_tabs`), `sim_agent_service/simulator.py` open branch — none limit how many tabs an agent may open.
  - `core/app/app_manager.py:60-70` — `_compact_tab_section()` keeps the `[tab N] ...` header and only hides the body; `:1088-1105` (`_apply_context_budget`) can therefore never remove a header.
  - `core/app/app_manager.py:1152-1162` — one `[tab N]` header + blank separator is emitted per tab on every rebuild, before the budget is applied.
  - Contrast: #041 added the budget but only collapses bodies; #242 caps `tab_label` **length**; #200 caps the `__list_apps__` **catalog display**. None cap the **number** of open tabs.

## Problem

The #041 global context budget is satisfied by shrinking tab *bodies* only.
Every tab still contributes a `[tab N]` header plus a separator, and compaction
cannot drop them, so the assembled context has an O(N) floor in the number of
open tabs. Nothing caps that N: an agent can call `open_app` (or emit `_open_tabs`)
arbitrarily many times across turns, and once total header text exceeds the
budget the guardrail can no longer bring the context back under it.

Observed on current `main` (temp DBs, 1,200 `open_app` calls on `list_directory`,
then one `get_agent_context` rebuild):

```
OPEN_TABS=1200 context_chars=105806 tab_headers=1205 compacted=1200 budget=32000
```

All 1,200 bodies were compacted, yet the context is **105,806 chars — 3.3× the
32,000 budget** — purely from retained headers/separators. A smaller run (300
tabs, 31,977 chars) still fits, confirming the failure is specifically the
uncapped count crossing the header floor. The excess is re-paid on every turn
and written into the saved context.

## Why it matters (vision link)

VISION.md:24-25: "context is rebuilt every turn, so **every wasted token in
`generate_interface()` is paid on EVERY turn**. Bloat is the enemy." VISION.md:33
names "untruncated listings" and "duplicate context"; VISION.md:22-23 requires
the agent's world to stay human-observable via the simulator. A model-controlled
tab count that defeats the only global guardrail lets one runaway session crowd
that world out of every future prompt.

## Suggested fix

A core edit is unavoidable: `open_app` / `_apply_context_budget` are the shared
harness choke point (VISION.md:13 / COORDINATION.md rule 2 exception).

1. Enforce a per-agent cap on open (especially ephemeral) tabs at `open_app()`
   (`core/app/app_manager.py:621`), returning an observable error when exceeded.
   Because `open_app` is the single choke point, this keeps runner/simulator/
   `_open_tabs` behavior identical — verify both dispatch paths agree (agent.md
   Testing rule #3).
2. Complementarily, let `_apply_context_budget` drop whole low-priority tab
   *sections* (not just their bodies) behind a single `(+N tabs hidden — reopen
   to view)` marker once the header floor alone exceeds the budget, so the
   budget is never outright defeated. Keep tab ids/close tags of visible tabs
   intact and never mutate stored `interface_text`.
3. Verify by observation in `python -m cli_service.server -s`: open several
   hundred tabs and rebuild — the context must stay near the budget with a
   visible hidden-tabs marker, a human can still reopen a hidden tab, and a
   normal small session renders byte-for-byte unchanged.

## Builder notes
Batch-G (2fd2b86, merged 7fe86bc): fix + flipped/passing baseline or new regression test; targeted 74 passed + sim_observe green.

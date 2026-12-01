# [P1] `__context_window__` tab reports token usage excluding its own rendered text

- Status: done
- Area: vision
- Found: 2026-11-16 by cognithor-audit
- App/core paths:
  - `core/app/app_manager.py:528-575`

## Problem
When building agent context, `get_agent_context()` computes the context-window usage from all other tab sections and then appends the `__context_window__` tab afterward, so the reported `used_tokens` does not include the tokens consumed by the context-window tab itself.

Concrete flow in `core/app/app_manager.py`:
- Other tab sections are formatted into `sections` and joined as `context_without_cw` (`547-554`).
- Token count is computed as `used_tokens = _count_tokens(context_without_cw)` and written to the CW tab params, then the CW interface is regenerated and appended (`556-575`).
- The final returned context therefore contains the CW section, but its displayed `Tokens: ...` value was calculated before that section existed.

This makes the system's own observability tab systematically under-report usage (small but consistent bias), which is misleading when a human or agent relies on it to judge available budget.

## Why it matters (vision link)
VISION.md: "Every app human-drivable through the simulator (`python main.py -s`): a human must always be able to step into the agent's shoes" and "Lean and fast: context is rebuilt every turn..." with accurate, observable state. Area 5 (vision breaks): "anything unobservable via the simulator" / inaccurate system state presentation reduces trust in what the agent sees and in turn-budget decisions.

## Suggested fix
In one session, make the reported usage reflect the actual assembled context:
1. In `AppTabManager.get_agent_context()` (`core/app/app_manager.py`), compute an initial CW interface/value from `context_without_cw`, then recompute `used_tokens` including the finalized CW section (or iteratively adjust once) so the stored/displayed count matches the returned string.
2. Avoid extra bloat/work: perform at most one lightweight recalculation/refresh for the CW tab per context build (do not trigger full extra `refresh_interfaces()` passes).
3. Verify by observing in `python main.py -s` with `__context_window__` visible that `Tokens` changes appropriately when CW content is included and remains stable across repeated context renders without side effects.

## Builder notes
Fixed in `core/app/app_manager.py::get_agent_context` — core change unavoidable: the `__context_window__` tab is a core system tab and its assembly lives entirely in `AppTabManager`; no app dir is involved. The CW `used_tokens` was computed from `context_without_cw` before the CW section was appended, so the displayed figure excluded the CW tab's own ~26 tokens. Now the block: (1) renders the CW section for a candidate count via `_generate_interface` (no DB writes), (2) recounts the full context with that section included, (3) persists the finalized count via one `update_tab_params` + `refresh_interface`. At most one extra recalculation per build (issue constraint), no extra `refresh_interfaces()` passes; candidate render via the handler keeps stored/displayed/returned values consistent. Step 3 verified via direct `get_agent_context` (same contract as `python main.py -s`).

Did NOT work open P0s #088 (net-owned `apps/fetch_url`), #095 (fs-owned `apps/sqlite_query`), #097 (4 fs-owned apps) — their fixes live entirely in dept-owned app dirs, forbidden by the hard single-writer rule. Also skipped #015 (oldest P1) — `apps/_lib/` is gate-owned (SOLE editor). #017 is the oldest open issue within the fix dept's mandate (code outside dept-owned app dirs).

Observation (`python3 tests/sim_observe.py`): full session healthy — 10/10 manifests OK; list_directory, write/read roundtrip, terminal, file_watch snapshot+diff, edit_file replace, git status/log/commit, python_sandbox confirm-gate + blocked-import, text_diff inline/files/path-denied/truncation all succeed; garbage + unknown-command answered; no crash; `OBSERVE SESSION COMPLETE`. Focused observation: before fix CW displayed 512 tokens vs actual full-context 538 (26-token under-report); after fix displayed 538 = actual 538 (delta 0). Direct repeated `get_agent_context` builds: displayed == actual (delta 0) across 3 builds and stable; with notes/diary hidden 242/242. (The focused script's 2nd `context` *dispatch* grows past actions via separate issue #087 — stability was therefore checked with direct builds.)

Follow-up (2026-11-30, p0/green): the #157 optimization selected its cheap `len(text)//4` branch from the raw `_TIKTOKEN_ENCODING` global before any `_count_tokens()` call had initialized tiktoken. On a process whose first CW build ran before the first token count, the persisted value was therefore a character estimate (266) while the actual tiktoken count of the returned context was 327 — #017's guarantee failed again. `get_agent_context` now always uses `_count_tokens()` and iterates the self-referential count to a bounded fixed point (render with candidate n → count the full assembled context → repeat until stable, max 6 passes; no extra `refresh_interfaces()` passes). Verified with `tests/test_core_context_build_edges.py` under tiktoken 0.14.0: persisted == actual (stable across a fatter world).

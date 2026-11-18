# [P1] Simulator `list_diary` returns untruncated entry content (drift + bloat vs runner)

- Status: done
- Area: drift
- Found: 2026-11-17 by cognithor-audit (run #manual)
- App/core paths:
  - `sim_agent_service/simulator.py:716-735` (`_dispatch` `list_diary`: builds `data` with full `e.content` and emits/records it without per-entry truncation)
  - `core/agent/runner.py:296-308` (`_handle_commands_in_order` note/diary handling: truncates each diary entry `content` to 2000 chars before building `result`/past action)
  - `core/agent/runner.py:531-543` (`_handle_note_diary_commands`: same 2000-char per-entry truncation)
  - `core/past_action/past_actions.py` / rebuilt context (past actions and command results become observable state)

## Problem
For the same `{"command":"list_diary", ...}` request, production runner and simulator return different payload sizes:

Runner (both command-handling paths):
```python
content = e.content or ""
if len(content) > 2000:
    content = content[:2000] + "\n...[truncated]"
data.append({"date": e.date, "content": content, "created_at": e.created_at, "updated_at": e.updated_at})
result = {"entries": data}
# recorded as assistant past action (and subject to runner visibility behavior tracked separately)
```

Simulator:
```python
entries = diary_svc.list_entries(agent_id, date=date)
data = [
    {"date": e.date, "content": e.content, "created_at": e.created_at, "updated_at": e.updated_at}
    for e in entries
]
result = {"entries": data}
results.append({"type": "result", "command": "list_diary", "data": result})
# also json.dumps(result) into past action
```

The simulator can emit and persist arbitrarily large diary bodies in command results and past-action records, while the runner caps per-entry content.

## Why it matters (vision link)
`agent.md` Testing rules: "The simulator is the contract... a human must always be able to step into the agent's shoes — treat that as a P0 bug." Divergent payload shapes/sizes mean the same command is not equivalently observable across paths. `VISION.md` also states "context is rebuilt every turn, so **every wasted token in `generate_interface()` is paid on EVERY turn**. Bloat is the enemy." Unbounded diary content in simulator results/past actions amplifies per-turn context bloat and can distort observed sessions.

## Suggested fix
Align simulator `list_diary` output with runner's bounded, observable form in one session:
1. In `sim_agent_service/simulator.py` `list_diary` branch, truncate each entry `content` to the same limit/marker as runner (e.g. 2000 chars + `"\n...[truncated]"`) before constructing `data`/`result`, so both the emitted result and recorded past action use the capped payload.
2. Prefer reusing a shared helper from `apps/_lib/output.py` (or add one, e.g. `truncate_text(content, 2000, marker="\n...[truncated]")`) to keep diary/text truncation consistent across commands and avoid future drift.
3. Keep fields (`date`, `content`, `created_at`, `updated_at`) and command semantics unchanged; only bound content size.
4. Observe in `python main.py -s` that `list_diary` returns capped entries for large diary content and matches runner behavior/size expectations.

## Builder notes
Aligned simulator `list_diary` with the production runner in `sim_agent_service/simulator.py` (the `_dispatch` `list_diary` branch): each entry's `content` is now capped at 2000 chars with the runner's exact `"\n...[truncated]"` marker before the `data`/`result` payload is built, so both the emitted result and the recorded past action are bounded. Fields (`date`, `content`, `created_at`, `updated_at`) and command semantics are unchanged. No core change: the runner was already correct, and `apps/_lib/` is gate-owned (builder must not edit), so the shared-helper suggestion was left to the gate — the truncation is duplicated verbatim from `core/agent/runner.py` to guarantee identical behavior. No dept-owned app dirs touched.

Verified by reading `python3 tests/sim_observe.py` output (exit 0): `#048 list_diary retains full entry: chars=2015 has_first_line=True has_last_line=False diary_tab_lines=16` (was 4926 chars / last line present before) — 2015 = 2000 + 15-char marker, matching runner semantics; `[Diary]` tab stays compact (16 lines). `#063 simulator list_diary: result_payload=True entries_visible=True` and `#063 runner list_diary: ... entries_visible=True` confirm no regression in in-turn visibility. Residual: `[Diary]` tab hint still says "full content via list_diary" although list_diary is now capped; cosmetic pre-existing wording, not changed here.

Commit: `fix: #073 cap simulator list_diary entry content to match runner`

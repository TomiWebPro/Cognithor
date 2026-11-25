# [P1] `list_diary` injects an unbounded number of diary entries into every rebuilt context

- Status: done
- Area: waste
- Found: 2026-11-24 by cognithor-test-audit
- App/core paths:
  - `core/agent/runner.py:493-525` (`list_diary` command: caps per-entry `content` at 2000 chars but never caps the entry count; records the whole `result` as an assistant past action at `:512-516` and injects it into the turn at `:521-523`)
  - `sim_agent_service/simulator.py:849-879` (same unbounded loop + full result past action)
  - `core/diary/diary_service.py:95-110` (`list_entries` runs `SELECT * FROM agent_diary WHERE agent_id = ? [AND date = ?]` with **no `LIMIT`**)
  - `core/past_action/handler.py` / `__past_actions__` system tab (re-renders the recorded JSON on every turn)
  - `VISION.md:24-25` ("every wasted token in `generate_interface()` is paid on EVERY turn. Bloat is the enemy.")

## Problem

Both dispatch paths bound the *length of each diary entry* but not the *number of entries* returned by `list_diary`, then persist the entire result into `__past_actions__`:

```python
# core/agent/runner.py:495-507 (simulator.py:855-870 is identical)
entries = self.diary_svc.list_entries(agent_id, date=date)   # no LIMIT in diary_service.py
data = []
for e in entries:
    content = e.content or ""
    if len(content) > 2000:
        content = content[:2000] + "\n...[truncated]"        # per-entry cap only
    data.append({...})
result = {"entries": data}
...
self.past_actions_svc.record_action(agent_id, "assistant", _json.dumps(result), ...)
```

When `date` is omitted (the documented "list all" form), `DiaryService.list_entries` returns **every** diary row for the agent. A diary with N entries produces roughly `N × 2000` chars of injected result plus metadata; that full JSON is written as one `__past_actions__` row and is re-serialized into the rebuilt context on every following turn until it is trimmed out of the history window. A model can trigger this repeatedly in one session.

This is distinct from the already-fixed issues: #073 capped *per-entry content* (2000 chars), #048 capped the `__diary__` *system tab*, and #199 covers the *note/past-actions system tabs* themselves — none of them bound the `list_diary` **result count**, which is the missing cap here.

## Why it matters (vision link)

VISION.md:24-25: "context is rebuilt every turn, so **every wasted token in `generate_interface()` is paid on EVERY turn**. Bloat is the enemy." A single `list_diary` with no date can dominate every subsequent prompt, crowding out the live tab world the agent/human needs to observe (agent.md testing rules #1–#3). It also violates VISION.md:27's "Lean and fast" contract in the same way #200 (unbounded `__list_apps__` catalog) did.

## Suggested fix

Core + shared-service change is unavoidable here (the command lives in `AgentRunner`/`simulator`, the query in frozen `core/diary`), but keep it small and session-bounded:

1. Add a bounded helper to `DiaryService` (e.g. `list_entries(..., limit=None)`) that applies a `LIMIT ?` in SQL — newest entries first — instead of fetching all rows and slicing in Python. Cap the effective limit to a small fixed maximum (e.g. 20) for the `list_diary` command path.
2. In both `core/agent/runner.py:493-525` and `sim_agent_service/simulator.py:849-879`, pass that cap, return `total_count` + a `truncated` flag so the human/agent can see entries were omitted, and cap the serialized `result` JSON itself (e.g. via `apps._lib.output.truncate_text`) before recording it as a past action or injecting it into the response. Keep the existing 2000-char per-entry cap and the `[__diary__]` provenance label.
3. Verify by observation (agent.md rule #1): in `python -m cli_service.server -s`, seed >cap diary entries, run `{"command":"list_diary"}` and confirm the returned result/past action show only the newest `cap` entries with `truncated=true`, and that the next rebuilt context stays bounded. Keep the two dispatch paths byte-identical in shape (simulator is the contract).

## Builder notes

Fix-dept run on `build/test`: `git fetch origin && git merge origin/main` →
"Already up to date" (no conflict). All issues named in the run's candidate
list (015/023/030/046/051/053/056/059/061/065/086/090/096) were already
`done`, so the oldest open P1 waste/drift issue was picked instead. Did not
touch #239 (another run has uncommitted work on it in this worktree), any
dept-owned app dir, `apps/_lib/`, `README.md`, `BATCH-QUEUE.md` or `queues/`.

What changed:
- `core/diary/diary_service.py`: `list_entries(..., limit=None)` now applies
  `LIMIT ?` in SQL (newest rows first) when a bound is requested; callers that
  need full history keep the unchanged default. Added `count_entries()` and a
  single `list_diary_command_payload()` helper that caps entries at 20, keeps
  the existing #073 2000-char per-entry truncation, and returns
  `total_count` + `truncated` so omitted entries stay observable.
- `core/agent/runner.py` and `sim_agent_service/simulator.py`: both `list_diary`
  branches now call that one shared helper instead of duplicating the loop, so
  the emitted result, recorded past action and in-turn view cannot drift
  (simulator stays the contract).

Verification (observe, don't assert):
- Seeded 25 distinct-date diary rows; both paths observed
  `entries=20 total=25 truncated=True newest=entry-24 oldest=entry-05`,
  payloads byte-identical (`PARITY payload_equal=True`).
- `python3 tests/sim_observe.py` → EXIT 0; key lines read:
  `#048 list_diary retains full entry: chars=2015 ...`,
  `#063 simulator list_diary: result_payload=True entries_visible=True`,
  `#063 runner list_diary: in_response=True command_results=['list_diary']
  entries_visible=True result_only=True new_past_actions=1`,
  `OBSERVE SESSION COMPLETE` — no exceptions.
- `python3 -m pytest tests/test_apps_file_search.py -q` → 3 passed (baseline 3,
  no new failures). `test_core_parity_diary_edges.py` +
  `test_core_context_diary_tail_smoke.py` → 5 passed.

Code fix commit: `4e64b7c4c24a01751691d4a23da4f6f3a9db6c5c` —
`fix: 203-list-diary-unbounded-entry-count-context-bloat`.


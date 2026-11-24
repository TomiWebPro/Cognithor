# [P2] Simulator passes raw note/diary payload values where the runner coerces to `str`

- Status: done
- Area: drift
- Found: 2026-11-17 by cognithor-audit (run #audit-2026-11-17b)
- App/core paths:
  - `core/agent/runner.py:242-245,263-269,304-307` (`str(...)` coercion before service calls)
  - `sim_agent_service/simulator.py:576-579,599-611,683-684` (raw `item.get(...)` values)
  - `core/diary/diary_service.py:66-67` (`existing["content"] + "\n" + content` concatenation)

## Problem

Production `AgentRunner` coerces note/diary command payload values with `str(...)`
(and skips `write_diary` when `content` is absent); the simulator forwards the
raw JSON values. Two concrete divergences:

```python
# core/agent/runner.py:304-307
content = cmd_obj.get("content")
if content is not None:
    self.diary_svc.append_diary(agent_id, str(content), time_svc=self.time_svc)
# sim_agent_service/simulator.py:683-684
content = item.get("content", "")
result = diary_svc.append_diary(agent_id, content, time_svc=time_svc)
```

- A `write_diary` with a non-string `content` (e.g. `123`, a list, a dict)
  crashes the simulator once an entry exists that day:
  `core/diary/diary_service.py:67` does `existing["content"] + "\n" + content`
  -> `TypeError: can only concatenate str ...`, unguarded in `_dispatch`.
  The runner coerces to `str` and does not crash.
- A `write_diary` with no `content` appends an empty diary entry in the
  simulator, but is skipped entirely by the runner (`content is None`).
  Divergent observable state.

The same asymmetry exists for `create_note` (`simulator.py:576-579` vs
`runner.py:243-245`) and `edit_note` (`simulator.py:599-611` vs
`runner.py:264-269`), where non-string `title`/`content` reach SQLite-bound
params / tab labels uncast in the simulator.

Distinct from #029 (dropped optional params), #074 (result surfacing), #028
(`time_svc`), and #047 (`handler.execute` exceptions).

## Why it matters (vision link)

`agent.md:39-43` / VISION.md:32: the simulator must accept and produce the same
state as production. Divergent payload normalization lets the same command
create state in one path and crash or no-op in the other, so a human cannot
trust simulator observation of note/diary behavior.

## Suggested fix

In the simulator's `write_diary`/`create_note`/`edit_note` branches, apply the
same `str(...)` coercion and `None` handling the runner uses before calling the
services, so identical JSON yields identical state in both paths. Prefer moving
that normalization into the shared `core/agent/command_input.py` helpers (used
by #101/#111) and calling it from both. Observe one smoke in `python main.py -s`
that non-string/empty note and diary payloads behave the same as the runner.

## Builder notes

Fixed on `build/test`, commit `fix: 118-simulator-note-diary-param-coercion-drift`.

Sim-side-only fix (no core edit) in `sim_agent_service/simulator.py`, mirroring
`AgentRunner` exactly:

- `create_note`: `title`/`content` now `str(item.get(k, "") or "")` before the
  service call and tab-label creation.
- `edit_note`: `content=str(content)` passed to `update_note`; `title` is
  deliberately left raw on both paths (runner passes it raw too).
- `write_diary`: `content = item.get("content")`; when absent the simulator now
  skips the write (context-only refresh, no empty entry, no past action) as the
  runner does; otherwise `str(content)` is stored.

The suggested shared `core/agent/command_input.py` normalization was NOT added:
a symmetric core change is not needed for this parity fix and would widen the
diff. No `apps/_lib/` edit; no helper request (no shared app helper involved).

Observe evidence: the previously-xfailed #118 parity smokes now XPASS —
`test_core_parity.py` (4), `test_core_parity_note_diary_coercion_smoke.py` (7),
`test_core_parity_note_title_coercion_smoke.py` (2),
`test_core_parity_slash_note_diary_smoke.py` (2) = 14 XPASS; 0 failures. Remaining
xfails are #137 (`max_interactions`), a separate issue left untouched.
`python3 tests/sim_observe.py` exits 0; `python3 -m pytest
tests/test_apps_file_search.py -q` 3 passed (same as baseline).

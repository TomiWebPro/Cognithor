# [P2] Simulator passes raw note/diary payload values where the runner coerces to `str`

- Status: open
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
(leave empty; builder fills in what it did + commit)

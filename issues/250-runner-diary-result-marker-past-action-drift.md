# [P0] Production persists an internal `[write_diary result]` / `[list_diary result]` marker into an extra past-action row; the simulator records only the clean result

- Status: done
- Area: drift
- Found: 2026-11-25 by cognithor-test-audit
- App/core paths:
  - `core/agent/runner.py:501-502` and `:536-538` — injects `"[write_diary result] " + json` / `"[list_diary result] " + json` into the working `response`
  - `core/agent/runner.py:688-703` — the marker is removed only from a **local** `residual` for the `result_only` boolean; the returned `response` still contains it
  - `core/agent/runner.py:190-195` — `run()` records that returned `response` verbatim as a free-form assistant past action when `result_only` is False
  - `sim_agent_service/simulator.py:848-871` (`write_diary`) and `:872-902` (`list_diary`) — emit one clean `{"type":"result"}` payload and one structured `__diary__` assistant row, no marker
  - Contrast: open `issues/243-runner-json-array-batch-residual-drift.md:46` treats markers as "stripped at `:701-702`" for pure-result commands; done #063/#035 concern duplicate/empty rows, not marker contamination

## Problem

Both paths accept the same mixed prose + embedded diary command, but the
persisted `__past_actions__` tier — which is rebuilt into the prompt on every
turn — diverges. The runner injects an internal marker into the assistant text:

```python
# core/agent/runner.py:688-703
head = response[:brace_pos].rstrip()
replacement = head + ("\n" if head else "") + injected   # marker goes INTO response
response = (replacement + response[end:]).strip()
...
residual = response
for marker in injected_markers:
    residual = residual.replace(marker, "", 1)            # local copy only
result_only = bool(injected_markers) and not residual.strip()
return response, wait_seconds, visible_results, result_only
# run() at :190-195 then records `response` verbatim when result_only is False
```

Empirically reproduced on current `main` with the same input
`'Here is what I did. {"command":"write_diary","content":"MARKER-SEED"} done.'`
through `_dispatch` and through `AgentRunner._handle_commands_in_order` +
`run()`'s recording step (fresh temp DBs):

```
SIM past actions (assistant):
  '{"success": true, "date": "2026-11-25", "type": "diary", ...}'   [__diary__]

RUN past actions (assistant):
  '{"success": true, "date": "2026-11-25", "type": "diary", ...}'   [__diary__]
  summary='response' 'Here is what I did.
                      [write_diary result] {"success": true, "date": "2026-11-25", ...} done.'
```

The production agent's `__past_actions__` therefore holds a duplicate diary
result wrapped in an internal plumbing marker plus the raw prose, and the API's
returned `response` carries the marker too. A human rehearsing the identical
turn sees only the single clean structured row. `list_diary` (`runner.py:537`)
has the same shape. #243 is scoped to JSON-array `[,]` residue and explicitly
excludes pure-result commands where markers are stripped; it never notices
that the marker survives in the *recorded* response on mixed-prose turns.

## Why it matters (vision link)

agent.md:38-42 (binding): "`_dispatch` must always accept exactly what
production `AgentRunner` accepts … Any drift breaks a human's ability to step
into the agent's shoes — treat that as a P0 bug." VISION.md:32 names
simulator/production divergence directly; VISION.md:22-23 requires the human to
see the agent's world. `__past_actions__` is that authoritative world
(agent.md:20,24), so an internal marker persisted only in production is false
world state, paid again on every rebuild (VISION.md:24-25).

## Suggested fix

Core-local, unavoidable: the marker injection and the recording both live in
`AgentRunner`, which is the frozen dispatch contract itself.

1. Strip every `injected_markers` entry from the **returned** `response`, not
   only from `residual`: e.g. after the splice loop compute
   `cleaned = response; for m in injected_markers: cleaned = cleaned.replace(m, "", 1)`
   and return `cleaned` while computing `result_only` from it. The prose row
   then contains only what the assistant actually said.
2. Keep the structured `__diary__` past action and the in-turn
   `{"command": "write_diary"/"list_diary", "data": ...}` result payloads
   byte-for-byte unchanged (do not regress #063/#164/#204).
3. Apply to both `write_diary` (`:501`) and `list_diary` (`:537`).
4. Verify by observation: drive the same mixed prose + diary command through
   `python -m cli_service.server -s` and through `AgentRunner`, then read both
   rebuilt contexts and the API `response` — no `[write_diary result]` /
   `[list_diary result]` marker may appear anywhere, and the assistant row
   shapes must match.

## Builder notes

Fixed in `core/agent/runner.py` (`AgentRunner._handle_commands_in_order`). The
marker strip now runs on the value that is actually returned: the loop replaces
each entry of `injected_markers` in a `cleaned = response` copy and
`return cleaned, ...`; `result_only` is computed from the same cleaned text. The
structured `__diary__` past action and the in-turn `{"command": "write_diary"/
"list_diary", "data": ...}` payloads are unchanged (no regression to
#063/#164/#204).

Evidence: with `Here is what I did. {"command":"write_diary","content":
"MARKER-SEED"} done.` a full `AgentRunner.run()` turn now returns a response
with no `[write_diary result]` token and `__past_actions__` holds exactly one
clean `{"type": "diary"}` row (same key set as the simulator's row);
`list_diary` behaves identically. Previously both paths were reproduced
divergent through `tests/test_core_parity_diary_marker_past_action_smoke.py`
and `tests/test_core_diary_result_marker_baseline.py`, which now assert the
fixed outcome.

Regression test: `tests/test_core_parity_diary_marker_returned_fix.py`
(`pytest -q` 4 passed together with the two updated files).
Commit: `fix: 250 strip diary result markers from returned response` (this
commit; `git log --grep 'fix: 250'`).

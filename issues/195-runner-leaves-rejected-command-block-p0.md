# [P0] Runner leaves recognized-but-rejected command JSON in its response and duplicates it as a free-form past action; simulator consumes it

- Status: done
- Area: drift
- Found: 2026-11-24 by cognithor-test-audit
- App/core paths:
  - `core/agent/runner.py:323-329` (`config`), `:492-499` (`set_alarm`), `:377-436` (note/diary commands), `:608-618` (consumption gate), `:178-184` (free-form past-action recording)
  - `sim_agent_service/simulator.py:637-644`, `:725-726`, `:763-764`, `:784-785`, `:807-830` (same rejections emit one result and consume the block)
  - `tests/test_core_parity_rejected_command_block_smoke.py:74-101` (xfail smoke pinning this exact seam, added 2026-11-24; no issue file references it)

## Problem
For a command that is *recognized* but rejected because a required field is
missing, the runner emits an observable error via `_record_command_outcome`
but never sets `consumed = True`. The generic gate at `runner.py:608-618`
therefore leaves the raw JSON block in `response`:

```python
# core/agent/runner.py:323-329 — config without max_past_actions
if raw_max is None:
    self._record_command_outcome(
        agent_id, {"error": "max_past_actions required for config command"})
    i = end
    continue                      # consumed stays False -> block survives
...
# core/agent/runner.py:608-618
if consumed:
    response = (replacement + response[end:]).strip()
    i = brace_pos
    continue
i = end                           # rejected branch lands here, block untouched
```

`AgentRunner.run()` then records that leftover verbatim as an extra assistant
past action (`runner.py:178-184`):

```python
if response and response.strip() and not result_only:
    self.past_actions_svc.record_action(
        agent_id, "assistant", response, summary="response", ...)
```

The simulator handles the identical input differently — it appends one
`{"type":"error", ...}` result and consumes the submitted block
(`simulator.py:640`, `:726`, `:764`, `:785`), so no raw JSON is echoed and only
one compact past action is stored.

Affected rejections (from the xfail smoke): `config` without
`max_past_actions`, `set_alarm` without `time`, `edit_note` /
`delete_note` / `reset_note_lifetime` without required fields, and
`write_diary` without `content`.

Observed divergence for `{"command":"config"}`:
- Simulator: one clean error result; context/past actions consistent.
- Production: `response` still contains `{"command":"config"}` **and** an extra
  `HARNESS: {"command":"config"}` row is written beside the structured error,
  permanently consuming budget in every later rebuilt `__past_actions__` tab.

## Why it matters (vision link)
`agent.md` Testing rule 3 is binding: simulator `_dispatch` "must always
accept exactly what production `AgentRunner` accepts ... treat that as a P0
bug". VISION.md:22-23 requires every app be human-drivable through the
simulator; the extra past action is invisible to a human rehearsing there and
changes what the production agent sees on subsequent turns. This is the
structural consumption seam the parity smoke at
`tests/test_core_parity_rejected_command_block_smoke.py` already observes via
xfail — it has no issue file yet.

## Suggested fix
Make the rejection branches set `consumed = True` (or route all rejections
through one helper that both records the error and marks the block consumed)
so the raw JSON is stripped on both paths while the structured error outcome
is preserved. Do not change which errors are emitted or domain state.
Observe with `python -m pytest tests/test_core_parity_rejected_command_block_smoke.py`
(the xfail should flip to XPASS) plus `python3 tests/sim_observe.py` and a
manual rejected-command drive; confirm the rejected block appears once (as an
error outcome) and never as free-form assistant text. A shared
command-interpreter refactor would prevent the next such seam but is not
needed for this fix.

## Builder notes
Fixed on `build/test` (commit `fix: 195 consume rejected command blocks on runner path`). Added `AgentRunner._drop_command_block()` in `core/agent/runner.py` and routed every recognized-but-rejected branch through it: `config` (missing max_past_actions, out-of-range, not-allowed), `edit_note` / `reset_note_lifetime` / `delete_note` (missing required fields), `write_diary` (missing content), `set_alarm` (missing time), `acknowledge_alarm` (missing alarm_id) and `wait_until` (missing time). Each branch still records the same structured error outcome via `_record_command_outcome`; the helper mirrors the consumption gate's replacement so the raw JSON no longer survives in `response` and cannot be re-recorded as a free-form assistant past action. No error payloads or domain state changed.

Verified: `tests/test_core_parity_rejected_command_block_smoke.py` flips 6 xfail → XPASS (1 passed, 6 xpassed); `python3 tests/sim_observe.py` exit 0; `python3 -m pytest tests/test_core_command_set_parity.py tests/test_apps_file_search.py -q` 21 passed (no new failures); broader parity sweep 39 passed / 5 xfailed / 7 xpassed / 0 failed.


# [P2] Non-object element in a JSON-array batch: simulator records a structured error, runner persists the raw element as junk history

- Status: done
- Area: drift
- Found: 2026-11-27 by cognithor-audit (run #issue-finder-2026-11-27)
- App/core paths:
  - `sim_agent_service/simulator.py:478` (`items = parsed if isinstance(parsed, list) else [parsed]`), `:496` (`for item in items:`), `:499-506` (`if not isinstance(item, dict):` → user + assistant past-action pair carrying `{"error": "Each item must be a JSON object", "raw": ...}`)
  - `core/agent/runner.py:368` (brace-only scan — no whole-input array parse, no non-object guard), `:792` (splice leaves the element's text in `response`), `:800-803` (`residual` / `result_only`), `:206-212` (leftover recorded verbatim as an assistant past action)
  - Non-duplication: open #243 covers the `[,]` punctuation residue of *well-formed object* arrays. It never exercises a non-object element, never mentions `"Each item must be a JSON object"`, and does not address either the missing structured error pair or the persisted scalar text. A #243 fix that dispatches dict elements while skipping scalars would leave this divergence intact.

## Problem

The whole-input JSON-array wire form is advertised in the simulator help (`"batch": '[{...}, {...}]'`) and in `core/app/list_apps.py` hints. For a batch that contains a non-object element, the two paths disagree about what the agent/human sees:

Rehearsing `[{"command":"wait","duration":1}, 5]` in `_dispatch` parses the array once, dispatches the dict element, then hits the non-dict branch:

```python
# sim_agent_service/simulator.py:499-506
if not isinstance(item, dict):
    err = {"error": "Each item must be a JSON object", "raw": str(item)}
    if past_actions_svc:
        past_actions_svc.record_action(agent_id, "user", item_raw, time_svc=time_svc)
        past_actions_svc.record_action(agent_id, "assistant", json.dumps(err), time_svc=time_svc)
    continue
```

The element is consumed and produces a bounded `user`/`assistant` past-action pair whose assistant row is the explicit error object — visible in the rebuilt `__past_actions__` tab the human reads.

Production `AgentRunner._handle_commands_in_order` has no equivalent guard. It scans for `{`, consumes only the well-formed object, and splices it out while retaining the rest:

```python
# core/agent/runner.py:792
response = (replacement + response[end:]).strip()   # "[, 5]"
```

The brace scan then finds no further `{` and stops. `residual = "[, 5]"` (`:800`), `result_only` stays False (`:803`), and `run()` writes the literal `[, 5]` as a free-form assistant past action (`:206-212`) that is re-rendered into `__past_actions__` on every later turn. No error is surfaced in either the results or the saved past actions — the scalar is silently carried as if it were the agent's own prose. Small local models (the harness's target) can plausibly emit such a mixed batch, so this is reachable without any operator config.

## Why it matters (vision link)

`agent.md:38-42` Testing rule 3 is binding: `_dispatch` must accept exactly what production `AgentRunner` accepts, and both funnel through `AppTabManager.process_tab_operations`; drift is explicitly a P0-class break of the human-simulation loop. `VISION.md:32` names simulator/production divergence as a first-class audit lens, and `VISION.md:24-25` notes context is rebuilt every turn — so the spurious `[, 5]` line is paid on EVERY turn, while the rehearsal shows a clean, explained error instead. `VISION.md:22-23` requires a human to be able to step into the agent's shoes; here the two worlds teach different lessons about malformed input.

## Suggested fix

Core-local, one session — the simulator side is already correct; make the runner mirror it:

1. In `core/agent/runner.py:366-386`, detect the whole-input array wire form before the brace scan (`response.strip()` starts with `[` and `json.loads` yields a list) the way `_dispatch` does at `simulator.py:478`. Iterate the parsed elements through the same recognized-command path used for a single object.
2. For a non-object element, emit the same `{"error": "Each item must be a JSON object", "raw": <element>}` past-action pair as `simulator.py:499-506` and consume the element — do not leave its text in the residual response. Treat the whole array as consumed so no `[` / `,` / `]` residue survives (this also finishes #243).
3. Observe, don't assert: rehearse `[{"command":"wait","duration":1}, 5]` via `python -m cli_service.server -s` (and `tests/sim_observe.py`), read the full `__past_actions__` context on both paths, and confirm both show the explicit error pair with no `[, 5]` junk line; confirm a single command and a well-formed batch still behave identically. No wording snapshots.

## Builder notes
Batch-D (ba76b81/31af3cf, merged 2a99367): parity fix + flipped baseline or new batch-d regression test; 194+45 targeted green, sim_observe green.

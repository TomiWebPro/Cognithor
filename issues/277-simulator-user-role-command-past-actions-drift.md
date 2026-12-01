# [P1] Simulator records every command as a `YOU:` (user-role) past action; production records none — rehearsed history diverges

- Status: done
- Area: drift
- Found: 2026-11-25 by cognithor-test-audit (run #audit-2026-11-25-issue-finder)
- App/core paths:
  - `sim_agent_service/simulator.py:447`, `:457`, `:465-467`, `:491-494` — every submitted command is persisted as a `"user"` past action before its outcome (`record_action(agent_id, "user", raw/item_raw, ...)`), on the structured, embedded, nothing-matched and non-dict paths.
  - `core/agent/runner.py:191-196`, `:260-274` and the other 12 `record_action` sites (`:496, 527, 741, 759, 787, 821, 852, 864, 876, 886, 897, 906`) — all `"assistant"`; a repo-wide grep finds no production `"user"` `record_action` at all.
  - `core/agent/runner.py:150`, `:190-196` — the inbound user chat message goes only into the LLM prompt and is never recorded as a past action; only the leftover assistant response is.
  - `core/past_action/past_actions.py:208-212` — `role == "user"` renders as `YOU`, `"assistant"` as `HARNESS`.

## Problem

The two dispatch paths write different rows into `__past_actions__` for the exact same command. The simulator adds a user-role row per command; production adds no such row:

```python
# sim_agent_service/simulator.py:491-494
if past_actions_svc and not embedded_mode:
    past_actions_svc.record_action(
        agent_id, "user", item_raw, time_svc=time_svc,
    )
```

Rehearsing `{"command":"wait","duration":5}` therefore produces, on every later rebuild of `__past_actions__`:

```
YOU: {"command": "wait", "duration": 5}
HARNESS: {"status": "finished_waiting", "duration_seconds": 5.0}
```

After the identical assistant-emitted command, the production agent sees only:

```
HARNESS: {"status": "finished_waiting", "duration_seconds": 5.0}
```

The extra `YOU:` rows are not a harmless echo: `__past_actions__` is rebuilt into every subsequent prompt, and each user row consumes `max_past_actions` budget, so a rehearsing human loses older outcomes roughly twice as fast as the live agent. This is a shared-state side effect, not a simulator-only display affordance, and it diverges on every single command. Related filed issues #042, #253 and #164 all concern *assistant*-role rows and do not cover this user-role row.

## Why it matters (vision link)

agent.md Testing rule #3: "The simulator is the contract … any drift breaks a human's ability to step into the agent's shoes — treat that as a P0 bug." VISION.md:22-23: a human must always be able to step into the agent's shoes. An observed `__past_actions__` tab that has different rows and a different effective history length on the two paths is exactly that break.

## Suggested fix

Decide the contract, then make both paths match (simulator-side fix is app-shaped — no core edit needed if you keep production as the reference):

1. Preferred: stop persisting the `"user"`-role rows in `sim_agent_service/simulator.py` (`:447, :457, :465-467, :491-494`). If the human needs to see what they typed, return it as a simulator-only `results` entry (REPL output), not as a `__past_actions__` row, so rehearsed history is byte-identical to production. Leave the `"assistant"` outcome rows untouched.
2. Alternatively, if the user row is deemed part of the contract, add the equivalent `record_action(..., "user", ...)` to the runner — but that is a frozen-core edit and must be justified in the issue notes.

Verify by observation in `python -m cli_service.server -s`: run the same open/execute/wait/note sequence in the simulator and on a live agent and compare the rendered `__past_actions__` rows line-for-line.

## Builder notes
Batch-D (ba76b81/31af3cf, merged 2a99367): parity fix + flipped baseline or new batch-d regression test; 194+45 targeted green, sim_observe green.

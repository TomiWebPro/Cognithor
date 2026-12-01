# [P2] Simulator `open` records its past action without `app_id`; production tags it, changing labels and grouping

- Status: done
- Area: drift
- Found: 2026-11-25 by cognithor-test-audit (issue-finder)
- App/core paths:
  - `sim_agent_service/simulator.py:507-516` — `open` branch calls `record_action(...)` with no `app_id`
  - `core/agent/runner.py:844-860` — production open calls `record_action(..., app_id=app_id, ...)`
  - `core/past_action/past_actions.py:207-236` — renderer appends `[<app_id>]` to the role label and uses the whole rendered body as the collapse key
  - Contrast: done #164 (same provenance drift for `write_diary`/`list_diary`), open #250 (unrelated diary marker drift)

## Problem

Both paths persist the same JSON payload for an `open` command, but only
production sets the row-level `app_id` provenance:

```python
# sim_agent_service/simulator.py:511-515
if past_actions_svc:
    pa = {k: v for k, v in result.items() if k != "interface"}
    past_actions_svc.record_action(
        agent_id, "assistant", json.dumps(pa), time_svc=time_svc,
    )                                   # <-- no app_id
```

```python
# core/agent/runner.py:851-857
if self.past_actions_svc is not None:
    self.past_actions_svc.record_action(
        agent_id, "assistant",
        json.dumps({"tab_id": tab_id, "app_id": app_id, "status": "opened"}),
        app_id=app_id,                   # <-- trusted provenance on the row
        time_svc=self.time_svc,
    )
```

The JSON *content* matches (`result` is
`{"tab_id": ..., "app_id": ..., "status": "opened", "interface": ...}` and the
`interface` key is stripped). The row's `app_id` column does not, and the renderer
uses it twice:

```python
# core/past_action/past_actions.py:218-227, 228-232
if a.app_id:
    role_label = f"{role_label} [{a.app_id}]"
...
body = f"{role_label}: {display}"
if COLLAPSE_REPEATED_ACTIONS and rendered and rendered[-1][0] == body:
    ...                                  # collapse key includes the label
```

So after a human rehearses `{open: <app>}`, `__past_actions__` rebuilds as
`HARNESS: {"tab_id": ..., ...}`, while the identical production turn rebuilds as
`HARNESS [<app>]: {"tab_id": ..., ...}`. Consecutive opens also collapse into one
`(xN)` row in the simulator but stay separate per-app rows in production. The
human rehearses against a past-action world that never materializes in the agent's
actual rebuilt context — this is the exact class #164 fixed for diary commands,
left behind on the `open` path. `execute` and the handler-exception paths set
`app_id` on both sides; `open` is the outlier.

## Why it matters (vision link)

`agent.md:38-42` is binding: the simulator `_dispatch` must match production
`AgentRunner` and both must funnel through `AppTabManager.process_tab_operations`;
"Any drift breaks a human's ability to step into the agent's shoes — treat that
as a P0 bug." `VISION.md:32` names "Drift: simulator vs production `AgentRunner`
accepting different things" directly, and `VISION.md:22-23` requires the human to
see the agent's world. `__past_actions__` is that authoritative world
(`agent.md:20,24`), so a provenance label that differs by path is false world
state, and the extra/missing token is re-paid on every rebuild (`VISION.md:24-25`).

## Suggested fix

Frozen-core change is unavoidable here — the divergence sits in the two dispatch
contracts themselves, but it is a one-line alignment, not new app logic.

1. Add `app_id=<the opened app's id>` to the simulator's `open`
   `record_action(...)` call at `simulator.py:513-515`, mirroring
   `runner.py:851-857`. Keep the runner's `app_id` — it is the provenance #164
   deliberately preserved for diary commands.
2. Leave the JSON payload, the `interface` stripping, the `{"type":"result"}`
   shape and the context refresh untouched; do not change the error paths.
3. Verify by observation through `python -m cli_service.server -s` and
   `AgentRunner`: open the same app in both, then read the rebuilt
   `__past_actions__` with your own eyes and confirm identical
   `HARNESS [<app>]: ...` labels and identical `(xN)` collapse counts for repeated
   opens. `python3 tests/sim_observe.py` must still exit 0.

## Builder notes
Batch-D (ba76b81/31af3cf, merged 2a99367): parity fix + flipped baseline or new batch-d regression test; 194+45 targeted green, sim_observe green.


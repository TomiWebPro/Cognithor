# [P2] write_to_file failed writes produce no past-action summary

- Status: done
- Area: vision
- Found: 2026-11-27 by cognithor-app-audit-b (app-usefulness audit)
- App/core paths:
  - `apps/write_to_file/handler.py:185-188` — `get_action_summary()` has only
    a success branch and a `past_action_summary` passthrough; every other
    failure returns `None`.
  - `core/agent/runner.py:802-810`, `sim_agent_service/simulator.py:635-644` —
    the hook is live since #169, so the missing summary reaches both the
    agent's rebuilt `__past_actions__` and the human simulator.
  - Contrast: `apps/edit_file/handler.py:277-282` returns
    `Edit failed: <error>` for every failure.

## Problem
`WriteFileHandler.get_action_summary()` ends with
`return result.get("past_action_summary")`, but only the #231
service-path-denial result sets that key. Measured on the current handlers:

| Failure | `success` | `get_action_summary()` |
|---|---|---|
| Content over `max_file_bytes` | false | `None` |
| Path outside jail (`/etc/passwd`) | false | `None` |
| Target is a directory | false | `None` |
| `content` not a string | false | `None` |
| Service path (`cognithor.db`) | false | `write_to_file denied: …` |

So four of five failure modes leave no action summary. The error is still in
the same-turn execute result and the rebuilt tab, but the cross-turn
`__past_actions__` channel goes silent exactly when a write was refused — a
human rehearsing in `python -m cli_service.server -s` and the agent on the next
turn cannot see *why* no file appeared without re-reading the raw result.
This is distinct from open #279 (24 handlers that **already** have the
passthrough + `<app> failed:` prologue duplicate it and belong in `apps/_lib/`)
and from done #169 (which made the hook live): this handler has no failure
branch at all.

## Why it matters (vision link)
VISION.md:22-23 — "Every app human-drivable through the simulator … a human
must always be able to step into the agent's shoes"; VISION.md:35-36 — a vision
break is "anything a human can't observe via the simulator". A refused write
that vanishes from past actions is that break, and it also drifts from
`edit_file`'s uniform failure wording.

## Suggested fix
1. In `apps/write_to_file/handler.py:185-188`, add one failure branch after the
   success check:
   `return f"write_to_file failed: {result.get('error', 'unknown error')}"`.
   Keep the success line and the #231 `past_action_summary` passthrough
   unchanged; do not touch `core/` or `apps/_lib/`.
2. Observe via `python -m cli_service.server -s`: one over-cap write, one
   out-of-jail write and one success; confirm the rendered `__past_actions__`
   now contains a compact `write_to_file failed: …` line for both failures and
   the unchanged `Wrote N bytes to …` line for success.
3. Cost: ~10-15 tokens **per failed execute only**; 0 per-turn and no interface
   prose, so there is no steady-state context regression.

## Builder notes
Batch-M4 (0ed9d1d/7fbe08a/53b681b, merged cfe8b77): fix + new _fix regression test; 59 targeted green, sim_observe green.

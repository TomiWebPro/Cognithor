# [P2] Simulator plain-input observation returns the full rebuilt context twice (`context` + `combined_payload`)

- Status: done
- Area: waste
- Found: 2026-11-27 by cognithor-audit (run #audit-2026-11-27-issue-finder)
- App/core paths:
  - `sim_agent_service/simulator.py:318-326` — `_handle_input()` rebuilds the entire tab-world `ctx`, then assembles `combined = ctx + "\n\n" + content`
  - `sim_agent_service/simulator.py:337-343` — both `context` and `combined_payload` are returned in the same result dict
  - `sim_agent_service/simulator.py:538-542` — both keys are explicitly stripped out of the past-action record
  - Repo-wide `grep -rn combined_payload --include='*.py'` finds only those two sites (producer at `:341`, exclusion at `:540`); there is no consumer
  - Nearest already-filed issues: `issues/087-simulator-context-command-persists-full-context-in-past-actions-p1.md` (the `context` *command* persisting full context into past actions) and `issues/250-simulator-apps-observation-persists-full-catalog.md` (observation payloads persisted into one past-action row) — both target persistence, not duplication inside a single returned payload

## Problem

On every command-less/plain-input rehearsal step the simulator emits the complete ~2–24 KB rebuilt context twice in one JSON result:

```python
# sim_agent_service/simulator.py:326
combined = ctx + "\n\n" + content if ctx else content

# sim_agent_service/simulator.py:337-343
return {
    "status": "received",
    "input": parsed,
    "context": ctx,
    "combined_payload": combined,
    "hidden_tabs": hidden_tabs,
}
```

`combined_payload` has no reader anywhere in the repository. The only other reference deliberately deletes it from the past-action record, so the doubled text is neither persisted nor displayed by a distinct UI — it is pure duplicate output on the human-simulation path. Issue #087 removed full-context duplication from `__past_actions__` for the `context` command but left this parallel copy in the *returned* payload of a different command (`input`) untouched.

## Why it matters (vision link)

`VISION.md:24-25` — "context is rebuilt every turn, so **every wasted token in `generate_interface()` is paid on EVERY turn**. Bloat is the enemy." `VISION.md:33` names "duplicate context" as a first-class waste lens. `agent.md:29-33` requires testing by directly observing output; a payload that prints the same world twice obscures rather than clarifies that observation. `VISION.md:22-23` requires a human to be able to step into the agent's shoes with a truthful view.

## Suggested fix

Simulator-local, one session, no core/app/`_lib` edits:

1. Delete `combined_payload` from the dict at `simulator.py:337-343` (and its assembly at `:326`), keeping `context` as the single source of the rebuilt world. Remove the now-dead exclusion key in the past-action filter at `:540` only if it has no remaining purpose.
2. If a downstream consumer needs the combined view, emit it once under a single key rather than alongside the identical `context`; do not add a new field without a concrete consumer.
3. Observe, don't assert: run `python3 tests/sim_observe.py` and a plain-input step in `python -m cli_service.server -s`, read the full output, and confirm the context appears exactly once.

## Builder notes
Batch-D (ba76b81/31af3cf, merged 2a99367): parity fix + flipped baseline or new batch-d regression test; 194+45 targeted green, sim_observe green.


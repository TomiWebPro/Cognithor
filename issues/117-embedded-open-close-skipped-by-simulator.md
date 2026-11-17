# [P1] Embedded `open`/`close` command aliases accepted by runner are skipped by the simulator extractor

- Status: open
- Area: drift
- Found: 2026-11-17 by cognithor-audit (run #audit-2026-11-17b)
- App/core paths:
  - `sim_agent_service/simulator.py:292-296` (`_RECOGNIZED_EMBEDDED_COMMANDS`)
  - `sim_agent_service/simulator.py:311-315` (membership gate in `_extract_embedded_commands`)
  - `core/agent/runner.py:190-196` (runner `recognized` set includes `open`/`close`)
  - `core/agent/runner.py:403-407` (runner dispatch handles `("open_app","open")` / `("close_tab","close")`)

## Problem

The simulator's free-form/embedded command recognizer omits the `open` and `close`
aliases that the production runner accepts and dispatches:

```python
# sim_agent_service/simulator.py:292-296
_RECOGNIZED_EMBEDDED_COMMANDS = {
    ..., "execute", "run", "open_app", "close_tab",
}   # no "open" / "close"

# core/agent/runner.py:190-196
recognized = {..., "execute", "run", "open_app", "close_tab", "open", "close"}
# core/agent/runner.py:403-407
elif command in ("open_app", "open"): self._do_open_app(...)
elif command in ("close_tab", "close"): self._do_close_tab(...)
```

So an embedded command in the production wire format that uses the canonical
short form — e.g. free text containing `{"command":"open","app_id":"..."}` or
`{"command":"close","tab_id":"..."}` — is extracted and executed by
`AgentRunner`, but `_extract_embedded_commands` in the simulator drops it and
`_dispatch` falls back to "Nothing matched with the available command".
The simulator's own help text (`simulator.py:817-818`) documents `open`/`close`
as command names, so it advertises a form its embedded path then rejects.

This is a residual of #032 (its builder notes enumerate the set without
`open`/`close`) and is distinct from #060 (structured `open_app`/`close_tab`
command names) and #111 (shared input normalizers, not set membership).

## Why it matters (vision link)

VISION.md:32 flags simulator-vs-runner acceptance drift; `agent.md:39-43` makes
the simulator the contract ("a human must always be able to step into the
agent's shoes", `_dispatch` must accept exactly what `AgentRunner` accepts).
A human replaying the exact model text the runner executes cannot reproduce the
tab change in `python main.py -s`, breaking the human-simulation loop.

## Suggested fix

Add `"open"` and `"close"` to `_RECOGNIZED_EMBEDDED_COMMANDS` in the simulator
so its membership set matches the runner's `recognized` set exactly. Prefer
deriving both sets from one shared constant in `core/agent/command_input.py`
(also the home of the #111 normalizers) to prevent future drift. Verify by
observing in `tests/sim_observe.py` that embedded `open`/`close` commands open
and close tabs and surface context, matching the runner's visible outcome.

## Builder notes
(leave empty; builder fills in what it did + commit)

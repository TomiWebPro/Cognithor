# [P2] Unbounded REST-settable `agent.name` is re-paid in every production prompt but hidden from the simulator

- Status: done
- Area: vision
- Found: 2026-11-27 by cognithor-audit (run #audit-2026-11-27-issue-finder)
- App/core paths:
  - `core/agent/runner.py:157-159` — `agent_info = f"agent={agent.name} id={agent.agent_id}"` prepended to the model prompt on every `run()` turn, with no length bound
  - `agents_service/models.py:19` — `name: str = ""` (bare string, no max)
  - `api_service/routers/agents_router.py:207-209, 224-225, 262` — create/update accept any non-empty `name`; no length validation
  - `core/app/app_manager.py:80-91` — contrast: model-controlled `tab_label` is capped at 120 chars (#242) at both persist and render time
  - `sim_agent_service/simulator.py:1209-1214` — identity line appears only in the session-start panel; `:1240-1247` — every later `context` panel renders only `r["content"]`, which contains `ctx` but no `agent_info`
  - `issues/103-agent-info-json-per-turn-duplicate-context.md:33` — that fix's Builder notes explicitly left the surviving identity line uncapped and state the simulator block "is a human-facing display panel, not the model prompt"; neither the cap nor the visibility gap was filed

## Problem

`AgentRunner.run()` puts the agent's name into the prompt prefix on every single turn:

```python
# core/agent/runner.py:157-159
agent_info = f"agent={agent.name} id={agent.agent_id}"
context_text = agent_info + ("\n\n" + ctx if ctx else "")
```

`agent.name` is an unbounded `str` settable through `POST/PUT /agents` (the API checks only that it is non-empty), yet it is the one surviving field of the old session banner after #103 removed the duplicated fields. Every other model-controlled echo has a shared cap — `tab_label`, note/diary bodies, alarm messages, past-action lines — but this one was overlooked. A long name is therefore re-paid on every prompt rebuild, and any JWT holder can write one via REST.

The second half is the observability break: the simulator prints that identity line once at session start, but each subsequent `context` panel renders only the rebuilt tab context. A human rehearsing turns never sees the first prompt line the model actually receives, so the line cannot be checked by observation at all.

This is not a duplicate of #103 (done): that issue removed duplicate *fields* from the banner and deliberately kept a compact identity line; it did not bound the value or expose it on later simulator panels. It is also distinct from #319 (model-controlled `app_id` in a past-action role label) and #245 (`tab_label` in tab headers) — different field, different call site.

## Why it matters (vision link)

`VISION.md:24-25` — every wasted token in the rebuilt context is paid on EVERY turn; an uncapped, REST-writable name is an unbounded per-turn cost. `VISION.md:22-23` — "a human must always be able to step into the agent's shoes"; a prompt line the human never sees breaks that. `VISION.md:35-36` — "anything a human can't observe via the simulator" is a vision break. `agent.md:29-33` binds testing to direct observation, which is impossible for a hidden line.

## Suggested fix

A core edit is unavoidable — the defect lives in the prompt builder and the frozen API model, with no app-shaped equivalent (the extension-only rule in `VISION.md:10-15` has no app boundary here), so route this to the fix dept/gate rather than a dept builder:

1. Choose one bounded identity rule (e.g. 120 chars, matching `_MAX_TAB_LABEL_CHARS` at `app_manager.py:80`) and apply it at the REST write boundary (`agents_router.py:207-225, 262`) so oversized names never persist, and defensively at render time (`runner.py:157`) so already-stored names cannot bypass the cap.
2. Emit the same bounded identity line in every simulator `context` panel (or share one bounded builder between `runner.py` and the simulator) so the human sees exactly what the model sees on every turn.
3. Observe, don't assert: create an agent with an over-long name via the API, run one production-shaped turn and one simulator turn, and read both outputs to confirm identical capped identity text. Run `python3 tests/sim_observe.py` and read the full output.
4. Do not edit `issues/103`'s status or Builder notes — that work is done; this is a residual gap it created.

## Builder notes
Batch-M4 (0ed9d1d/7fbe08a/53b681b, merged cfe8b77): fix + new _fix regression test; 59 targeted green, sim_observe green.


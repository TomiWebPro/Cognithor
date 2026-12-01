# [P2] AgentRunner persists the full context twice per successful turn; the first write is always discarded

- Status: done
- Area: waste
- Found: 2026-11-25 by cognithor-test-audit (run #audit-2026-11-25-issue-finder)
- App/core paths:
  - `core/agent/runner.py:132-133` — unconditional first `save_agent_context(agent_id, ctx)` of the pre-LLM context
  - `core/agent/runner.py:206-212` — second `save_agent_context(agent_id, final_ctx)`; guard at `:207` is `self._last_commands_mutated or self.past_actions_svc is not None`
  - `core/agent/runner.py:123` and `:208` — the two `get_agent_context()` builds that feed the two saves
  - `agents_service/database.py:193-198` — `save_agent_context` writes the whole blob via `UPDATE agents SET last_context = ?, last_context_updated_at = ?`

## Problem

`AgentRunner.run()` persists the entire rebuilt context twice on essentially every successful turn:

```python
# core/agent/runner.py:132-133  (save #1 — pre-LLM snapshot)
if self.agent_mgr:
    self.agent_mgr.save_agent_context(agent_id, ctx)

... endpoint.chat(...) ... _handle_commands_in_order(...) ...

# core/agent/runner.py:206-212  (save #2 — post-command snapshot)
if (self.agent_mgr and
        (self._last_commands_mutated or self.past_actions_svc is not None)):
    final_ctx = self._build_agent_context(agent_id, agent, max_pa)
    ...
    self.agent_mgr.save_agent_context(agent_id, final_ctx)   # overwrites save #1
```

Production always constructs `AgentRunner` with a `past_actions_svc`, so the `:207` condition is true on **every** successful turn regardless of whether any command mutated state. Save #2 therefore always executes and overwrites save #1 before anything reads it. Each successful turn pays one extra full-context serialization plus one extra whole-blob SQLite `UPDATE` (tens of KB at the ~32,000-char budget, plus WAL write amplification) that is thrown away. The cost scales linearly with context size and grows as tabs/past-actions accumulate — on the same hot path the harness already rebuilds twice per turn (open #298). Nothing depends on the first write on the success path; the only paths that need a pre-command snapshot are the failure handler (`:216-225`) and a runner built without `past_actions_svc`.

This is distinct from open #085 and #082, which are about *which* snapshot is saved (accuracy/ordering of the stored context, e.g. including the alarm banner and reflecting mutations) — not that the pre-command snapshot is written and then discarded. Open #298 names the two context builds at `runner.py:123`/`:208` but scopes its waste to CW section joins in `app_manager.py`; it never mentions `save_agent_context` or the `agents.last_context` write. No existing issue reports the redundant first persist.

## Why it matters (vision link)

VISION.md:24-25 — "context is rebuilt every turn, so **every wasted token in `generate_interface()` is paid on EVERY turn**. Bloat is the enemy." VISION.md:33 — "Waste: … duplicate context." The avoided work here is per-turn persistence I/O rather than prompt tokens, but it is duplicate full-context work on the hottest path, paid twice every turn and scaling with context size.

## Suggested fix

Core-local; no app-shaped equivalent exists (the run loop lives in frozen `core/`), so this routes through fix/gate. Keep it behavior-neutral:

1. In `AgentRunner.run()`, skip save #1 (`:132-133`) in the normal production case where save #2 is guaranteed — i.e. when `self.agent_mgr and self.past_actions_svc is not None`. Emit save #1 only for the paths where no post-command save runs (runner without `past_actions_svc`). Preserve the exception/`finally` path so a failed run still records the delivered context.
2. Cleaner equivalent: remove both inline saves and call `save_agent_context` exactly once per turn — `final_ctx` on success (`:206-212`), pre-LLM `ctx` in the failure handler (`:216-225`). This keeps #082's "banner included" and #085's "final world saved" semantics intact.
3. Verify by observation (agent.md rule #1): drive a successful command turn and a chat-failure turn through `python -m cli_service.server -s` / `tests/sim_observe.py`, read the agent's `last_context`, and confirm it still equals the end-of-turn (banner-included, mutation-reflected) context. Only the duplicate write should disappear; the simulator path (`simulator.py:207`) writes once and is the reference shape.

## Builder notes
Batch-M3 (6eaa14c/2c05abc, merged 41650d2): fix + test; test_batch_m3_waste 57 + touched suites + sim_observe green.


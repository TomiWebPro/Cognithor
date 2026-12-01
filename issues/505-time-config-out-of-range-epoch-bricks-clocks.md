# [P1] `PUT /time/config` accepts out-of-range epochs — one request permanently bricks every agent clock

- Status: done
- Area: security
- Found: 2026-11-28 by cognithor-audit (issue-finder)
- App/core paths:
  - `api_service/routers/time_router.py:35-47` — `real_epoch` / `agent_epoch` are read raw from the JSON body; only `ratio` is coerced (`float(ratio)`). No field-level validation.
  - `core/time/time_service.py:92-97` — `set_config()` parses each epoch with bare `datetime.datetime.fromisoformat()` and **persists it immediately** (`_set_cfg`), with no range or timezone check. The only validation in the method is `ratio <= 0` at `:99-100`.
  - `core/time/time_service.py:112-115` — `now()` computes `_agent_epoch + timedelta(seconds=elapsed * ratio)`; an extreme epoch makes this raise `OverflowError: date value out of range`.
  - `core/time/time_service.py:70-77` — `_load_config()` reloads the poisoned row on every restart, so the damage is persistent.
  - Consumers that then fail every turn: `core/time/time_handler.py:31` (`__time__`, always-on tab), `core/diary/diary_handler.py:30` (`__diary__`, always-on tab), `core/agent/runner.py:135` (`collect_alarm_notification`), `core/time/scheduler.py:69` (`_tick`).
  - Contrast: open #303 covers only the `ratio` field (`inf` / `nan` / `1e300`); no filed issue names epoch validation, `fromisoformat` range checks, or the resulting `date value out of range`.

## Problem

`PUT /time/config` forwards model/operator-supplied epoch strings straight into `TimeService.set_config()`, which accepts any value `datetime.fromisoformat()` will parse — including year 0001 and year 9999 — and writes it to `time_config` before returning:

```python
# api_service/routers/time_router.py:43-47
cfg = time_svc.set_config(
    real_epoch=real_epoch,
    agent_epoch=agent_epoch,
    ratio=float(ratio) if ratio is not None else None,
)

# core/time/time_service.py:95-97
if agent_epoch is not None:
    self._agent_epoch = datetime.datetime.fromisoformat(agent_epoch)
    self._set_cfg("agent_epoch", self._agent_epoch.isoformat())
```

A single authenticated request sets an unreachable clock:

```json
{"agent_epoch": "9999-12-31T23:59:59+00:00"}
```

`fromisoformat()` accepts it, `_set_cfg` persists it, and every subsequent `TimeService.now()` raises before any agent can build a context. Verified locally with real `TimeService` objects: `set_config(agent_epoch="9999-12-31T23:59:59+00:00")` succeeds and stores the row; `now()` → `OverflowError: date value out of range`; a fresh `TimeService` reloaded from that DB → same overflow. Setting `real_epoch` to a far-future date produces the same failure from the negative `elapsed` side. Naive epochs (no offset) are also accepted, making the raw-text `alarm_time <= now` comparison in `core/time/alarm_service.py:153-158` ambiguous.

Two aggravating factors, both distinct from #303:

1. **Partial writes on a rejected request.** `set_config()` applies fields sequentially — it mutates and persists `real_epoch` (`:92-94`) and `agent_epoch` (`:95-97`) *before* checking `ratio` (`:98-102`). A request like `{"real_epoch": "...", "ratio": "Infinity"}` returns HTTP 422 but has already committed the epoch change to DB and in-memory state. Fixing #303's `ratio` validation inside the existing `if ratio is not None` block will not prevent this, because that block runs last.
2. **Restart-persistent, global blast radius.** The bad row is reloaded by `_load_config()` on every boot and shared by every agent. `core/time/scheduler.py:61-65` swallows the exception, so alarms silently stop firing forever, while `__time__` / `__diary__` make every `AgentRunner.run()` context build fail. Recovery requires direct DB repair.

The endpoint is gated only by `get_current_user`, so any JWT holder can trigger this; issue #214 already documents that a second lower-privilege account can be created and authenticated.

## Why it matters (vision link)

VISION.md:6-7 and agent.md:23 — "Time is simulated (agent-own clock + alarms)" / "Time is cognition here, not external cron." A single API request turns this shared cognition primitive into an unconditional exception. VISION.md:22 — "a human must always be able to step into the agent's shoes" via the simulator — fails for every turn because the always-on `__time__` / `__diary__` tabs cannot be assembled. VISION.md:27 — "Safe by default" — does not hold for a config surface that accepts values its own consumer cannot represent.

This is the epoch-field counterpart to open #303 (ratio field). It needs its own fix because `math.isfinite(ratio)` plus a magnitude bound does nothing to validate a datetime string or to make the multi-field update atomic.

## Suggested fix

Core/API change is unavoidable: `TimeService` is the authoritative owner of `time_config`, and no app-layer fix may touch frozen `core`/`api_service`. This is the same sanctioned-exception class already acknowledged by #108/#152/#198/#303. One session:

1. In `core/time/time_service.py::set_config`, parse **all** supplied fields into locals first, validate, and only then apply/persist any of them (make the update atomic — no partial write on a later `ValueError`). Require each epoch to be timezone-aware and inside a safe window (e.g. `datetime(1970, 1, 1, tzinfo=utc) <= dt <= datetime(2100, 1, 1, tzinfo=utc)`); reject naive datetimes and raise `ValueError` otherwise, which `time_router.py:48-49` already maps to HTTP 422.
2. Bound the product too: verify `agent_epoch + timedelta(seconds=(now - real_epoch) * ratio)` stays representable for the configured ratio, so a finite-but-huge ratio cannot overflow through the epoch path either. Validate this together with #303's `math.isfinite(ratio)` + magnitude bound.
3. In `_load_config()` (`:70-77`), treat an out-of-range/corrupt epoch or a non-finite ratio as corrupt config and fall back to `_DEFAULT_REAL_EPOCH` / `_DEFAULT_AGENT_EPOCH` / `_DEFAULT_RATIO`, so an already-poisoned row cannot brick the service across restarts.
4. Observe, don't assert (agent.md testing rule 1): with `python -m cli_service.server -s`, `PUT /time/config {"agent_epoch":"9999-12-31T23:59:59+00:00"}` must return 422, the stored config must be unchanged after a rejected request, and the rebuilt `__time__` / `__diary__` tabs must still render. Run `tests/sim_observe.py` and read the full output.

## Builder notes
Batch-M1 (a4ce2c7, merged 5924e64): fix + regression/baseline test; targeted suites + sim_observe green.


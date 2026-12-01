# [P1] `PUT /time/config` accepts non-finite `ratio`, permanently wedging every agent clock

- Status: done
- Area: security
- Found: 2026-11-25 by cognithor-test-audit (issue-finder)
- App/core paths:
  - `api_service/routers/time_router.py:42-49` — `float(ratio)` with no finiteness or upper-bound check.
  - `core/time/time_service.py:98-102` — `if ratio <= 0` is the only validation; `inf` and `nan` both pass it; `:102` persists the value to `time_config`.
  - `core/time/time_service.py:70-77` — `_load_config()` reloads the poisoned value with plain `float()` on every restart.
  - `core/time/time_service.py:112-115` — `now()` does `datetime.timedelta(seconds=elapsed * self._ratio)`, which raises on non-finite/oversized input.
  - Consumers that then fail: `core/time/time_handler.py:29` (`__time__` always-on tab), `core/diary/diary_handler.py:30` (`__diary__` tab), `core/time/scheduler.py:69` (`_tick`), `core/time/alarm_service.py:98`, `core/app/app_manager.py:358-361`.
  - Contrast: `core/agent/command_input.py:137-144` already guards wait durations with `math.isfinite`; `issues/201` added finite-float coercion to 11 apps. The API time config has no equivalent.

## Problem

`PUT /time/config` coerces `ratio` with bare `float()` and hands it to `TimeService.set_config`, whose only check is `ratio <= 0`:

```python
# api_service/routers/time_router.py:43-47
cfg = time_svc.set_config(
    real_epoch=real_epoch,
    agent_epoch=agent_epoch,
    ratio=float(ratio) if ratio is not None else None,
)

# core/time/time_service.py:98-102
if ratio is not None:
    if ratio <= 0:
        raise ValueError("Ratio must be positive")
    self._ratio = ratio
    self._set_cfg("ratio", str(ratio))
```

`float("Infinity")`, `float("NaN")` and `1e300` all satisfy `ratio > 0` (`nan <= 0` is `False`), so a single authenticated request persists one of them:

```json
{"ratio": "Infinity"}
```

Every later call to `TimeService.now()` then raises before any agent can build a context:

```python
# core/time/time_service.py:112-115
elapsed = (_utcnow() - self._real_epoch).total_seconds()
agent_offset = elapsed * self._ratio
return self._agent_epoch + datetime.timedelta(seconds=agent_offset)
```

Verified locally: `inf` → `OverflowError: cannot convert float infinity to integer`; `nan` → `ValueError: cannot convert float NaN to integer`; `1e300` → `OverflowError: Python int too large to convert to C int`. Because `__time__` and `__diary__` are persistent system tabs rendered on every context rebuild, the harness cannot assemble *any* agent turn. `core/time/scheduler.py:64-65` swallows the `_tick` exception, so alarms also silently stop firing forever. The bad row is written to `time_config` and reloaded on restart, so the damage is persistent and affects all agents until someone repairs the DB row directly.

## Why it matters (vision link)

VISION.md:6-7 and agent.md:23 — "Time is simulated (agent-own clock + alarms)" / "Time is cognition here, not external cron." Simulated time is a core cognition primitive shared by every agent; one API request turns it into an unconditional exception, so VISION.md:22's requirement that a human be able to step into the agent's shoes via the simulator is broken for every turn. VISION.md:27 — "Safe by default ... timeouts enforced" — does not hold for a config surface that accepts values the consumer mathematically cannot use. The endpoint is authenticated but reachable by any JWT holder (and #152 notes the fresh-install admin credentials).

## Suggested fix

Core/API change is unavoidable here: `TimeService` is the authoritative owner of `time_config`, and `stats`/agent code must not duplicate its validation. One session:

1. In `core/time/time_service.py::set_config`, validate with `math.isfinite(ratio)` **and** a sane upper bound on the magnitude (e.g. `<= 1e6`), raising `ValueError` otherwise; the router already maps that to HTTP 422.
2. Add the same guard at `api_service/routers/time_router.py:46` before coercion so the error names the field, and reject non-numeric strings there too (currently they become a bare 422 from `float()`).
3. In `_load_config()` (`:70-77`), treat a non-finite/oversized stored ratio as corrupt and fall back to `_DEFAULT_RATIO`, so an already-poisoned row cannot brick the service across restarts.
4. Observe, don't assert: in `python -m cli_service.server -s`, set an extreme ratio and READ the rebuilt context — `TimeService.now()` must keep returning a datetime and the `__time__`/`__diary__` tabs must still render. Run `tests/sim_observe.py` and read the full output.

## Builder notes
Batch-M1 (a4ce2c7, merged 5924e64): fix + regression/baseline test; targeted suites + sim_observe green.


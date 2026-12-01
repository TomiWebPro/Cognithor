# [P2] Five apps reimplement the same agent-time ISO-seconds serializer (leverage)

- Status: done
- Area: leverage
- Found: 2026-11-25 by cognithor-test-audit (run #audit-2026-11-25-issue-finder)
- App/core paths:
  - `apps/agent_chat/handler.py:70-71` (`_fmt`)
  - `apps/agent_mail/handler.py:68-69` (`_fmt`)
  - `apps/cron_job/handler.py:74-75` (`_fmt`)
  - `apps/notify/handler.py:56-57` (`_fmt`)
  - `apps/reminder/handler.py:46-47` (`_fmt`)
  - Wire-format uses: `cron_job/handler.py:91,145,154,187,211`; `reminder/handler.py:109,154,183,193,253`; `notify/handler.py:298,377`; `agent_chat/handler.py:147`; `agent_mail/handler.py:162`
  - `apps/_lib/` currently has only `fs.py`, `interface.py`, `output.py`, `path_guard.py` — no time helper
  - `proposals/_lib-requests.md:2804` (existing `apps/_lib/schedule.py` request for `agent_now` — natural sibling home)
  - `COORDINATION.md:5` (apps import only `AppHandler` + `apps._lib.*`, never each other)

## Problem

Five apps carry a byte-identical local formatter:

```python
# apps/agent_chat/handler.py:70-71  (identical in agent_mail, cron_job, notify, reminder)
def _fmt(dt: datetime.datetime) -> str:
    return dt.isoformat(timespec="seconds")
```

This is not cosmetic display text — it is a **cross-app wire format for agent time**:

- `cron_job/handler.py:91` hands `_fmt(next_run)` to `ctx.set_alarm(...)`; `:145,:154` persist it as `next_run`; `:187,:211` parse it back with `datetime.fromisoformat(...)`.
- `reminder/handler.py:183` passes it to `ctx.set_alarm(...)`; `:193` persists `due_at`; `:109,:253` parse with `fromisoformat(...)`; `:154` compares lexicographically (`_by_due(r) > _fmt(now)`) to find due reminders.
- `notify/handler.py:298,:377` persist `created_at` / `delivered_at`; `agent_chat/handler.py:147` and `agent_mail/handler.py:162` use it for the current-time string.

Whole-second ISO-8601 is exactly what makes write → persist → parse → order agree across these apps. If any one of the five drifts to `str(dt)` (microseconds), `strftime`, or a different precision, round-trips and alarm ordering break silently — and because `COORDINATION.md:5` forbids apps importing each other, there is no authoritative place to fix it. There is no matching helper in `apps/_lib/` and no request for a serializer in `proposals/_lib-requests.md` (the `schedule.py` request at `:2804` asks for `agent_now` returning a `datetime`, not a formatter).

Not covered by existing issues: `#037/#055/#064/#123/#165/#172/#197` concern `wait_until` / `set_alarm` coercion and core-vs-simulator drift, not app-level time serialization, and none is open on this duplication.

## Why it matters (vision link)

`VISION.md:34` (item 4): "Leverage: missing shared helpers in `apps/_lib/` that N apps reimplement." Consolidating five copies into one authoritative helper makes every future time-consuming app a one-line import and prevents silent wire-format drift. It also protects `VISION.md:26` ("alarms + confirmations honored") by keeping the alarm-time format uniform across `cron_job` and `reminder`.

## Suggested fix

Gate-owned `_lib` change (`COORDINATION.md:19`); the builder's part is a one-line request in `proposals/_lib-requests.md`:

1. Gate adds `iso_seconds(dt: datetime.datetime) -> str` to `apps/_lib/schedule.py` — the same module already queued for `agent_now` at `proposals/_lib-requests.md:2804` — returning `dt.isoformat(timespec="seconds")`.
2. The five apps above replace their local `_fmt` with `from apps._lib.schedule import iso_seconds` (aliasing `_fmt = iso_seconds` keeps all call sites untouched; output stays byte-identical).
3. **Do not** migrate `apps/run_control/handler.py:65` `_fmt` — it is a different transform.
4. Verify by observation in `python -m cli_service.server -s`: create a cron job and a reminder, read the Due/Cron tabs back, and confirm times round-trip and order exactly as before. Run `tests/sim_observe.py`.

## Builder notes
Batch-E2 (2adbdea/762d60a, merged 01a91b5): shared helper landed in apps/_lib + adopted; flipped baseline or new tests/test_batch_e2_regressions.py green; 150 app tests + sim_observe green.


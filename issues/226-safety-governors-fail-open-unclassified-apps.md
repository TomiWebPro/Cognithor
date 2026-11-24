# [P1] Safety/replay governors fail open: unclassified side-effecting apps are reported read_only / permitted

- Status: open
- Area: vision
- Found: 2026-11-25 by cognithor-test-audit (run #audit-2026-11-25-issue-finder)
- App/core paths:
  - `apps/run_control/handler.py:18-24` (`_EXTERNAL`, `_IRREVERSIBLE`, `_CONFIRM`, `_GUARDED`, `_BUILTIN_EFFECT` — fixed app-id literals), `:466-484` (`_classify`, default at `:484`), `:505-532` (`_mode_safety` replay-safe math), `:579` (undo default)
  - `apps/plan_rehearsal/handler.py:53-64` (risk-table literals), `:515-529` (`_effect_for`, default `None` at `:529`), `:532-555` (`_decide`, unknown at `:555`), `:596-597` (`permitted` ignores unknowns unless `strict_unknown`)
  - Example misclassified apps: `apps/sqlite_query/` (DDL/DML capable, see open #176) is absent from every `run_control` table; `code_scan`, `run_diagnose`, `run_control`, `workflow`, `answer` are absent from every `plan_rehearsal` table

## Problem

Both "governor" apps classify side effects from hard-coded app-id sets and default
to "safe" for anything they do not know:

```python
# apps/run_control/handler.py:466-484
if key in _EXTERNAL or app in _EXTERNAL: ...
if key in _IRREVERSIBLE or app in _IRREVERSIBLE: ...
if key in _GUARDED or app in _GUARDED: ...
return 'read_only', 'unclassified (no side effects assumed)'
```

`_BUILTIN_EFFECT` / `_EXTERNAL` enumerate only ~17 app ids. `sqlite_query` (which can
execute DDL/DML — open #176) and bare `http_api`/`feed_reader` are in **none** of them,
so `_classify("sqlite_query", "exec", ...)` returns `read_only`. `_mode_safety` then
computes `idempotent = effect == 'read_only' ...` (`:510`) and
`replay_safe = point_index < 0` (`:519`); no point of no return is recorded for a
read_only step, so the human is told `Replay-safe: yes` (`:527`). `_mode_undo:579`
defaults the same app to `read_only` → no undo.

`plan_rehearsal` has the same shape. `_effect_for` returns `None` for any unlisted
app (`:529`), `_decide` returns `"unknown", "risk_table", "app not in risk table"`
(`:555`), but:

```python
# apps/plan_rehearsal/handler.py:596-597
permitted = counts["denied"] == 0 and (not policy["strict_unknown"] or counts["unknown"] == 0)
ready = permitted and counts["confirm_required"] == 0 and counts["unknown"] == 0
```

`strict_unknown` defaults to `False` (`:498`), so a plan containing unclassified
side-effecting apps is reported `Permitted: yes` (`:608`).

Two consequences: (1) a human stepping through the simulator is told a plan is
safe/replay-safe/permitted while side-effecting apps are counted as read-only — the
safety output hides the risk; (2) every new app added the sanctioned way
(`manifest.py + handler.py`, zero core edits) is silently misclassified until
someone hand-edits these two apps — the opposite of extension-only growth.

## Why it matters (vision link)

`VISION.md:12-15` / `COORDINATION.md:6` make growth extension-only; requiring hand
edits to two existing apps for every new capability breaks that. `VISION.md:19-21`
makes composed multi-step behavior (exactly what these governors audit) the intended
path. `VISION.md:22-23` and `:35-36` require a human to observe what the agent can do
via the simulator — here the safety interface actively misleads them.
`VISION.md:26-27` ("confirmations honored, safe by default") is violated by failing
open instead of closed.

## Suggested fix

App-shaped, no frozen-core edit required:

1. **Fail closed first.** In `run_control._classify` (`:484`) and
   `plan_rehearsal._decide` (`:555`), map unlisted apps to an explicit
   `unknown`/`confirm_required` class instead of `read_only`/`unknown-but-permitted`.
   Add an `unclassified: N` count to the safety/replay output and stop counting
   those steps as `read_only`/`idempotent`/`replay_safe`. `strict_unknown` should
   not be the only thing that makes unknowns visible.
2. **Preferred follow-up (data-driven).** Drive classification from data the app
   owns rather than literals: add a `side_effects`/`effect_class` field to each
   app's own `manifest.py` and read it through a helper in `apps/_lib/`. Per
   `COORDINATION.md:24`, builders must not edit `apps/_lib/` directly — file a
   `_lib` request for the gate. Then a new app declares its own class with zero
   edits to these two apps.
3. Observe via `python3 tests/sim_observe.py`: a plan containing `sqlite_query`
   and a newly added app must never show `Replay-safe: yes` / `Permitted: yes`
   without an explicit unclassified/confirm signal.

This is **not** #212: that issue is `workflow`'s 16-app *stage allowlist* silently
dropping stages. It names none of these apps and is about stage filtering, not
effect classification; this finding is about the safety verdict computed for steps
that are already in the plan.

## Builder notes

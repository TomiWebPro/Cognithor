# [P1] The absolute "core is frozen" rule has no sanctioned path for necessary runtime fixes

- Status: done
- Area: leverage
- Found: 2026-11-25 by manual project audit
- App/core paths:
  - `VISION.md:10-15` — declares `core/`, `api_service/`, and `endpoint/` frozen
  - `COORDINATION.md:22-29` — builders may not edit those paths; fix/gate lanes exist
  - `issues/299-shared-lib-helper-pipeline-stalled-zero-landed.md` — stalled helper ownership and false-done pattern
  - recent `core/agent/runner.py`, `core/app/app_manager.py`, and `api_service/` fixes — repeated unavoidable core changes

## Problem

The policy says any capability needing a core change is designed wrongly, but security, authorization, runner parity, scheduling, and shared-helper work inherently require core changes. In practice this creates exceptions, bottlenecks, and "filed request but no implementation" done states.

## Why it matters (vision link)

The valid goal of `VISION.md:12-15` is to keep capabilities extension-shaped. Treating all core edits as forbidden does not protect that goal; it encourages workarounds and hides real maintenance debt.

## Suggested fix

Replace the absolute freeze with a reviewed-core policy:

1. apps remain the default growth surface;
2. security, runtime, and cross-cutting fixes may change core through the fix/gate lane;
3. every core change must state why an app-shaped fix is insufficient;
4. shared helpers need an owner and a landing SLA;
5. an issue may be `done` only when the behavior/helper is actually merged.

Keep #299 as the concrete helper-pipeline instance; this issue owns the systemic rule.

## Builder notes
Batch-G (2fd2b86, merged 7fe86bc): fix + flipped/passing baseline or new regression test; targeted 74 passed + sim_observe green.

# [P1] `workflow` opens staged tabs but never executes the pipeline

- Status: done
- Area: vision
- Found: 2026-11-25 by manual project audit
- Fixed: 2026-11-30 (p1/workflow)
- App/core paths:
  - `apps/workflow/manifest.py:5-10` — describes a human-stepped fan-out
  - `apps/workflow/handler.py:145-242` — builds `_open_tabs` only
  - `VISION.md:19-21` — promises composed multi-step behavior

## Problem

The workflow app validates and opens one tab per stage, but does not execute any stage or pass results to later stages. The model or human must issue every `execute` command separately. It is a plan/staging tool, not a workflow executor.

## Why it matters (vision link)

The extension model is supposed to turn single-purpose apps into multi-step agent behavior. Staging tabs is useful for rehearsal, but without execution and result passing it does not provide a reliable pipeline.

## Suggested fix

Keep the existing staging behavior for human rehearsal, and add an explicit bounded executor path with:

1. ordered/parallel step semantics;
2. parameter binding from earlier results;
3. per-step timeout, retry, and confirmation policy;
4. cancellation and durable checkpoints;
5. observable step events and final result tabs.

The executor may be a core runtime service or a dedicated app using an approved execution contract; it must not silently change `workflow`'s current staging semantics.

Non-duplication: #212 fixed which apps may be staged. No issue owns pipeline execution.

## Builder notes

Fixed in `apps/workflow` only (no core edits, no new app, no second runtime).

**Contract (manifest v1.1.0)**
- `mode`: `"stage"` (default, byte-for-byte old fan-out behaviour: validates
  steps and opens `_open_tabs`, executes nothing) or `"run"`.
- `mode="run"` requires `recipe="custom"` + `stepsJson` = ordered list of
  `{app_id, params?, label?}` (label also accepts `tab_label`). Sequential, no
  parallel in v1. `workflow` cannot be a step (no recursion).
- `stopOnError` (default true): first failing step skips the rest. Overall
  `success` is false on any failure, on preflight rejection or on truncation.
- `maxSteps` (hard 8) truncates the pipeline (`dropped_steps`), `maxChars`
  (hard 12000) bounds the plan/error text, `timeout_seconds` (hard 60) is a
  soft total budget checked before each step — the handler contract has no
  per-step cancellation, so an in-flight `execute()` is never interrupted.
- Token binding: `{{label.field}}` or `{{step_index.field}}` (1-based, declared
  order), dotted paths and list indices. Only earlier successful steps are
  referenceable. Malformed tokens, unknown step/field names, forward
  references and unresolved values fail the step (binding error) and are never
  passed through as literal `{{...}}`; preflight rejects bad references before
  any step runs. Whole-param tokens keep JSON types; bound strings are capped
  at 4000 chars (`truncated` set).
- Output: `mode`, `steps[]` =
  `{index, label, app_id, status(ok|error|skipped), result_summary,
  duration_ms}`, `executed_count`, `first_failure`,
  `next_step_hints[]` (retry/fix/next, paste-ready `command/app_id/action`),
  `plan`, `truncated`, `error`.

**Safety / non-duplication**
- Execution uses the existing handlers registered on
  `AppTabManager._handlers`, and enforces the same per-agent install/enable
  check as `AgentRunner` (`AgentAppManager.get_agent_app`), passing each app's
  stored `_app_config`. Unknown/uninstalled/disabled apps fail preflight
  before anything runs.
- Each step is the app's own `execute()`: no shell, no network beyond the
  apps, no new sandbox. Handler exceptions are isolated into a step error.
- No step result is persisted raw: per-step summaries use the shared
  `apps._lib.output.truncate_text` with a budget derived from `maxChars`
  (≤500 chars/step), plans/errors/hint actions are capped, and step-emitted
  `_open_tabs`/`_update_tabs` are intentionally not applied in run mode. The
  workflow tab stores only those capped rows (the old staging tab is unchanged).
- Observability: the existing workflow tab renders the run outcomes, first
  failure and next hints; one bounded past action summarizes the run.

**Tests** — `tests/test_apps_workflow_execute_fix.py`: manifest contract, stage
mode still fan-out only, 3-step pipeline with output→param binding, stop_on_error
(true+false), unresolved token, forward reference, unknown/uninstalled app
preflight, persisted-result caps. Offline via `tests/app_check.py`.
`python3 -m pytest -q tests/test_apps_workflow*.py` → 12 passed.

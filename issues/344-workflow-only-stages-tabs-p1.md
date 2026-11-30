# [P1] `workflow` opens staged tabs but never executes the pipeline

- Status: open
- Area: vision
- Found: 2026-11-25 by manual project audit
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

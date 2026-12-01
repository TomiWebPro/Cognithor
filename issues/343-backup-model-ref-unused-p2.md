# [P2] `backup_model_ref` is stored but never used by the runner

- Status: done
- Area: vision
- Found: 2026-11-25 by manual project audit
- App/core paths:
  - `agents_service/models.py` — agent records expose `backup_model_ref`
  - `core/agent/runner.py:168-182` — resolves only `agent.model_ref` and calls `EndpointManager.chat()`
  - `endpoint/manager.py:106-145` — `chat_with_fallback()` already exists

## Problem

Agents can be configured with a backup model, but the production runner ignores it. A primary-provider failure aborts the turn even though a fallback helper is available.

## Why it matters (vision link)

`agent.md:22` describes per-agent `provider::model` references with fallback/health support. A stored but unused backup gives operators false confidence and reduces resilience.

## Suggested fix

Define the fallback policy explicitly: use `chat_with_fallback()` with the backup reference, or document that backup is advisory and wire an intentional retry path. Record which provider/model actually served the turn in run stats and the observable event stream. Test primary failure -> backup success and both-provider failure.

## Builder notes
Batch-G (2fd2b86, merged 7fe86bc): fix + flipped/passing baseline or new regression test; targeted 74 passed + sim_observe green.

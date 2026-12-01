# [P1] Consolidated apps still emit ready-to-paste handoffs to ~19 deleted app ids

- Status: done
- Area: vision
- Found: 2026-11-25 by cognithor-test-audit (issue-finder)
- App/core paths:
  - `apps/code_gate/handler.py:655-657` (`claim_extract`, `source_notebook` in warning), `:656` (`{"app_id":"claim_extract"}` rendered as `Next:` at `:779`)
  - `apps/patch_sketch/handler.py:336-341` (`bug_repro`)
  - `apps/source_compare/handler.py:226-236` (`evidence_matrix`, rendered at `:481`)
  - `apps/source_appraisal/handler.py:398-414` (`claim_verdict`, `answer_draft`, `query_planner`; rendered at `:598-600`)
  - `apps/generality_audit/handler.py:410` (`answer_draft`, rendered at `:639-640`)
  - `apps/evidence_synth/handler.py:775` (`answer_draft`)
  - `apps/claim_audit/handler.py:446` (`query_planner`, rendered at `:861-863`)
  - `apps/query_reformer/handler.py:294` (`query_planner`, rendered at `:514-516`)
  - `apps/source_dedup/handler.py:393` (`query_planner`, rendered at `:691-693`)
  - `apps/research_loop/handler.py:555` (`evidence_sufficiency`, rendered at `:829-830`)
  - `apps/launch_decision/handler.py:46-58` (`_EXTRACTION` / `_REQUIRED_DEFAULT` name 8+ missing gates: `test_report`, `lint_report`, `secret_scan`, `diff_review`, `scope_guard`, `dep_guard`, `assertion_audit`, `error_path_audit`; used at `:531-537`, rendered as `Blocking:`/`Missing:` at `:710-717`)
  - `apps/agent_mail/handler.py:332` (`task_board.add`), `apps/commit_message/handler.py:386` (`secret_scan`), `apps/stage_digest/handler.py:30,136` (`source_notebook`), `apps/flaky_detector/handler.py:353-355` and `apps/regression_proof/handler.py:452-464` (`bug_repro`, `test_report`, `change_scorecard`)
  - `core/app/app_manager.py:634-636` — single `open_app` choke point that rejects unknown ids (`ValueError: App '<id>' not found in registry`)
  - Contrast: open `issues/212-workflow-hardcoded-app-allowlist.md` is about *live* apps being silently dropped by `workflow`'s allowlist, not handoffs naming apps that no longer exist

## Problem

`agent.md:14` records that the app set was consolidated to 74 handlers (129
manifests), but the generated handoffs were never updated. None of
`claim_extract`, `source_notebook`, `bug_repro`, `evidence_matrix`,
`answer_draft`, `query_planner`, `task_board`, `secret_scan`, `test_report`,
`run_checkpoint`, `plan_dryrun`, `evidence_sufficiency`, … exist as app
directories (verified: 74 live `apps/*/` dirs, all 19 referenced ids MISSING).

For example, `code_gate` emits a ready-to-paste command for a deleted app:

```python
# apps/code_gate/handler.py:656
next_hint = _capstr(json.dumps({"app_id": "claim_extract", "action": {"text": clean_text}}, ...), 600)
# rendered verbatim at :779
if mode == "ingest" and result.get("next_hint"): out.append("  Next: " + _capstr(result.get("next_hint"), 600))
```

The model can copy that JSON into a brace `open_app` call, but every path funnels
through `core/app/app_manager.py:634-636`, which raises `App 'claim_extract' not
found in registry` for a dead id. A human rehearsing in the simulator cannot
follow the `Next:` line at all. Worse, `launch_decision` score mode defaults
`_REQUIRED_DEFAULT` to 8 gates that no live app produces, so `ready` is
permanently false unless the caller explicitly overrides `required`. These dead
hints are persisted into tab params and re-rendered on every rebuild
(`code_gate:834`, `source_appraisal:649-656`), so the harness pays token budget
every turn for instructions that cannot be executed.

## Why it matters (vision link)

`VISION.md:22-23` — every app must be human-drivable through the simulator and a
human must always be able to step into the agent's shoes; a `Next:` handoff to a
deleted app breaks that loop. `VISION.md:12-15` — growth is extension-only over
the 74 live apps; indicating nonexistent apps violates the one rule.
`VISION.md:24-25` — context is rebuilt every turn, so dead handoff text is a
recurring waste, and `VISION.md:35` requires everything be observable via the
simulator.

## Suggested fix

App-shaped, no core edits; one session per small batch of apps:

1. Grep all `apps/*/handler.py` for hardcoded `app_id` / `Next:` / `Blocking:` /
   `Missing:` handoffs and reconcile against live `apps/*/manifest.py` ids.
   Replace deleted ids with the live consolidated equivalent (e.g. route
   `claim_extract`/`answer_draft` work to the surviving `claim_audit` /
   `answer` apps) or drop the dead hint entirely.
2. For `launch_decision`, rewrite `_EXTRACTION` / `_REQUIRED_DEFAULT`
   (`:46-58`) to use only apps that still exist; make `ready` achievable with
   the default gate set.
3. Where a handoff is genuinely useful, derive it from the live registry /
   installed-app list rather than a hardcoded string. If a shared "live handoff
   builder" is warranted, that belongs in `apps/_lib/` and must be requested in
   `proposals/_lib-requests.md` (gate owns `_lib/`, COORDINATION.md:24) — do not
   edit `_lib/` from a builder branch.
4. Observe in `python -m cli_service.server -s`: for each touched app, paste the
   emitted `Next:` JSON into an `open_app` command and confirm it opens a real
   tab; confirm `launch_decision` score mode can reach `ready` with defaults.

## Builder notes
Batch-G (2fd2b86, merged 7fe86bc): fix + flipped/passing baseline or new regression test; targeted 74 passed + sim_observe green.

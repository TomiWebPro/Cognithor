# App usefulness audit (agent-facing apps)

This directory is **audit-owned**. The deterministic scanner
(`scripts/app_audit.py`) and the scheduler relay review one Cognithor app at a
time. The goal is product/agent ergonomics, not code security: the existing
`issues/` audit already covers security, drift, waste and shared helpers.
See `audits/PLAN.md` for the measured findings, phases and the token verdict.

## Why a separate audit

An app can be correct, tested and still be a bad agent tool:

- it duplicates a capability the agent already has, so the model has to choose;
- it holds state the agent must re-paste every turn (tokens) or hides state it
  needs (wrong turns);
- it exposes no settings, or exposes settings the handler never reads;
- its tab costs hundreds of tokens on every rebuild with no new information;
- its empty tab does not say which command to run, so a small model guesses;
- its manifest description is a poor selection signal in the 80-char catalog.

Those are judgment calls. The scanner measures the facts; the LLM writes the
judgment for one app per run.

## Files

- `scripts/app_audit.py` — deterministic scanner (no network, temp DB).
- `audits/apps/_metrics.json` / `_metrics.md` — every app, every measured fact.
- `audits/apps/_dossiers/<app>.md` — compact dossier for the app under review.
- `audits/apps/_reviews.json` — `{app: {src_hash, core_hash, reviewed_at,
  verdict}}`; an app is re-reviewed only when its source or `apps/_lib/` +
  `core/app/` rendering dependencies change, or after 180 days.
- `audits/apps/<app>.md` — one human-readable review per app.

## Scanner commands

```bash
python3 scripts/app_audit.py scan           # refresh the metrics table
python3 scripts/app_audit.py next --json    # pick + dossier the next stale app
python3 scripts/app_audit.py dossier <id>   # dossier one app on demand
python3 scripts/app_audit.py mark <id>      # record a completed review
python3 scripts/app_audit.py status --json  # counts + next five
```

The scan boots the real `AppTabManager` on a throwaway DB and opens every app
with empty params, so `iface_tokens` is the actual rendered tab, not an
estimate. The measured catalog cost uses the current `__list_apps__` policy
(24-line head, 80-char descriptions).

## What the scanner measures

- manifest: params, outputs, config_schema entries, description length;
- settings: declared vs actually read (AST), phantom settings, undeclared
  settings (heuristic; verify before filing);
- state: `_update_tabs`, `app_store`, module-level `_STATE`/caches, result
  state keys, path guard, truncation markers;
- context: empty-tab chars/tokens/lines, catalog cost under three renderings;
- usage surface: references from other apps/tests, merge-spec status, overlap
  candidates (description token Jaccard), existing issue files.

## Review template (write `audits/apps/<app_id>.md`)

```markdown
---
app_id: <id>
src_hash: <from dossier>
verdict: KEEP | KEEP+FIX | MERGE | RETIRE
token_delta_per_turn: <signed integer or 0>
reviewed_at: <ISO date>
---

# <app_id>

## Benefit
Unique agent job, what the agent would do without it, and whether the
functionality is actually beneficial. Name a concrete scenario.

## Overlap
Other apps/core commands that do the same thing. Keep / merge / retire.

## State
What is held (tab params, module map, app-owned DB, caller-passed JSON). Is it
the right amount? Should it hold more (e.g. a baseline or next-step state) or
less (state echoed in every result)? Is it tab-authoritative, durable, and
agent-scoped?

## Settings
Count and names; which are read; missing/phantom/undeclared ones. Settings are
admin-only and cost zero context tokens, so recommend them freely — but do not
recommend every internal constant.

## Token cost
Empty tab, post-execute tab, execute result, past-action summary. Say which
number is paid every turn and which is one-shot. Quote the dossier numbers.

## Prompt / guide
Can a small model discover the commands, modes, defaults and next step from
the empty tab, error messages and `Next:` hints? What is the cheapest missing
hint (one line, not a manual)?

## Observability / safety
Can a human see the same state in the simulator? Any hidden or cross-agent
state? Any unsafe path/network/write/shell default?

## Highest-leverage change
One concrete change, or "none". Prefer an app-shaped change over a core edit.

## Verdict and estimate
KEEP / KEEP+FIX / MERGE / RETIRE; per-turn token delta; effort (S/M/L).
```

## Scheduler relay

Two jobs alternate: `cognithor-app-audit-a` and `cognithor-app-audit-b`
(`@every 1d` fallback, `--auto`, `hy4-flash-free`, 20 min). Each run:

1. `next --json`; if `done: true`, stop without auditing (the daily fallback
   will re-check tomorrow).
2. Review exactly the returned app using its dossier + app files.
3. Write the review, `mark <id>`.
4. If more work remains, `scheduler.py run-now cognithor-app-audit-<peer>`.
   This is a finish-to-start relay, not an idle cron.

Rules: read-only on `apps/`, `core/`, `tests/`, `api_service/`; commit nothing.
File at most one new `issues/NNN-slug.md` per app and only for a concrete
defect that is not already open (read `issues/` first). Do not expand prose in
`generate_interface()` unless the review proves the current hint is wrong —
every added line is paid on every turn.

## Token math

A full pass is 74 reviews. At ~10–15k tokens per review (dossier + one handler
+ review) that is ~0.8–1.1M tokens, not free. The hash cache means later passes
only touch changed apps. The alternative — re-reading the whole repo or
auditing all apps in one run — is strictly worse: it repeats the static facts
and drowns the model in 100k+ tokens of unrelated handlers.

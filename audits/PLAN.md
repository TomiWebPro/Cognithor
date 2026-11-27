# App usefulness plan (2026-11-26)

Scope: the 74 user-facing apps in `apps/` and how an agent experiences them.
Not a security audit (that is the existing `issues/` pipeline).

## What was measured

Deterministic scan (`python3 scripts/app_audit.py scan`, 6 s, no LLM):

| Metric | Value |
|---|---|
| Apps | 74 |
| Empty-tab interface | min 25, median 41, p90 68, max 118 tokens |
| Settings before this pass | 8 apps had none; 3 apps had phantom settings |
| Settings now | every app has 1–8 (median 3, total 227, no phantom) |
| `__list_apps__` catalog | 752 tok/turn for the 24-line head; 162 tok ids-only; 514 tok all 74 ids; 7032 tok if all descriptions are shown |
| Apps with process-global state markers | 3 (`diagnose`, `image_describe`, `pdf_reader`; all tab-authoritative or fallback) |
| Apps whose result can carry state keys | 34 (heuristic; includes apps that only accept `state_json`) |
| Apps with heuristic undeclared settings | 22 (some are params false positives; triage needed) |

Measured execute-result waste (same task, tab vs tab-less):

| App | Before | After | Cause |
|---|---:|---:|---|
| `diagnose` (2-failure pytest log) | 693 tok | 190 tok | full `state_json` repeated in result while tab holds it |
| `research_loop` (intake) | 761 tok | 226 tok | `loop_state` was 530 tok of the 761 |
| `change_brief` (one changed file) | 806 tok | 335 tok | `state_json` was 467 tok of the 806 |

These are per-execute, not per-turn, but a 5–10 step loop pays them five to ten
times. The pattern is systemic; three apps are fixed, the rest are audit work.

`file_watch` is the opposite case: it makes the agent pass the entire previous
snapshot back (`previous_snapshot`) to compare. A 200-entry snapshot is roughly
1–1.2k tokens per comparison. The tab already stores the snapshot, so the app
should compare against its own baseline by default (state held more, not less).

## What was changed

1. **Settings pass**
   - Every app now exposes at least one `config_schema` entry. Added
     `fs_allow_roots` to the fs apps that lacked it, plus the knobs their
     handlers already read: `max_file_bytes` (edit/write), `max_scan_entries`
     (file_watch), `max_chars`/`max_links`/`source_url` (html_to_text),
     `max_results`/`timeout_seconds` (web_search, now wired).
   - Wired the three phantom schemas (launch_decision, plan_rehearsal,
     run_diagnose) and exposed undeclared knobs in diagnose, code_gate,
     source_compare, plan_validate, regression_proof.
   - Settings are admin-only: they add **zero** context tokens. This is the
     cheapest improvement available.
2. **State echo fix (3 apps)**: when a tab is present, the app no longer
   repeats its full state in the execute result; tab-less/offline callers keep
   the old shape. Behavior and tests unchanged.
3. **Catalog hint fix**: `__list_apps__` now points at the real compact path
   (`execute __list_apps__`, 306 tok for all 74 ids) instead of the broken
   `execute list_apps` / the 7k-token full-description command.
4. **Tooling**: `scripts/app_audit.py` + `audits/README.md`; a first review at
   `audits/apps/diagnose.md`.
5. **Scheduler relay**: `cognithor-app-audit-a` / `-b`, one app per run,
   daily fallback, explicit finish-to-start handoff (`enable` + `run-now`
   peer). B is disabled until A hands off.

## Plan

### Phase 0 — done

- Measure every app, expose settings, fix the three largest state echoes,
  build the scanner and the relay, seed one review.

### Phase 1 — highest-leverage fixes (1–2 builder runs)

1. Apply the "tab is authoritative, do not echo state" pattern to the
   remaining stateful apps. Start with the ones measured over 400 tokens of
   state echo: `answer`, `run_control`, `run_compose`, `evidence_synth`,
   `claim_audit`, `run_diagnose`, `launch_decision`, `plan_rehearsal`.
   Rule: `result.pop("state_json"/"loop_state"/...)` when `tab_label` is set;
   keep it for tab-less/offline calls. No interface change, no new prose.
2. `file_watch`: store the baseline in the tab and compare on the next execute
   by default (`compare: true`); accept `previous_snapshot` only as an override.
3. Reduce the `__list_apps__` head cost: either render only
   `{open_app:"id"}` (162 tok for 24) or make the catalog 12 lines with
   descriptions plus a compact id tail. Target 300–400 tok/turn, not 752.
   This is a core-owned system tab; one change, large payoff for every agent.
4. Role-based install sets: a coding agent does not need 74 apps. Install
   8–12 per role; the catalog line cost scales linearly. This is the single
   biggest per-turn saving and requires no code.

### Phase 2 — triage the remaining findings (audit loop)

- 22 apps have heuristic undeclared settings. The review says whether each is
  a real operator knob (working_dir, exclude_dirs, caps) or just a per-call
  param misread by the scanner. Add only safety/cost knobs, not every constant.
- Review the largest tabs first: `terminal` (118 tok), `provenance_check` (86),
  `relevance_score` (79), `source_diversity` (79), `research_loop` (75).
  A tab over ~80 tokens needs a measured justification.
- Overlap/merge candidates: `feed_reader` vs `fetch_url` (Jaccard 0.45),
  `research_loop`/`evidence_synth`/`claim_audit` (already split survivors of a
  merge), `source_*` cluster (merge spec pending). Do not re-merge what the
  specs deliberately split; merge only if the audit shows the split lost the
  single "what next" answer.
- Check `diagnose`/`run_diagnose`/`code_gate`/`patch_sketch` as a chain, not
  duplicates: report → causes → patch → verify. Keep the chain, cut any mode
  that cannot name a concrete next step.

### Phase 3 — continuous

- The relay re-reviews only apps whose `manifest.py`/`handler.py` or the
  rendering core changed (hash cache), or after 180 days.
- Keep `audits/apps/_metrics.md` in git; use it to track the catalog and the
  p90 empty-tab token cost. A regression is a one-line diff, not a debate.
- Run the full deterministic scan in CI/on demand; it costs seconds and no
  tokens. Only the qualitative review goes to an LLM.

## Is this a waste of tokens?

**Settings:** no. Zero context cost, small code diff, real operator value
(path jails, caps, timeouts). Worth doing everywhere.

**Adding prompt prose to interfaces:** mostly yes, a waste. Every line in
`generate_interface()` is paid on every turn. The empty tabs already have one
concrete execute example (median 41 tok). Prefer: one-line `Modes:` hint only
in the empty state, actionable errors that list valid modes/params, and an
on-demand `op=list`/help path. Do not paste the manifest into the tab.

**A blind LLM audit of all 74 apps:** yes, a waste. At ~10–15k tokens per
review, a full pass is ~0.8–1.1M tokens; re-reading full handlers is worse, and
most of it repeats static facts. The deterministic scanner produces those facts
in 6 seconds for free. The relay reviews one app per run and only when its hash
changed. That is the efficient shape.

**The audit itself:** worth it when it produces a measured change like the
three state-echo fixes above (≈500 tokens saved per execute, no behavior loss)
or a catalog cut (≈590 tokens saved per turn). It is not worth it if it only
writes "consider improving the description" prose. The review template forbids
that: every recommendation must name a line, a measured cost, and a token delta.

**Per-app token cost verdict:** individual empty tabs are fine (median 41,
p90 68). The problem is not the app interface; it is (a) the 752-token catalog
paid every turn and (b) a handful of apps that echo their whole tab state into
every execute result. Fix those, not the prose.

## How to run / stop the loop

```bash
# status
python3 scripts/app_audit.py status --json
python3 ~/opencode-scheduler/scheduler.py state cognithor-app-audit-a

# pause
python3 ~/opencode-scheduler/scheduler.py disable cognithor-app-audit-a
python3 ~/opencode-scheduler/scheduler.py disable cognithor-app-audit-b

# resume (A audits first, then hands off to B)
python3 ~/opencode-scheduler/scheduler.py enable cognithor-app-audit-a
python3 ~/opencode-scheduler/scheduler.py run-now cognithor-app-audit-a
```

The daily schedule is only a fallback. The handoff is finish-to-start, so the
loop does not idle between apps. If the scheduler is saturated, the job waits
for a worker; it does not skip or duplicate an app because `next` is
hash-based and idempotent.

## Known limits

- There is no production usage telemetry yet (the live DB has only smoke
  agents). "Beneficial" is judged from a concrete scenario plus overlap and
  references, not from call counts. The review must say when it is inferring.
- The scanner's config-usage check is heuristic. It is deliberately
  conservative; the review verifies before filing an issue.
- The relay writes reviews and at most one issue per app; it never edits app
  code. Fixes go through the normal builder/gate flow.

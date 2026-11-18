# Proposal: `finding_triage` (dev)

Status: accepted by gate (2026-11-18) — queued in `queues/dev.md`; not built yet. Queue rank: third among the unbuilt dev entries (behind `hypothesis_ranker` and `bisect_hint`). See `proposals/README.md`.

## Purpose (the weakness)

The coding loop can run a dozen scanners — `lint_report`, `sast_scan`,
`secret_scan`, `complexity_audit`, `dup_code_scan`, `dead_symbol_scan`,
`error_path_audit`, `dep_guard`, `dependency_audit`, `assertion_audit`,
`call_site_audit`, `scope_guard`, `api_diff` — and each emits its own findings
tab. What it lacks is **the triage step between "scanners reported" and "start
editing"**:

1. **Finding overload with no shortlist.** A change can produce 30 findings
   across 8 tabs. The agent fixes the one it read last, or the loudest, and
   re-prioritizes by eye on every context rebuild (VISION.md lens #3). No app
   turns the pile into one ranked, human-inspectable backlog.
2. **No dedupe across scanners.** The same unsafe call is reported by
   `call_site_audit` and `sast_scan`; the same unused symbol by
   `lint_report` and `dead_symbol_scan`. Each is counted separately, so severity
   is inflated and the agent "fixes" one and leaves its twin.
3. **Severity is not comparable.** `lint_report` uses `error/warning/info`,
   `dependency_audit` uses `critical/high/medium/low`, `secret_scan` uses a
   boolean leak/no-leak. There is no fixed priority scale, so a leaked key and a
   style nit can land next to each other with no ordering the agent can trust.
4. **No effort or handler routing.** Nothing pairs a finding with "how big is
   the fix, and which app starts it", so every fix begins with a fresh
   decide-and-hand-write step (`edit_plan` vs `patch_apply` vs `web_search` vs
   `notify` for a rotated key) repeated each turn.
5. **Closeout loses the backlog.** `change_scorecard` aggregates finished-change
   gate flags and `change_brief` assembles one change's review packet, but
   neither carries an un triaged backlog forward, so a human in the simulator
   cannot see what is still open and why it was deferred.

`finding_triage` is a deterministic, offline **tab-state finding prioritizer**.
Input: a capped `findings_json` list of
`{source_app, id?, severity?, file?, symbol?, message?, effort?}` rows — or
already-shaped scanner outputs — plus optional `change_brief` / `change_scorecard`
context. It normalizes severity to a fixed 4-level scale, dedupes on a stable
(file, symbol, normalized-message) signature keeping the highest severity and
the union of source apps, scores a fixed `priority = severity_weight × effort_factor`
with a deterministic tie-break, emits capped ranked rows each with a `reason`
and a `handler_hint` (the concrete next app-op), counts by severity/source, a
`top` shortlist bounded by a fix budget, a `clean` flag, and ready-to-paste
`edit_plan` / `patch_apply` / `test_selector` / `web_search` / `notify` /
`task_board` / `change_brief` handoffs. Ops: `triage`, `list`, `clear`. Stdlib
`json`/`re`/`collections`, offline, tab-state, no filesystem/shell/network I/O,
no execution — `file`/`symbol` strings are data only, never resolved, read or
executed. No new shared helper (reuses `apps/_lib/interface`, `apps/_lib/output`).

Distinct from `change_scorecard` (finished-change gate flags, no dedupe/rank/
handlers), `change_brief` (review packet for one change, not a backlog),
`lint_report` / `sast_scan` / `secret_scan` / `complexity_audit` /
`dependency_audit` (single scanners, no cross-source normalization),
`failure_cluster` (groups *test failures* by error signature, not scanner
findings), `hypothesis_ranker` (ranks *causes* of one failure, not fixes),
`bisect_hint` (ranks commits), `test_selector` (picks tests, not fixes) and
`task_board` (stores a checklist, never derives it). Emits params only.

## Manifest sketch (`manifest.py`)

```python
MANIFEST = {
    "app_id": "finding_triage",
    "name": "Finding Triage",
    "description": (
        "Deterministic offline scanner-finding prioritizer for the coding loop: "
        "normalize severity across scanners, dedupe the same finding seen by "
        "several apps, rank by a fixed severity/effort priority into a capped fix "
        "backlog, and emit ready-to-paste edit_plan / patch_apply / test_selector "
        "/ web_search / notify / task_board / change_brief handoffs. Stdlib, tab-state, no I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🗂️",
    "parameters": [
        {"name": "op", "type": "string", "description": "triage|list|clear (default triage).", "required": False, "default": "triage", "enum": ["triage", "list", "clear"]},
        {"name": "name", "type": "string", "description": "Named backlog (default 'default').", "required": False, "default": "default"},
        {"name": "findings_json", "type": "string", "description": "JSON list of {source_app,id?,severity?,file?,symbol?,message?,effort?} (any scanner shape); JSON string accepted.", "required": False, "default": "[]"},
        {"name": "context_json", "type": "string", "description": "Optional change_brief / change_scorecard object for scope context; JSON string accepted.", "required": False, "default": ""},
        {"name": "severity_map", "type": "string", "description": "Optional JSON object overriding the fixed severity aliases (e.g. {\"blocker\":\"critical\"}).", "required": False, "default": ""},
        {"name": "deny_apps", "type": "string", "description": "Comma-separated scanner source_app names to drop before ranking.", "required": False, "default": ""},
        {"name": "max_fix", "type": "integer", "description": "Size of the top shortlist that fits this fix batch (1-20, default 5).", "required": False, "default": 5},
        {"name": "max_findings", "type": "integer", "description": "Max deduped findings emitted (1-60, default 30).", "required": False, "default": 30},
        {"name": "max_chars", "type": "integer", "description": "Per message/reason/hint char cap (1-500, default 200).", "required": False, "default": 200},
        {"name": "agent_id", "type": "string", "description": "State owner (trusted harness id injected by the runner).", "required": False, "default": ""},
        {"name": "state_json", "type": "string", "description": "Capped JSON seed/transplant of the backlog registry; wins over tab state when supplied.", "required": False},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the op ran (a non-empty backlog is a valid result).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "name", "type": "string", "description": "Backlog used/affected.", "required": False},
        {"name": "input_count", "type": "integer", "description": "Raw finding rows consumed.", "required": False},
        {"name": "finding_count", "type": "integer", "description": "Deduped findings after drops/caps.", "required": False},
        {"name": "duplicate_count", "type": "integer", "description": "Rows merged into another finding by signature.", "required": False},
        {"name": "severity_counts", "type": "object", "description": "Counts by fixed severity {critical,high,medium,low} (zeros included).", "required": False},
        {"name": "source_counts", "type": "object", "description": "Counts by source_app after dedupe.", "required": False},
        {"name": "top", "type": "list", "description": "Capped top-max_fix finding rows (the current fix batch).", "required": False},
        {"name": "findings", "type": "list", "description": "Capped ranked [{signature,severity,priority,source_apps,file,symbol,message,reason,handler_hint}] rows.", "required": False},
        {"name": "clean", "type": "boolean", "description": "True when no findings remain after drops.", "required": False},
        {"name": "report", "type": "string", "description": "Compact tab-readable ranked backlog with counts.", "required": False},
        {"name": "edit_hint", "type": "string", "description": "Ready-to-paste edit_plan params for the top finding.", "required": False},
        {"name": "patch_hint", "type": "string", "description": "Ready-to-paste patch_apply params for the top finding's file.", "required": False},
        {"name": "test_hint", "type": "string", "description": "Ready-to-paste test_selector params for tests touching top findings.", "required": False},
        {"name": "verify_hint", "type": "string", "description": "Ready-to-paste web_search params for dependency/CVE verification requests (never a fabricated CVE).", "required": False},
        {"name": "secret_hint", "type": "string", "description": "Ready-to-paste notify params to flag a leaked key for rotation.", "required": False},
        {"name": "task_hint", "type": "string", "description": "Ready-to-paste task_board.add params, one line per top finding.", "required": False},
        {"name": "brief_hint", "type": "string", "description": "Ready-to-paste change_brief params carrying the ranked backlog as risks.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when rows/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on malformed JSON, bad severity override/caps/effort, or unknown op.", "required": False},
        {"name": "agent_id", "type": "string", "description": "Agent owning the backlog (runner-injected).", "required": False},
        {"name": "state_json", "type": "string", "description": "Full capped backlog registry; pass back via state_json for the offline path.", "required": False},
    ],
    "config_schema": [
        {"name": "max_fix", "type": "integer", "label": "Max Fix", "description": "Top shortlist size for one fix batch (1-20).", "required": False, "default": 5},
        {"name": "max_findings", "type": "integer", "label": "Max Findings", "description": "Maximum deduped findings emitted (1-60).", "required": False, "default": 30},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per message/reason/hint char cap (1-500).", "required": False, "default": 200},
    ],
}
```

## Handler plan (`handler.py`)

- Class `FindingTriageHandler(AppHandler)`; imports only
  `core.app.app_manager.AppHandler` and `apps._lib.*` (`interface`, `output`).
  Stdlib `json`/`re`/`collections`. No cross-app imports, no core edits, no
  filesystem/shell/network I/O, no execution — `file`/`symbol` strings are data
  only (never resolved, opened, or run). It only reasons over supplied findings
  and emits params.
- **State:** named backlogs + last triage live in this app's own tab via
  `_update_tabs` (tab-authoritative — no module global, no #115 instance, same
  pattern as `failure_cluster`/`change_brief`); `state_json` is an explicit
  seed/transplant for self-tab read-back. `findings_json` supplies an inline
  batch for a stateless `triage` path; `list` re-reads via the injected context;
  `clear` resets. Harness keys trusted; caps via `ctx.get_app_config`
  (`_app_config_from`) with in-action fallback.
- **Decode & normalize (deterministic):** `findings_json` accepts a JSON string
  or decoded list; a wrapped scanner result object with a `findings`/`issues`/
  `rows` list is also accepted. Every row is scraped for
  `source_app`/`severity`/`file`/`symbol`/`message`/`effort`, text is
  control-char-scrubbed and char-capped, rows with no message and no symbol are
  skipped to a `unresolved` note. Severity aliases are folded by a fixed table
  (`error`/`high`→`high`, `warning`/`medium`→`medium`, `info`/`low`/`note`→`low`,
  `critical`/`blocker`/`leak`/`secret`→`critical`), overridable by a validated
  `severity_map`. Unknown severities default to `medium` with a reason — never a
  guessed `critical`.
- **Dedupe (fixed signature):** `normalized(file) | normalized(symbol or '') |
  slug(normalized(message))` where paths lose leading `./`, line/column numbers
  and hex addresses are stripped, and the message slug keeps word tokens only.
  The lowest-index row is kept; its severity is the max of the merged rows;
  `source_apps` is the sorted union; `duplicate_count` increments per merge.
- **Priority (fixed):** `weight = {critical:16, high:8, medium:4, low:1}`;
  `effort_factor = {small:1.0, medium:0.7, large:0.4}` (default `small` when
  omitted — a cheap fix is assumed, never an inflated effort guess);
  `priority = weight * effort_factor`, rounded to 2 decimals. Ties break by
  severity rank, then `source_app` name, then input order. No timing or model
  output enters the score. `top` is the first `max_fix` rows; `clean` is true
  only when no findings survive.
- **Handler routing (fixed table):** `secret_scan`/leak → `notify` (rotate) +
  `edit_plan`; `sast_scan`/`error_path_audit` → `edit_plan` + `test_selector`;
  `dependency_audit`/`dep_guard` → `web_search` verification request (never a
  fabricated CVE) + `edit_plan`; `lint_report`/`complexity_audit`/
  `dup_code_scan`/`dead_symbol_scan` → `patch_apply` or `edit_plan`;
  `call_site_audit`/`api_diff` → `edit_plan` + `test_selector`; anything else →
  `task_board` with a manual note. Each `handler_hint` is a ready-to-paste param
  payload, never an executed fix.
- **Handoffs:** `edit_hint`/`patch_hint` target the top finding; `test_hint`
  covers tests touching the top findings' files; `verify_hint` is a search
  *request*; `secret_hint` flags a rotated key; `task_hint` adds one board line
  per top finding; `brief_hint` feeds the ranked backlog into `change_brief`
  risks. Never mutates or runs another app.
- **generate_interface:** `interface.build_interface` — header
  `[finding_triage] (label)`, line
  `Findings: <n>  Duplicates: <d>  C/H/M/L: <c>/<h>/<m>/<l>  Top: <max_fix>`,
  capped `<n>. <sev> p=<p> <file>:<symbol> — <message> -> <handler>` rows and
  capped `Next:` lines via `output.truncate_lines` (~50 lines). Empty hint:
  `execute with {"findings_json":[{source_app:"lint_report",severity:"warning",
  file:"a.py",message:"..."},...]}`.
- **get_action_summary:**
  `finding_triage: <op> -> findings=<n> dup=<d> C/H/M/L=<c>/<h>/<m>/<l>`.
- **Safety:** deterministic, tab-state only, read-only on other tabs, stdlib,
  no network/file/shell I/O, no execution, no secrets; bounded rows/chars; never
  mutates or runs another app, never claims a fix is correct or a CVE is real.
  No new shared helper (reuses `interface`/`output`).

## Simulator test steps (observe, don't assert)

1. `python main.py -s` → select agent → install/enable `finding_triage`,
   `lint_report`, `sast_scan`, `secret_scan`, `dependency_audit`,
   `call_site_audit`, `edit_plan`, `patch_apply`, `test_selector`, `web_search`,
   `notify`, `task_board`, `change_brief`.
2. `{"open_app":"finding_triage","params":{}}` → READ header + "provide
   findings_json" hint.
3. `triage` with three findings from `lint_report` (`warning`/`info`/`error`)
   and one from `secret_scan` (`severity=critical`, `message="API key leaked"`)
   → READ `Findings: 4`, `severity_counts` with a critical row, a top row that is
   the secret (p=16.00), `secret_hint` and `edit_hint`; paste `secret_hint` into
   `notify` → READ accepted; paste `edit_hint` into `edit_plan` → READ accepted.
4. Add a second `lint_report` row with the same file/symbol/message but a
   different line number and a `sast_scan` row for the same symbol → `triage` →
   READ `duplicate_count>=2` with those rows merged into one finding whose
   `source_apps` lists both scanners and whose severity is the max.
5. Add a `dependency_audit` finding `severity=high` → READ a `web_search`
   `verify_hint` phrased as a verification request (no fabricated CVE); paste
   into `web_search` → READ accepted.
6. `triage` with `max_fix=1` → READ a one-row `top`, the remaining findings still
   present in `findings`; paste `test_hint` into `test_selector` → READ accepted.
   Paste `task_hint` into `task_board.add` → READ accepted (one line per top
   finding); paste `brief_hint` into `change_brief` → READ accepted.
7. Feed only unknown-severity rows → READ them folded to `medium` with a reason
   (never `critical`); feed an empty `findings_json` → READ `clean=true`, empty
   hints and no errors.
8. Edge/error: malformed `findings_json`/`severity_map`, a bad `effort` value,
   bad `max_fix`/`max_findings`/`max_chars`, unknown op → each READ a clean
   `success=False`; long messages + `max_findings=1`, `max_chars=6` → READ
   `truncated=true`.
9. Seed via `state_json` and `triage` → READ the same ranked backlog as the
   tab-backed path (offline parity); `list` → READ it re-read from the tab;
   `clear` → READ empty; `{"list_tabs":true}` → confirm a single finding_triage
   tab; `{"close_tab":"<id>"}` → close it.

## Owning dept: **dev**

Rationale: it is the missing *prioritization* step of the coding loop, beside the
reproduce/scan/gate/review apps dev already owns — offline, deterministic,
tab-state, stdlib, no I/O (paths are data only), no execution, no new shared
helper, emits params only. Queue rank: **third among the unbuilt dev entries**,
behind `hypothesis_ranker` (ranks the cause of one failure) and `bisect_hint`
(ranks commits that introduced it): those two diagnose *one bug*, this one
schedules *all open findings* into a fix batch — the step the loop currently
improvises on every context rebuild. It does not overlap `change_scorecard`
(finished gate flags), `change_brief` (review packet, not backlog),
`failure_cluster` (test-failure grouping), `hypothesis_ranker` (cause ranking),
`bisect_hint` (commit ranking), `test_selector` (test picking) or `task_board`
(checklist storage, never derives it). Proposed by ideate 2026-11-18.

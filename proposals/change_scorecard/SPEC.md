# Proposal: `change_scorecard` (dev)

Status: accepted by gate (2026-11-18) — built by dept/dev (commit 90e2b8c; dev-check #6693 owned-path advisory on the `tests/sim_observe.py` extension resolved by gate as a non-substantive convention) and merged to main by gate (2026-11-18, merge e0b2621); live in `apps/change_scorecard/`, checked off in `BATCH-QUEUE.md` and listed in README. See `proposals/README.md`.

## Purpose (the weakness)
The coding loop ends with a wall of independent gates and no single verdict.
`test_report` says tests pass, `flaky_detector` says the green is trustworthy,
`test_coverage_map` reports coverage, `lint_report`, `secret_scan`, `diff_review`,
`scope_guard`, `dep_guard` and `api_diff` each emit their own `ok`/`ready`/`clean`/
`safe` flag, and `commit_message` gates only on `secret_ok`. Nothing combines
them into one "is this change actually ready to commit?" answer.

1. **A red gate is lost in the noise.** With 8–10 gate tabs open and context
   rebuilt every turn, the agent reads `test_report.ok=true` and commits while
   a `scope_guard` violation or `api_diff.breaking=true` sits unread in another
   tab. The failure is discovered on the next turn's downstream break.
2. **Each gate is re-interpreted by hand, every turn.** Mapping `ok`/`ready`/
   `clean`/`safe`/`trustworthy_run` field names back to a pass/fail is ad-hoc
   work paid on EVERY turn (VISION.md lens #3), and inconsistent between turns.
3. **No ordering or focus.** Even when several gates fail, nothing says which
   one blocks first or hands a `read_from_file` focus hint to the top concern, so
   the agent fixes gates in random order and re-runs the whole stack.

`change_scorecard` is a deterministic, read-only, tab-state **pre-commit gate
aggregator** for the coding loop: given a capped `results` object mapping gate
name → that gate's own result object (plus an optional flat `gates` list and
`flag_overrides`), normalize each to `pass`/`fail`/`unknown` through a fixed
extraction table, emit capped rows, a `blocking` list, a `ready` flag and a
`<pass>/<total>` score, plus ready-to-paste `commit_message` / `git` /
`read_from_file` next actions. Stdlib `json`/`re`, no execution, no I/O, no
core edits, fully human-observable. It is the coding-loop analogue of
`answer_review` (delivery gate) and `goal_gate` (outcome gate); distinct from
`commit_message` (drafts a message, only `secret_ok`) and from every single gate
it aggregates.

## Manifest sketch (`manifest.py`)
```python
MANIFEST = {
    "app_id": "change_scorecard",
    "name": "Change Scorecard",
    "description": (
        "Read-only pre-commit gate aggregator for the coding loop: normalize a "
        "capped set of gate results (test_report, flaky_detector, lint_report, "
        "secret_scan, diff_review, scope_guard, dep_guard, api_diff, ...) into "
        "pass/fail/unknown rows, a blocking list, a ready flag and a score, with "
        "ready-to-paste commit_message / git / read_from_file next actions. "
        "Stdlib, tab-state, no execution, no I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🧾",
    "parameters": [
        {"name": "op", "type": "string", "description": "score|clear (default score).", "required": False, "default": "score", "enum": ["score", "clear"]},
        {"name": "results", "type": "object", "description": "Object mapping gate name -> that gate's result object, e.g. {\"test_report\":{\"ok\":true},\"flaky_detector\":{\"trustworthy_run\":false},\"scope_guard\":{\"clean\":true}}. Accepts a JSON string too.", "required": False},
        {"name": "gates", "type": "list", "description": "Optional flat list of {name, ok?, status?, detail?} rows for gates not in the extraction table.", "required": False},
        {"name": "flag_overrides", "type": "object", "description": "Optional {gate_name: bool} overrides applied after normalization (for hand-judged gates).", "required": False},
        {"name": "required", "type": "list", "description": "Gate names that must all pass for ready=true. Empty means the built-in required set.", "required": False},
        {"name": "diff_stats", "type": "object", "description": "Optional {files?, additions?, deletions?, subject?} to carry into commit_message_params.", "required": False},
        {"name": "max_gates", "type": "integer", "description": "Max gates scored (1-30).", "required": False, "default": 16},
        {"name": "max_chars", "type": "integer", "description": "Per detail/reason char cap (1-500).", "required": False, "default": 240},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when at least one gate was scored and a scorecard was emitted.", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "gate_count", "type": "integer", "description": "Gates scored.", "required": False},
        {"name": "passed", "type": "integer", "description": "Gates normalized to pass.", "required": False},
        {"name": "failed", "type": "integer", "description": "Gates normalized to fail.", "required": False},
        {"name": "unknown", "type": "integer", "description": "Gates that could not be normalized.", "required": False},
        {"name": "rows", "type": "list", "description": "Capped [{gate,status,detail,reason}] rows, failures first.", "required": False},
        {"name": "blocking", "type": "list", "description": "Capped names of required gates that are fail/unknown, in fixed priority order.", "required": False},
        {"name": "ready", "type": "boolean", "description": "True when every required gate passed (no fail, no unknown, no override=false).", "required": True},
        {"name": "score", "type": "string", "description": "Capped '<passed>/<scored>' scoreboard string.", "required": False},
        {"name": "commit_message_params", "type": "string", "description": "Capped ready-to-paste commit_message params from diff_stats + gate flags.", "required": False},
        {"name": "git_hint", "type": "string", "description": "Capped ready-to-paste git commit hint (with the confirm=true reminder), or a 'not ready' hint listing blockers.", "required": False},
        {"name": "focus_hint", "type": "string", "description": "Capped ready-to-paste read_from_file params from the top failing gate's file/line detail, when present.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when gates/rows/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on empty/malformed results, bad op or bad caps.", "required": False},
    ],
    "config_schema": [
        {"name": "max_gates", "type": "integer", "label": "Max Gates", "description": "Max gates scored (1-30).", "required": False, "default": 16},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per detail/reason cap (1-500).", "required": False, "default": 240},
    ],
}
```

## Handler plan (`handler.py`)
- Class `ChangeScorecardHandler(AppHandler)`; imports only
  `core.app.app_manager.AppHandler` and `apps._lib.*` (`interface`, `output`).
  Stdlib `json`/`re`. No cross-app imports, no core edits, no file/shell/network
  I/O, no test execution, no git operations.
- **State:** last scorecard echoed into this app's own tab via `_update_tabs`
  (tab-authoritative — no new `#115` global); `op=clear` resets. Harness keys
  trusted (#107); caps via `ctx.get_app_config` with in-action fallback.
- **Input:** decode `results` from a JSON string or object; merge the optional
  flat `gates` list (`{name, ok?, status?, detail?}`); cap to `max_gates` (keep
  required gates first when over cap). Char-cap every detail/reason. Apply
  `flag_overrides` last. Empty/malformed input, bad op or bad caps → clean
  `success=False`, state unchanged.
- **Extraction table (fixed, documented in code):** normalize each gate's
  own flag into `pass`/`fail` — `test_report.ok`, `flaky_detector.trustworthy_run`,
  `lint_report.ok`, `secret_scan.ok`, `diff_review.ready`, `scope_guard.clean`,
  `dep_guard.clean`, `api_diff.safe`, `assertion_audit.trustworthy`,
  `test_coverage_map.ok?` (absent → unknown), `error_path_audit.clean?`
  (absent → unknown), plus a generic `ok`/`ready`/`clean`/`safe`/`pass` fallback
  for unlisted gates. Missing or non-bool flag → `unknown` with a reason, never
  a guessed pass. A built-in required set =
  `{test_report, flaky_detector, lint_report, secret_scan, diff_review,
  scope_guard, dep_guard, api_diff}` used when `required` is empty.
- **Rows & flags:** sort failures first, then unknown, then pass, by fixed gate
  priority; cap at `max_rows`. `blocking` = required gates that are fail/unknown
  (or override=false) in that priority order. `ready` = no blocking. `score` =
  `<passed>/<scored>`. `success=True` even when not ready (a red scorecard is a
  valid finding). A `detail` carrying `file`/`line` (or `path`/`line`) feeds
  `focus_hint`.
- **Ready-to-paste next actions:**
  - `commit_message_params` = `{"diff_text":<optional>,"files":<diff_stats.files>,
    "additions":...,"deletions":...,"secret_ok":<secret_scan pass>}` (the shape
    `commit_message` accepts); emitted even when not ready, with a note that the
    message is premature.
  - `git_hint` = a capped `git commit -m "<subject>"` reminder including
    `confirm=true` ONLY when `ready`; otherwise "not ready: <blocking>" with no
    commit suggestion.
  - `focus_hint` = `{"path":<file>,"line":<line>,"offset":0,"max_chars":2000}`
    (the shape `read_from_file` accepts) from the top blocking gate that
    supplied a file/line; empty with a hint when none.
- **generate_interface:** `interface.build_interface` — header
  `[change_scorecard] (label)`, `Gates: <n>  Pass: <p>  Fail: <f>  Unknown: <u>
  Ready: <bool>`, `Score: <score>`, capped `<status> <gate> — <detail>` rows and
  a capped `Next:` line via `output.truncate_lines` (~50 lines). Empty hint:
  `execute with {"op":"score","results":{"test_report":{"ok":true},"secret_scan":{"ok":true}}}`.
- **get_action_summary:** `change_scorecard: <op> -> gates=<n> pass=<p> fail=<f> ready=<bool>`.
- **Safety:** deterministic, tab-state only, read-only on other tabs, no
  execution, no git/files/shell/network I/O, no secrets; bounded gates/rows/
  chars; never mutates another tab. No new shared helper (reuses
  `interface`/`output`).

## Simulator test steps (observe, don't assert)
1. `python main.py -s` → select agent → install/enable `change_scorecard`,
   `commit_message`, `read_from_file`, `git`.
2. `{"open_app":"change_scorecard","params":{}}` → READ header + "score" hint.
3. Score an all-green set (test_report ok, flaky trustworthy, lint ok, secret ok,
   diff ready, scope clean, dep clean, api safe) → READ `Gates: 8 Pass: 8
   Fail: 0 Ready: yes`, `Score: 8/8`, empty `blocking`, a `commit_message_params`
   and a `git_hint` carrying the confirm reminder.
4. Flip `scope_guard.clean=false` and `api_diff.safe=false` → READ `Ready: no`,
   `blocking=[scope_guard, api_diff]` in priority order, failures listed first,
   a "not ready" `git_hint` with NO commit suggestion, and a `focus_hint` if a
   detail carried file/line.
5. Paste `commit_message_params` into `commit_message` → READ a drafted message;
   paste `focus_hint` into `read_from_file` → READ the blocking file's window.
6. Set `flaky_detector.trustworthy_run=false` on an otherwise green test_report →
   READ `fail=[flaky_detector]` and `ready=false` (a lucky green does not pass).
7. Unknown path: omit `api_diff` / supply a gate with no recognized flag → READ
   `unknown` count, that gate in `blocking` (required) or not (optional), and a
   reason — never a guessed pass.
8. `flag_overrides={"secret_scan":false}` → READ that gate flip to fail and
   `ready=false`; custom `required=["test_report"]` → READ readiness keyed only
   to that gate.
9. Caps/edges: 20 gates with `max_gates=16` → READ `truncated=true` with
   required gates retained; a flat `gates:[{name,ok,detail}]` row → READ it scored.
10. Error paths: empty `results`, malformed JSON, `{"op":"nope"}` → each READ a
    clean `success=False`; `{"op":"clear"}` → READ empty.
11. `{"list_tabs":true}` → confirm a single scorecard tab; `{"close_tab":"<id>"}` → close it.

## Owning dept: **dev**
Rationale: it is a pure analysis/gate layer for the coding loop, stdlib-only,
tab-state, no execution, no I/O, no new shared helper, and it consumes the flag
shapes dev's own gates already emit. Queue rank: **first in the dev queue** —
dev is fully built/idle (last build `flaky_detector`) and every existing app
judges one gate, so a red gate in an unread tab is committed and the same
normalization is re-derived every turn (VISION.md lens #3); one scorecard turns
the whole stack into a single human-inspectable pass/fail with a commit hand-off.
It is the coding-loop analogue of `answer_review` and `goal_gate`; it does not
overlap `commit_message` (message drafting with one flag),
`branch_gate` (conditional routing) or any single gate it aggregates.

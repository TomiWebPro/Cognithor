# Proposal: `patch_sketch` (dev)

Status: accepted by gate (2026-11-18) — built by dept/dev (commit cbe849c) and merged to main by gate (2026-11-18); live in `apps/patch_sketch/`, checked off in `BATCH-QUEUE.md` and listed in README. See `proposals/README.md`.

## Purpose (the weakness)
The coding loop now diagnoses and verifies well: `traceback_explain` finds the
failing `file:line`, `bug_repro` turns it into a runnable repro sketch,
`edit_plan` orders the read/edit/verify steps, and `patch_apply` applies a
*reviewed* unified diff. What is missing is the step between diagnosis and
apply — **authoring the fix itself**. Concretely, agents:

1. **Re-derive the edit by hand every turn.** `bug_repro` stops at a repro
   snippet and `edit_plan` lists "edit_def: change this function"; neither
   produces the actual replacement. The agent improvises the new code in its
   own turn, so the same fix is written differently each time context is
   rebuilt (VISION.md lens #3 — wasted tokens paid EVERY turn).
2. **Lose the link between diagnosis and edit.** Nothing checks that the diff
   being applied targets the failing line and the enclosing function
   `traceback_explain`/`bug_repro` identified, so a plausible-looking patch can
   miss the actual fault, pass `lint_report`/`diff_review`, and ship broken.
3. **Have no human-inspectable fix sketch.** A person stepping into the
   simulator sees the diagnosis tab and the patch_apply tab but no compact
   "here is the proposed hunk, here is its risk, here is the test to add"
   view — exactly where composed coding loops go wrong.

`patch_sketch` is a deterministic, read-only **fix-sketch builder**: from a
`bug_repro`/`traceback_explain`-shaped diagnosis plus bounded source (inline or
a path-guarded read), locate the focus function, and emit an **inert** unified
diff sketch (hunk header + context + failing line + `TODO: replacement`), a
capped `concerns` list (behavior-change risks), and ready-to-paste
`test_scaffold`, `patch_apply` and `read_from_file` params. A concrete
`replacement` supplied by the human/agent flips `ready=true`; without it the
sketch is an honest TODO template. It never executes, writes, or applies
anything — it is deliberately upstream of `patch_apply`, which applies the
reviewed diff. Stdlib only, tab-state, fully human-observable in the simulator.

## Manifest sketch (`manifest.py`)
```python
MANIFEST = {
    "app_id": "patch_sketch",
    "name": "Patch Sketch",
    "description": (
        "Read-only coding-loop fix-sketch builder: from a bug_repro/"
        "traceback_explain diagnosis + bounded source, emit an inert unified "
        "diff sketch with TODO replacement, risk concerns and ready-to-paste "
        "test_scaffold/patch_apply params. Never executes or writes."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🩹",
    "parameters": [
        {"name": "op", "type": "string", "description": "build|clear (default build).", "required": False, "default": "build", "enum": ["build", "clear"]},
        {"name": "diagnosis_json", "type": "object", "description": "bug_repro/traceback_explain result as object or JSON string (exception_type, focus, function, failing_line, message, source).", "required": False},
        {"name": "exception_type", "type": "string", "description": "Fallback exception type when diagnosis_json is not given.", "required": False},
        {"name": "focus", "type": "string", "description": "Fallback 'file:line' focus when diagnosis_json is not given.", "required": False},
        {"name": "function", "type": "string", "description": "Fallback enclosing function name.", "required": False, "default": "<module>"},
        {"name": "source", "type": "string", "description": "Inline source text (preferred offline path).", "required": False},
        {"name": "path", "type": "string", "description": "Path-guarded .py file to read a bounded focus window from when source is absent.", "required": False},
        {"name": "focus_line", "type": "integer", "description": "1-based failing line; overrides the one parsed from focus.", "required": False},
        {"name": "replacement", "type": "string", "description": "Concrete replacement line(s) supplied by the agent/human; when present the sketch is ready=true.", "required": False},
        {"name": "context_lines", "type": "integer", "description": "Context lines around the focus in the hunk (default 3).", "required": False, "default": 3},
        {"name": "target_file", "type": "string", "description": "a/b file label for the sketch header (defaults to the focus file).", "required": False},
        {"name": "style", "type": "string", "description": "unified|pytest (sketch wrapper hint; default unified).", "required": False, "default": "unified", "enum": ["unified", "pytest"]},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when a diagnosis+source pair produced a sketch (an unready TODO sketch is valid).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "exception_type", "type": "string", "description": "Exception type carried from the diagnosis.", "required": False},
        {"name": "focus", "type": "string", "description": "file:line in function of the targeted frame.", "required": False},
        {"name": "function", "type": "string", "description": "Enclosing function/method name.", "required": False},
        {"name": "failing_line", "type": "string", "description": "Capped source text of the line the hunk replaces.", "required": False},
        {"name": "sketch", "type": "string", "description": "Capped inert unified diff sketch (---/+++/@@/context/-old/+TODO or +replacement).", "required": False},
        {"name": "hunks", "type": "list", "description": "Capped [{header, old_line, lines}] hunk rows.", "required": False},
        {"name": "ready", "type": "boolean", "description": "True only when a concrete replacement was supplied (no TODO marker).", "required": True},
        {"name": "concerns", "type": "list", "description": "Capped [{kind, reason, hint}] behavior-change risks to review before apply.", "required": False},
        {"name": "read_params", "type": "string", "description": "Ready-to-paste read_from_file params for the focus window.", "required": False},
        {"name": "test_params", "type": "string", "description": "Ready-to-paste test_scaffold params for a raises/regression case at the focus function.", "required": False},
        {"name": "patch_params", "type": "string", "description": "Ready-to-paste patch_apply params carrying the sketch (fill the TODO before a real apply).", "required": False},
        {"name": "repro_params", "type": "string", "description": "Ready-to-paste bug_repro params when diagnosis input was missing (empty otherwise).", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when source/hunks/text were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on malformed diagnosis, no source, bad focus line, SyntaxError or path denial.", "required": False},
    ],
    "config_schema": [
        {"name": "max_source_lines", "type": "integer", "label": "Max Source Lines", "description": "Max source lines parsed/read (1-400).", "required": False, "default": 120},
        {"name": "max_context", "type": "integer", "label": "Max Context Lines", "description": "Hunk context lines per side (0-20).", "required": False, "default": 3},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per snippet/concern char cap (1-1000).", "required": False, "default": 500},
    ],
}
```

## Handler plan (`handler.py`)
- Class `PatchSketchHandler(AppHandler)`; imports only
  `core.app.app_manager.AppHandler` and `apps._lib.*` (`interface`, `output`,
  `path_guard` for the optional file read). Stdlib `ast` (parse only, never
  execute), `json`, `re`. No cross-app imports, no core edits, no writes, no
  shell, no network.
- **State:** the last sketch is echoed into this app's own tab via
  `_update_tabs` (tab-authoritative — no new `#115` global); `op=clear` resets.
  Harness keys (`agent_id`, `_app_config`) are trusted/injected (#107); caps
  come from `ctx.get_app_config` with an in-action fallback.
- **Input:** `diagnosis_json` decoded from a JSON string or object; accept
  `bug_repro` keys (`exception_type`, `focus`, `function`, `failing_line`,
  `source`) and `traceback_explain` keys (`exception_type`, `frames`,
  `focus`), with inline `exception_type`/`focus`/`function` fallbacks. When no
  diagnosis at all is supplied, still succeed with `ready=false`, an empty
  sketch and a `repro_params` hint pointing at `bug_repro` — never fabricate a
  fix from nothing. Require source (inline `source` preferred, else a
  path-guarded `path` read via `apps/_lib/path_guard.resolve_fs_path`), a
  bounded window around `focus_line`, and char caps.
- **Build (the core):** with `ast.parse` (never `exec`) locate the innermost
  function spanning `focus_line` (fallback `<module>`), take the source line at
  that focus as `failing_line`, and emit an inert unified-diff sketch:
  `--- a/<target_file>`, `+++ b/<target_file>`,
  `@@ -<start>,<n> +<start>,<m> @@ <function>`, up to `max_context` context
  lines, then `-<failing_line>` and either `+<replacement line(s)>` (when a
  concrete replacement was given) or `+TODO: replacement for <function>`.
  Store the hunk as a capped row. `ready = bool(non-empty replacement)`; the
  TODO form is always `ready=false`. `style=pytest` adds a commented
  `pytest.raises(<exception_type>)` regression hint line, still inert.
- **Concerns (deterministic heuristics):** flag e.g. `public signature change
  -> re-check with call_site_audit` (replacement contains `def `), `guard clause
  added -> add a boundary case with test_scaffold` (replacement contains
  `if not`/`raise`), `broad except -> narrow the exception type` (replacement
  contains `except Exception`), `TODO left -> fill before patch_apply`
  (unready sketch). Each concern is a capped `{kind, reason, hint}` row.
- **Ready-to-paste hand-offs:** `read_params` = `read_from_file` params for the
  focus window; `test_params` = `test_scaffold` params for a raises/regression
  case at the focus function and exception type; `patch_params` =
  `patch_apply` params (`dry_run=true`) carrying the sketch; `repro_params` =
  `bug_repro` params when diagnosis was missing.
- **generate_interface:** `interface.build_interface` — header
  `[patch_sketch] (label)`, `Focus: <focus> in <function>`, `Ready: <bool>`,
  the capped sketch (fenced), a `Concerns: n` line, then capped concern rows and
  the hand-off hints; cap ~50 lines via `output.truncate_lines`. Empty hint:
  `execute with {"op": "build", "diagnosis_json": <bug_repro result>, "source": "..."}`.
- **get_action_summary:** `patch_sketch: <op> -> <focus> ready=<bool> concerns=<n>`.
- **Safety:** parse-only (never executes emitted or source code), no writes,
  no shell, no network, no secrets; path-guarded reads only; bounded
  source/hunks/concerns/chars. Emitted diff is inert and never applied by this
  app. No new shared helper (reuses `path_guard`/`interface`/`output`).

## Simulator test steps (observe, don't assert)
1. `python main.py -s` → install/enable `patch_sketch`, `patch_apply`,
   `bug_repro`, `test_scaffold`.
2. `{"open_app": "patch_sketch", "params": {}}` → READ header and the "build"
   hint.
3. `{"command": "execute", "app_id": "patch_sketch", "action": {"op": "build", "diagnosis_json": {"exception_type":"IndexError","focus":"demo.py:4","function":"pick","failing_line":"    return items[3]"}, "source": "def pick(items):\n    if not items:\n        return None\n    return items[3]\n"}}`
   → READ `Focus: demo.py:4 in pick`, `Ready: false`, the inert hunk with
   `-    return items[3]` and `+TODO: replacement for pick`, plus a concern and
   `patch_params` carrying the TODO sketch.
4. Supply the fix: `{"op":"build","diagnosis_json":<same>,"source":<same>,
   "replacement":"    return items[-1] if items else None"}` → READ
   `Ready: true`, the `+` line now concrete, and `patch_params` with the
   concrete diff.
5. Paste `test_params` into `test_scaffold` → READ a raises/boundary skeleton
   for `pick`; paste `patch_params` into `patch_apply` (dry-run) → READ a
   would-apply result for the sketch.
6. No-diagnosis path: `{"op":"build","source":"x = 1\n"}` → READ `Ready: false`,
   empty sketch and a `repro_params` hint (no fabricated fix).
7. Error paths: malformed `diagnosis_json`, a `path` outside the allowed roots
   (`/etc/passwd`), and a `focus_line` beyond the source → each READ a clean
   `success=False` error.
8. `{"op": "clear"}` → READ empty; `{"list_tabs": true}` → confirm a single
   sketch tab; `{"close_tab": "<id>"}` → close it.

## Owning dept: **dev**
Rationale: it is the missing authoring edge of the coding loop beside
`bug_repro` (repro), `edit_plan` (ordered steps) and `patch_apply` (apply) —
stdlib, path-guarded reads only, tab-state, no writes, no new shared helper.
Queue rank: **first in the dev queue** — dev is fully built/idle (last build
`assertion_audit`) and every existing dev app locates, diagnoses, authors a
test, or gates a *finished* diff, so the fix itself is still improvised from
scratch each turn. This closes diagnosis → edit with an inspectable diff
sketch and a direct hand-off to `patch_apply`.

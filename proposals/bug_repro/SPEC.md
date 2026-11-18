# Proposal: `bug_repro` (dev)

Status: accepted by gate (2026-11-18) — built by dept/dev and merged to main by gate (2026-11-18, dev-check #6502 PASS); live in `apps/bug_repro/`, checked off in `BATCH-QUEUE.md` and listed in README. See `proposals/README.md`.

## Purpose (the weakness)
The coding loop diagnoses failures but never *reproduces* them.

1. **`traceback_explain` stops at the failing line.** It parses the exception
   type/message and capped frames, focuses the deepest frame and emits a
   `read_from_file` hint. That answers "where did it break?", not "what is the
   smallest input that breaks it?" — the agent still stops there.
2. **`test_scaffold` authors from a signature, not from a failure.** Its
   `raises` cases use `TODO: expected` placeholders; it has no access to the
   actual exception message or the failing statement, so the skeleton does not
   encode the concrete bug.
3. **`python_sandbox` executes whatever the agent improvises.** With no repro
   builder the agent re-types the whole function with guessed arguments, or
   re-runs the entire test suite to see the failure again — re-deriving the
   same setup every turn (VISION.md lens #3) and burning sandbox budget.
4. **No shrink / isolate signal.** Nothing tells the agent which locals in the
   failing line must be supplied, which can be stubbed from literals, or which
   surrounding lines can be dropped, so the "minimal" repro is usually the
   whole file.

`bug_repro` is a read-only, deterministic **reproduction-sketch builder** for
the coding loop: from a `traceback_explain`-shaped result (exception type,
message, frames with file/line/func/source_line) plus bounded source (inline or
a path-guarded read), it finds the enclosing function of the focus frame with
`ast` (parse only, never execute), extracts its signature and failing statement,
infers stub argument values from the exception message and source literals, and
emits a capped, inert repro snippet with `TODO` placeholders for unknowns, a
`needs` list, ready-to-paste `python_sandbox` / `read_from_file` /
`test_scaffold` params, and `shrink_hints`. `ready=true` only when every input
has a concrete stub. It never runs the code it emits. Stdlib `ast`/`json`/`re`,
path-guarded reads only, tab-state, fully human-observable in the simulator.

Distinct from `traceback_explain` (parses a traceback, no repro), `test_scaffold`
(signature→test skeleton, no runtime evidence), `python_sandbox` (executes,
does not build), `read_from_file` (raw window, no analysis) and `change_impact` /
`call_site_audit` (pre-edit callers, not a failing run).

## Manifest sketch (`manifest.py`)
```python
MANIFEST = {
    "app_id": "bug_repro",
    "name": "Bug Repro",
    "description": (
        "Read-only reproduction-sketch builder for the coding loop: from a "
        "traceback_explain-shaped result plus bounded source (inline or "
        "path-guarded), find the focus function via AST (no execution), infer "
        "stub argument values from the exception message and source literals, "
        "and emit an inert repro snippet with TODO placeholders, a needs list, "
        "ready-to-paste python_sandbox/read_from_file/test_scaffold params and "
        "shrink hints. Never executes the emitted code."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🧪",
    "parameters": [
        {"name": "op", "type": "string", "description": "build|clear (default build).", "required": False, "default": "build", "enum": ["build", "clear"]},
        {"name": "traceback_json", "type": "string", "description": "traceback_explain-shaped JSON: {exception_type, message?, frames:[{file?,line,func?,source_line?}], focus_index?}. A decoded object is also accepted.", "required": False},
        {"name": "exception_type", "type": "string", "description": "Fallback exception type when traceback_json is absent (requires source + line).", "required": False, "default": ""},
        {"name": "message", "type": "string", "description": "Fallback exception message when traceback_json is absent.", "required": False, "default": ""},
        {"name": "source", "type": "string", "description": "Inline source text of the focus file (optional; used instead of path).", "required": False},
        {"name": "path", "type": "string", "description": "Path-guarded file to read a bounded window around the focus line instead of inline source.", "required": False},
        {"name": "line", "type": "integer", "description": "Fallback 1-based failing line when no frames are supplied (1-100000).", "required": False, "default": 0},
        {"name": "focus_index", "type": "integer", "description": "0-based frame to reproduce; default = deepest frame.", "required": False, "default": -1},
        {"name": "style", "type": "string", "description": "bare|pytest — bare emits a plain try/except snippet for python_sandbox; pytest emits a test_raises-shaped sketch (default bare).", "required": False, "default": "bare", "enum": ["bare", "pytest"]},
        {"name": "max_source_lines", "type": "integer", "description": "Max source lines parsed/read (1-400).", "required": False, "default": 120},
        {"name": "max_stubs", "type": "integer", "description": "Max stub/needs entries (1-30).", "required": False, "default": 12},
        {"name": "max_chars", "type": "integer", "description": "Per snippet/hint char cap (1-1000).", "required": False, "default": 500},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when a traceback/source pair was parsed and a sketch built (an unready sketch is valid).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "exception_type", "type": "string", "description": "Exception type used in the sketch.", "required": False},
        {"name": "message", "type": "string", "description": "Exception message used for stub inference (capped).", "required": False},
        {"name": "focus", "type": "string", "description": "file:line in func of the reproduced frame, or empty.", "required": False},
        {"name": "function", "type": "string", "description": "Enclosing function/method name, or '<module>'.", "required": False},
        {"name": "failing_line", "type": "string", "description": "Capped source text of the failing statement.", "required": False},
        {"name": "code", "type": "string", "description": "Capped inert repro snippet (never executed by this app).", "required": False},
        {"name": "stubs", "type": "object", "description": "Inferred {name: literal} stub values (JSON-serializable literals only).", "required": False},
        {"name": "needs", "type": "list", "description": "Capped [{name, reason, value_hint}] entries with no concrete stub.", "required": False},
        {"name": "ready", "type": "boolean", "description": "True when every needed input has a concrete stub (no TODO placeholders).", "required": True},
        {"name": "read_params", "type": "string", "description": "Ready-to-paste read_from_file params for the focus source, or empty.", "required": False},
        {"name": "sandbox_params", "type": "string", "description": "Ready-to-paste python_sandbox params carrying the repro code, or a fill-TODO hint.", "required": False},
        {"name": "scaffold_params", "type": "string", "description": "Ready-to-paste test_scaffold raises-case params for this function/exception, or empty.", "required": False},
        {"name": "shrink_hints", "type": "list", "description": "Capped short suggestions for lines/locals that can be dropped or stubbed.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when frames/source/lines/stubs/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Error on malformed traceback, no frames/source, SyntaxError, invalid focus_index/style or path denial.", "required": False},
    ],
    "config_schema": [
        {"name": "max_source_lines", "type": "integer", "label": "Max Source Lines", "description": "Max source lines parsed/read (1-400).", "required": False, "default": 120},
        {"name": "max_stubs", "type": "integer", "label": "Max Stubs", "description": "Max stub/needs entries (1-30).", "required": False, "default": 12},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per snippet/hint char cap (1-1000).", "required": False, "default": 500},
    ],
}
```

## Handler plan (`handler.py`)
- Class `BugReproHandler(AppHandler)`; imports only
  `core.app.app_manager.AppHandler` and `apps._lib.*` (`interface`, `output`,
  `path_guard` for the optional file read). No cross-app imports, no core edits,
  no I/O writes, no network, no execution of emitted code.
- **Input:** `traceback_json` decoded from a JSON string or object; validate
  `exception_type` non-empty and `frames` a non-empty list of dicts with an
  integer `line`. `focus_index=-1` means the deepest frame; an out-of-range
  index is a clean error. The inline fallbacks (`exception_type`/`message`/
  `line`) are accepted when no traceback is given, but still require source.
  `op=clear` resets the tab.
- **Source acquisition:** prefer inline `source`; else read `path` with
  `apps/_lib/path_guard.resolve_fs_path` + a bounded window around the focus
  line (`line - max_source_lines//2` … `line + max_source_lines//2`, clamped).
  A denied/missing/oversized path is a clean `success=False` error.
- **AST analysis (parse only):** `ast.parse` the bounded source (SyntaxError →
  clean error). Walk top-level and nested `FunctionDef`/`AsyncFunctionDef` nodes
  (and class methods) whose `lineno..end_lineno` span the focus line; pick the
  innermost. Collect positional/keyword-only arg names, capped defaults that
  are literal constants, and the raw text of the failing statement
  (`source_lines[line-1]`, capped). If no function spans the line, use
  `function="<module>"` and the module-level statement.
- **Stub inference** (deterministic, capped at `max_stubs`), in priority order:
  (1) literal defaults from the signature; (2) quoted strings / numbers / booleans /
  `None` from the exception message (`ValueError: bad input 'x'` → `'x'`;
  `ZeroDivisionError: division by zero` → divisor `0`; `IndexError: list index
  out of range` → `[]` + an out-of-range index); (3) literal constants named in
  the failing statement matched to argument names. Anything unresolved becomes
  a `needs` row `{name, reason, value_hint}` and a `TODO: <name>` placeholder.
  Numeric coercion is guarded against NaN/inf. `ready = (no needs)`.
- **Code emission:** `code` defines the needed names / calls the function with
  stub args inside `try: … except <ExceptionType> as e: traceback.print_exc()`
  (for `style=pytest`, a `pytest.raises(<ExceptionType>)` test-shaped sketch).
  The snippet is a *string output only* — this app never passes it to an
  interpreter. `sandbox_params` is a ready-to-paste `python_sandbox.code` sketch
  when `ready`, else a "fill the TODOs first" hint. `read_params` points at the
  focus file/line; `scaffold_params` points at `test_scaffold` with a `raises`
  case and the function signature. `shrink_hints` are derived from the failing
  statement (drop unreferenced locals, replace long literals with stubs).
- **Output shaping:** all lists/chars capped; `truncated` set when any cap bites;
  an unready sketch is still `success=true` (a valid finding).
- **State / echo:** last result echoed into this app's own tab via `_update_tabs`
  under the same `_tab_label` (the `traceback_explain`/`edit_plan` pattern) so a
  human can read the sketch after the context rebuild; harness keys trusted
  (#107); caps via `ctx.get_app_config` with in-action fallback.
- **generate_interface:** `interface.build_interface` — header
  `[bug_repro] (label)`, `Exception: <type>  Focus: <file:line in func>  Ready: <bool>`,
  capped `Needs:` rows, a capped `Repro:` preview of `code`, and capped
  `Next:`/`Shrink:` lines via `output.truncate_lines` (~50 lines). Empty hint:
  `{"traceback_json":"<traceback_explain result>"}`.
- **get_action_summary:** `bug_repro: ready=<bool> needs=N focus=<file:line>`.
- **Safety:** deterministic, read-only, stdlib only; path-guarded reads only,
  no writes, no network, no execution, no secrets; bounded
  frames/source/stubs/chars; never mutates another tab. No new shared helper
  (reuses `interface`/`output`/`path_guard`).

## Simulator test steps (observe, don't assert)
1. `python main.py -s` → select agent → install/enable `bug_repro`.
2. `{"open_app":"bug_repro","params":{}}` → READ header + "Not executed yet" hint.
3. Feed a `traceback_explain`-shaped `ValueError: bad input 'x'` with one frame and
   inline `source` defining `def inner(value): return int(value)` → READ
   `Exception: ValueError`, `Focus: <file>:<line> in inner`,
   `Ready: yes`, a `Repro:` snippet calling `inner('x')` inside try/except, and
   `sandbox_params` carrying it.
4. Paste `sandbox_params` into `python_sandbox` → READ the same `ValueError`
   reproduced (the sketch is runnable), confirming the hand-off is real.
5. `IndexError: list index out of range` on `return items[3]` → READ `stubs`
   with `items=[]` and an out-of-range index inferred, `Ready: yes`, and a
   `Shrink:` hint.
6. A function whose argument name never appears in the message/source → READ a
   `needs` row with a `TODO` placeholder, `Ready: no`, and a "fill TODOs first"
   `sandbox_params` hint.
7. Supply `path` to a working-dir `.py` file → READ source read via the path
   guard and a sketch built; `{"path":"/etc/passwd"}` → READ a clean
   `success=False` path-guard denial.
8. `{"focus_index":0}` on a 3-frame traceback → READ focus switching to frame 0
   (and the deeper frame is no longer the focus); `{"style":"pytest"}` → READ a
   `pytest.raises(ValueError)` shaped sketch and populated `scaffold_params`.
9. `{"traceback_json":"not json"}`, frames missing `line`, syntax-error source,
   `{"focus_index":99}`, `{"style":"nope"}` → READ clean `success=False`
   errors; `{"max_source_lines":5}` → READ `truncated=true`; `{"op":"clear"}`
   → READ header reset.
10. `{"list_tabs":true}` → confirm a single repro tab; `{"close_tab":"<id>"}` →
    close loop.

## Owning dept: **dev**
Rationale: it is the missing *reproduction* primitive of the coding loop, beside
`traceback_explain` (diagnose) → `python_sandbox` (run) → `test_report`
(verify): it converts the diagnosis into the smallest runnable input those tools
need, so agents stop re-deriving test setup from the failing line every turn.
Stdlib AST-only, tab-state, no I/O, no new shared helper; no execution of emitted
code. Queue rank: **first in the dev queue** — dev is fully built/idle (last
build `error_path_audit`) and no tool bridges diagnosis to reproduction, so every
failure is re-set-up by hand in `python_sandbox`. Distinct from all existing dev
apps — none builds a repro from a runtime failure.

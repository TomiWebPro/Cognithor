# Proposal: `test_scaffold` (dev)

Status: accepted by gate (2026-11-17) — built by dept/dev (commit c8e1462) and merged to main by gate (2026-11-18); live in `apps/test_scaffold/`, queued in `queues/dev.md` and `BATCH-QUEUE.md`. See `proposals/README.md`.

## Purpose (the weakness)
The coding loop has strong *verification* and *gate* apps but no
**test-authoring** app. `test_selector` picks which existing tests to run,
`test_report` reads their output, `traceback_explain` diagnoses a failure,
`python_sandbox`/`terminal` execute, and `diff_review`/`scope_guard`/
`call_site_audit`/`commit_message` gate the change. The gap is the step before
all of those: when an agent adds or changes a function, it must **write the
test skeleton itself** every turn:

1. **Tests are improvised each turn.** A small model re-derives the test file
   from the signature on the fly, usually covering only the happy path, missing
   `None`/empty, boundary and raises cases, and producing inconsistent naming.
   With the context rebuilt each turn (VISION.md lens #3), that improvised
   scaffolding is both costly and unreliable.
2. **The outline already has the inputs but nothing consumes them.**
   `code_outline` emits an AST symbol map (classes/functions/methods +
   signatures + line numbers), yet no app turns a signature into a focused
   `pytest`/`unittest` skeleton. The agent re-opens the file and re-reads the
   signature by hand.
3. **No inspectable scaffold in the simulator.** A human stepping through the
   loop sees "function changed" but no compact, human-readable test skeleton
   with a ready-to-paste `write_to_file` step, so the human cannot step into
   the agent's shoes and adjust the cases before they run.

`test_scaffold` is a read-only, deterministic **test-skeleton generator**: given
a capped `code_json` symbol list (the shape `code_outline` emits) or a single
`signature` string, plus a framework and a set of case kinds, emit bounded
inert test code with placeholders (`TODO: arrange` / `TODO: expected`), a
`{symbol, case, code}` case list, a `coverage_hint` and a ready-to-paste
`write_to_file` params sketch. It never writes a file or executes anything —
the agent fills placeholders, writes, then uses `python_sandbox` →
`test_report`. Tab-state, stdlib-only, fully human-observable in the simulator.
Distinct from `test_selector` (chooses existing tests) and `test_report`
(parses results). No I/O, no new shared helper.

## Manifest sketch (`manifest.py`)
```python
MANIFEST = {
    "app_id": "test_scaffold",
    "name": "Test Scaffold",
    "description": (
        "Read-only deterministic test-skeleton generator for the coding loop: "
        "from a code_outline symbol list or a single signature, emit bounded "
        "inert pytest/unittest test code with placeholders, a case list and a "
        "ready-to-paste write_to_file params sketch. Never writes or executes. "
        "Offline, stdlib, no I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🧪",
    "parameters": [
        {"name": "op", "type": "string", "description": "scaffold|clear (default scaffold).", "required": False, "default": "scaffold", "enum": ["scaffold", "clear"]},
        {"name": "code_json", "type": "string", "description": "JSON list of symbols {name, signature?, params?, kind?, file?, line?} (code_outline shape).", "required": False},
        {"name": "symbol", "type": "string", "description": "Single function name when code_json is omitted.", "required": False, "default": ""},
        {"name": "signature", "type": "string", "description": "Single signature string (e.g. 'def f(a, b=2)') when code_json is omitted.", "required": False, "default": ""},
        {"name": "framework", "type": "string", "description": "pytest|unittest (default pytest).", "required": False, "default": "pytest", "enum": ["pytest", "unittest"]},
        {"name": "cases", "type": "list", "description": "Case kinds to emit: happy|none_empty|boundary|raises (default all four).", "required": False, "default": ["happy", "none_empty", "boundary", "raises"]},
        {"name": "class_name", "type": "string", "description": "Optional unittest test class name (default Test<Symbol>).", "required": False, "default": ""},
        {"name": "max_symbols", "type": "integer", "description": "Max symbols scaffolded (1-20).", "required": False, "default": 10},
        {"name": "max_cases", "type": "integer", "description": "Max cases emitted (1-80).", "required": False, "default": 40},
        {"name": "max_chars", "type": "integer", "description": "Per test-code char cap (max 2000).", "required": False, "default": 800},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when a scaffold pass completed.", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "framework", "type": "string", "description": "Framework used.", "required": False},
        {"name": "symbol_count", "type": "integer", "description": "Symbols scaffolded.", "required": False},
        {"name": "case_count", "type": "integer", "description": "Cases emitted.", "required": False},
        {"name": "cases", "type": "list", "description": "Capped [{symbol, case, code}] case rows.", "required": False},
        {"name": "test_code", "type": "string", "description": "Bounded, inert test code with TODO placeholders.", "required": False},
        {"name": "coverage_hint", "type": "string", "description": "Which case kinds were emitted / skipped and why.", "required": False},
        {"name": "write_params", "type": "string", "description": "Ready-to-paste write_to_file params sketch {path, content} carrying test_code.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when symbols/cases/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Error on empty input, malformed code_json, missing name or bad framework/cases.", "required": False},
    ],
    "config_schema": [
        {"name": "max_symbols", "type": "integer", "label": "Max Symbols", "description": "Maximum symbols scaffolded (1-20).", "required": False, "default": 10},
        {"name": "max_cases", "type": "integer", "label": "Max Cases", "description": "Maximum cases emitted (1-80).", "required": False, "default": 40},
        {"name": "framework", "type": "string", "label": "Framework", "description": "pytest or unittest.", "required": False, "default": "pytest"},
    ],
}
```

## Handler plan (`handler.py`)
- Class `TestScaffoldHandler(AppHandler)`; imports only
  `core.app.app_manager.AppHandler` and `apps._lib.*` (`interface`, `output`).
  No cross-app imports, no core edits, no file/shell/network I/O, no writes and
  **no execution of generated code**.
- **State:** last scaffold echoed into this app's own tab via `_update_tabs`
  under the same `_tab_label` so it survives the per-turn context rebuild (the
  `test_report`/`traceback_explain` tab-authoritative pattern — no new #115
  global). An explicit `scaffold_state` param wins for seed/transplant.
  Harness keys trusted/injected (#107); caps via `ctx.get_app_config` with an
  in-action fallback.
- **Input:** `op=scaffold` accepts either `code_json` (JSON list of symbols
  `{name, signature?, params?, kind?, file?, line?}`) or a single
  `symbol`+`signature`. A non-list `code_json`, an item missing a non-empty
  `name`, an unknown `framework`, or an unknown case kind is a clean
  `success=False` error. Cap `max_symbols`; validate case kinds against the
  four supported kinds. `op=clear` resets the tab.
- **Scaffolding (deterministic string templates, never executed):**
  - Derive argument names from `params` when present, else parse the
    `signature` inside parentheses with `\b[a-z_]\w*\b` (drop `self`/`cls` and
    Python keywords); if none, use a single `value` placeholder arg.
  - For each requested case kind per symbol, emit an inert test function named
    `test_<symbol>_<case>`:
    - `happy` — call with placeholder args, `TODO: expected` assertion.
    - `none_empty` — pass `None` (and `""` for a second arg), `TODO: expected`.
    - `boundary` — pass `0` / `1` (or empty list/string), `TODO: expected`.
    - `raises` — `with pytest.raises(Exception):` (or
      `assertRaises(Exception)` for unittest) around the call, `TODO: expected
      exception`.
  - For `unittest`, wrap cases in `class <class_name>(unittest.TestCase)` with
    `self.`-style asserts; for `pytest`, emit free functions. All bodies are
    placeholders — the app signals intent, it does not fabricate expected values.
  - `test_code` = concatenation of capped case snippets (char-capped);
    `coverage_hint` lists emitted/skipped kinds; `write_params` =
    ready-to-paste `{"path": "tests/test_<module>.py", "content": "<test_code>"}`
    sketch (path is a hint only — this app never writes).
- **generate_interface:** `interface.build_interface` — header
  `[test_scaffold] (label)`, `Symbols: <n>  Cases: <m>  Framework: <fw>`, capped
  `symbol / case — <one-line snippet>` rows, `write_params` hint via
  `output.truncate_lines` (~50 lines).
  Empty hint: `execute with {"code_json": "[{\"name\":\"normalize\",\"signature\":\"def normalize(s)\",\"params\":[\"s\"]}]", "framework": "pytest"}`.
- **get_action_summary:** `test_scaffold: symbols=<n> cases=<m> fw=<framework>`.
- **Safety:** deterministic, read-only, stdlib only; no I/O, no writes, no
  execution (generated code is inert text), no secrets; bounded
  symbols/cases/chars. Never mutates a tab other than its own. No new shared
  helper (reuses `interface`/`output`).

## Simulator test steps (observe, don't assert)
1. `python main.py -s` → select agent → install/enable `test_scaffold`.
2. `{"open_app": "test_scaffold", "params": {}}` → READ header + "Not executed
   yet" hint.
3. `scaffold` with `code_json` of two symbols (one with `params`, one with a
   `signature` string) → READ `test_code` with `test_<symbol>_happy`,
   `test_<symbol>_none_empty`, `test_<symbol>_boundary`, `test_<symbol>_raises`
   functions, `coverage_hint` and a `write_params` sketch.
4. READ that `None`/empty, boundary and `pytest.raises` cases carry
   `TODO: expected` placeholders and no fabricated expected value.
5. `{"framework": "unittest"}` → READ a `class Test<Symbol>(unittest.TestCase)`
   with `assertRaises` and `self.`-style asserts.
6. `{"cases": ["happy"]}` → READ only happy-path cases and `coverage_hint`
   noting skipped kinds.
7. `{"symbol": "f", "signature": "def f(a, b=2)"}` (no `code_json`) → READ a
   scaffold derived from `a`/`b`.
8. `{"code_json": "not json"}`, a JSON object instead of a list, a spec missing
   `name`, unknown `framework`, unknown case kind → READ clean `success=False`
   errors.
9. `{"max_symbols": 1}` / `{"max_cases": 1}` / `{"max_chars": 80}` → READ
   `truncated=True` and capped symbols/cases/chars.
10. Paste `write_params.content` via `write_to_file`, run `python_sandbox` →
    `test_report` → READ the gate chain still works; `{"list_tabs": true}` →
    confirm a single scaffold tab; `{"op": "clear"}` → header reset;
    `{"close_tab": "<id>"}` → close loop.

## Owning dept: **dev**
Rationale: it is the missing test-authoring front of the coding loop, beside
`test_selector` (chooses tests) and `test_report` (reads results) — offline,
stdlib, tab-state, no new shared helper, and it turns a `code_outline` symbol
into a human-inspectable skeleton instead of an improvised test file.
Queue rank: **first in the dev queue** — dev is fully built/idle, and closing
this gap lets `code_outline`→`test_scaffold`→`write_to_file`→`python_sandbox`→
`test_report` produce consistent, placeholder-honest tests instead of agents
re-deriving them each turn. Distinct from `test_selector` and `test_report`.

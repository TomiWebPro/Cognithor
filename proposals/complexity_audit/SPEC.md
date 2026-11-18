# Proposal: `complexity_audit` (dev)

Status: accepted by gate (2026-11-18) — built by dept/dev (commit 4950d52) and merged to main by gate (2026-11-18, merge b3acf04); live in `apps/complexity_audit/`, checked off in `BATCH-QUEUE.md` and listed in README (98 apps). Gate's post-merge `tests/sim_observe.py` (exit 0, all 44 manifests OK, 98-app catalog incl. complexity_audit; ranked hotspots, thresholds/caps/path-guard and read_from_file + change_impact + code_outline hand-offs observed) is the final proof. See `proposals/README.md`.

## Purpose (the weakness)

"Coding loops" are where agents can burn the most turns, and the dev stack now
locates (`file_search`/`code_grep`/`code_outline`), authors
(`patch_sketch`/`test_scaffold`/`edit_plan`), verifies (`test_selector`/
`test_report`/`assertion_audit`/`error_path_audit`/`flaky_detector`) and gates
(`secret_scan`/`lint_report`/`diff_review`/`scope_guard`/`dep_guard`/`api_diff`/
`change_scorecard`) every step — but **nothing measures complexity**. Concretely:

1. **Refactor targets are guessed.** With 60+ apps and context rebuilt every
   turn, an agent picks the file to refactor by whichever tab is open or by gut
   feel. `code_outline` renders structure but no complexity signal, so a calm
   300-line data module and a genuinely tangled 40-line function look identical.
2. **Complexity grows silently and passes every gate.** A function's branch
   count / nesting / length creeps up across edits and still ships green:
   `lint_report` only *parses a linter's output* (it computes nothing itself and
   needs a linter installed), `api_diff` checks signature stability,
   `change_impact` checks one symbol's blast radius, and `test_coverage_map`
   counts test references. None asks "is this function becoming unmaintainable?"
3. **No human-inspectable complexity view.** A person stepping into the
   simulator sees a symbol tree but cannot see "these are the five hotspots,
   here is why each is risky" — weakening VISION.md's human-drivability rule
   exactly where the cost compounds.
4. **The judgement is re-derived every turn.** Counting branches and nesting by
   eye on each context rebuild is pure waste (VISION.md lens #3 — every wasted
   token in `generate_interface()` is paid on EVERY turn).

`complexity_audit` is a deterministic, read-only **AST complexity auditor** for
the coding loop: parse (never execute) path-guarded working-dir `.py` files — or
a bounded inline `sources` list — compute per-function cyclomatic complexity,
max nesting depth, statement count and argument count, and emit capped ranked
`hotspots` rows, per-risk-band counts, a `clean` flag and ready-to-paste
`change_impact` / `code_outline` / `read_from_file` next actions. Stdlib
`ast`/`os`/`json`/`re` + `path_guard`, tab-state, no I/O, no execution, no new
shared helper. It is the coding-loop analogue of `dead_symbol_scan` (a static
AST quality signal), distinct from `code_outline` (structure only), `dep_guard`
(import policy), `api_diff` (two revisions), `test_coverage_map` (test refs),
`change_impact` (one target's callers) and `lint_report` (parses external
linter output; no complexity of its own).

## Manifest sketch (`manifest.py`)

```python
MANIFEST = {
    "app_id": "complexity_audit",
    "name": "Complexity Audit",
    "description": (
        "Read-only AST complexity auditor for the coding loop: parse (never "
        "execute) path-guarded .py files or inline sources, compute cyclomatic "
        "complexity, max nesting, statement and argument counts per function, "
        "and emit ranked hotspots, risk-band counts, a clean flag and "
        "ready-to-paste change_impact / code_outline / read_from_file next "
        "actions. Stdlib, tab-state, no execution, no I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🌀",
    "parameters": [
        {"name": "op", "type": "string", "description": "audit|clear (default audit).", "required": False, "default": "audit", "enum": ["audit", "clear"]},
        {"name": "paths", "type": "list", "description": "List (or JSON string) of path-guarded .py paths to scan, relative to working_dir.", "required": False},
        {"name": "sources", "type": "list", "description": "Optional list of {name, code} inline sources (offline path, no file reads).", "required": False},
        {"name": "working_dir", "type": "string", "description": "Root for relative paths (path-guard scoped). Defaults to agent working_dir.", "required": False},
        {"name": "thresholds", "type": "object", "description": "Optional {high, medium} complexity thresholds (high>=11, medium>=6 by default).", "required": False},
        {"name": "include_private", "type": "boolean", "description": "Include _leading-underscore functions/methods (default false).", "required": False, "default": False},
        {"name": "max_files", "type": "integer", "description": "Max files/sources parsed (1-40).", "required": False, "default": 20},
        {"name": "max_rows", "type": "integer", "description": "Max hotspot rows emitted (1-60).", "required": False, "default": 20},
        {"name": "max_chars", "type": "integer", "description": "Per reason/qualname char cap (1-500).", "required": False, "default": 240},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when at least one function was parsed and a report was emitted.", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "files_scanned", "type": "integer", "description": "Files/sources actually parsed.", "required": False},
        {"name": "functions", "type": "integer", "description": "Functions/methods measured.", "required": False},
        {"name": "rows", "type": "list", "description": "Capped [{file,line,name,qualname,complexity,nesting,statements,args,risk,reason}] rows ranked by complexity desc, then nesting desc, then line asc.", "required": False},
        {"name": "counts", "type": "object", "description": "{high,medium,low} function counts by risk band.", "required": False},
        {"name": "clean", "type": "boolean", "description": "True when no function reaches the high threshold.", "required": True},
        {"name": "top_hint", "type": "string", "description": "Capped ready-to-paste change_impact params for the top hotspot (definition + current signature).", "required": False},
        {"name": "outline_hint", "type": "string", "description": "Capped ready-to-paste code_outline params for the top hotspot's file.", "required": False},
        {"name": "focus_hint", "type": "string", "description": "Capped ready-to-paste read_from_file params at the top hotspot's line.", "required": False},
        {"name": "thresholds_used", "type": "object", "description": "{high,medium} thresholds actually applied.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when files/functions/rows/chars were capped or a window was cropped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on empty/malformed inputs, bad op/caps/thresholds, path-guard denial or a parse failure.", "required": False},
    ],
    "config_schema": [
        {"name": "max_rows", "type": "integer", "label": "Max Rows", "description": "Max hotspot rows emitted (1-60).", "required": False, "default": 20},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per reason/qualname cap (1-500).", "required": False, "default": 240},
        {"name": "thresholds", "type": "object", "label": "Thresholds", "description": "{high,medium} complexity thresholds.", "required": False, "default": {"high": 11, "medium": 6}},
    ],
}
```

## Handler plan (`handler.py`)

- Class `ComplexityAuditHandler(AppHandler)`; imports only
  `core.app.app_manager.AppHandler` and `apps._lib.*` (`interface`, `output`).
  Stdlib `ast`/`os`/`json`/`re` plus `apps/_lib/path_guard.resolve_fs_path` for
  guarded reads. No cross-app imports, no core edits, no file writes/shell/
  network I/O, no execution (source is parsed with `ast.parse` only).
- **State:** last report echoed into this app's own tab via `_update_tabs`
  (tab-authoritative — no new global); `op=clear` resets. Harness keys trusted;
  caps/thresholds via `ctx.get_app_config` (i.e. `_app_config_from`) with
  in-action fallback.
- **Input:** accept `paths` as a JSON string or native list; if `sources` is
  present use it as the offline path (no file reads). Resolve each relative path
  under `working_dir` through `path_guard`; any denial (`/etc/passwd`, symlink
  escape) is a clean `success=False` with no partial report. Cap to `max_files`.
  Read at most a bounded byte window per file (crop sets `truncated`). Clamp
  `thresholds` (`1 <= medium <= high <= 100`) and `max_*`; bad values → clean
  error, state unchanged.
- **Measurement (documented, deterministic):** for each `FunctionDef`/
  `AsyncFunctionDef` (methods included), compute
  `cyclomatic = 1 + #If + #For/AsyncFor + #While + #IfExp + (len(BoolOp.values)-1)
  + #comprehension.ifs + #Try.handlers + #assert + (len(match_case)-1)`, and
  `nesting` = max depth of `If`/`For`/`While`/`Try`/`With` bodies via a recursive
  walk; `statements` = `#ast.stmt` in the function body; `args` = positional +
  kw-only + vararg/kwarg presence. Skip `_`-prefixed names unless
  `include_private`. Never execute the parsed source.
- **Risk band:** `high` if complexity >= high threshold, `medium` if >= medium,
  else `low`. Reason is a fixed, capped phrase (e.g. "cyclomatic>=11, nesting 4,
  62 statements"). Rows ranked by `(complexity desc, nesting desc, line asc)`,
  capped to `max_rows`. `clean = (counts.high == 0)`.
- **Ready-to-paste next actions (top hotspot only, when present):**
  `top_hint` = `change_impact` params carrying `symbol=<name>` and the current
  signature; `outline_hint` = `code_outline` params for the file; `focus_hint` =
  `read_from_file` params at `file:line`. No fabrication when there are no
  functions (success stays true with empty rows and a "no functions" hint).
- **generate_interface:** `apps/_lib/interface.build_interface` — header
  `[complexity_audit] (label)`, `Files: <n>  Functions: <m>  High: <h>  Medium: <p>  Clean: <bool>`,
  capped `<risk> <name> c=<complexity> n=<nesting> <file>:<line>` rows with a
  short reason, and a capped `Next:` line via `output.truncate_lines` (~50
  lines). Empty hint: `execute with {"op":"audit","paths":[...]} (or "sources")`.
- **get_action_summary:** `complexity_audit: <op> -> files=<n> funcs=<m> high=<h> clean=<bool>`.
- **Safety:** deterministic, tab-state only, read-only on every other tab, no
  execution, no writes/network/shell I/O, no secrets; bounded files/bytes/rows/
  chars; never mutates another tab or runs code. No new shared helper (reuses
  `interface`, `output`, `path_guard`).

## Simulator test steps (observe, don't assert)

1. `python main.py -s` → select agent → install/enable `complexity_audit`,
   `change_impact`, `code_outline`, `read_from_file`.
2. `{"open_app":"complexity_audit","params":{}}` → READ header + "audit" hint.
3. Audit inline `sources` with three functions: a flat one, one with
   `if`/`for`/`try`/`and`, and one deeply nested with 8 branches → READ ranked
   `rows`, `counts`, `clean=false`, and the top row carrying the highest
   complexity/nesting.
4. READ `top_hint`, `outline_hint`, `focus_hint`; paste `top_hint` into
   `change_impact` and `focus_hint` into `read_from_file` → READ accepted params.
5. `thresholds={"high":20,"medium":12}` on the same sources → READ the top
   function reclassified and `clean=true`; READ `thresholds_used` echoes the
   override.
6. Path-guard path: `paths=["/etc/passwd"]` → READ a clean `success=False`
   (no partial report) with the denial reason.
7. Caps/edges: 12 sources with `max_files=8`, `max_rows=6` → READ
   `truncated=true` and exactly 6 rows; `include_private=true` → READ previously
   skipped `_helper` functions now present.
8. Error paths: empty `sources`/`paths`, malformed JSON, `{"op":"nope"}`,
   `thresholds={"high":2,"medium":9}` → each READ a clean `success=False`;
   `{"op":"clear"}` → READ empty.
9. `{"list_tabs":true}` → confirm a single complexity-audit tab;
   `{"close_tab":"<id>"}` → close it.

## Owning dept: **dev**

Rationale: it is static analysis over source, using exactly the same toolset as
`code_outline` / `dep_guard` / `change_impact` (`ast` + `path_guard`, parse-only,
no execution), held in tab state with stdlib only and no new shared helper.
Queue rank: **first in the dev queue** — dev is fully built/idle (no unchecked
items) and every existing dev app locates, authors, tests or gates a *known*
change; complexity is the missing "where should I refactor" signal that stops
tangled functions shipping green and re-derived by eye each turn. It does not
overlap `code_outline` (structure only), `dep_guard` (import policy),
`api_diff` (two revisions), `test_coverage_map` (test references),
`change_impact` (one target's callers) or `lint_report` (parses an external
linter's output — computes nothing itself). Proposed by ideate 2026-11-18.

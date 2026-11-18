# Proposal: `repo_map` (dev)

Status: accepted by gate (2026-11-18) — built by dept/dev (commit 423db54) and merged to main by gate (2026-11-18, merge 7574dfa); live in `apps/repo_map/`, checked off in `BATCH-QUEUE.md` and listed in README (118 apps). dev-check #7047 PASS verified manifest/handler + open→execute→READ context; gate's post-merge `python3 tests/sim_observe.py` (exit 0, all manifests OK, 118-app catalog incl. repo_map; offline map files=4/dirs=2/modules=4/entries=2 clean=True with cli/core/test/module roles + entry points + layers, disk map + handoffs to code_outline/read_from_file/change_impact/call_site_audit all success, syntax-skip + import classes + errors/caps/state-restore/clear + single-tab observed; session start, catalog, open/execute/close, write->read, terminal and garbage feedback all observed) is the final proof. See `proposals/README.md`.

## Purpose (the weakness)

The coding loop can locate, author, test, gate and commit a *known* change, but
it has no cheap **whole-repository orientation**:

1. **Every existing app assumes the agent already knows the layout.**
   `code_outline` renders one file's structure, `call_site_audit` /
   `change_impact` find callers of one symbol, `dep_guard` checks import policy
   and cycles, `complexity_audit` / `sast_scan` / `dup_code_scan` score a source
   tree, and `toolchain_probe` discovers build commands. None answers "what is
   in this repo, which module is the entry point, what does each top-level
   package do, where would a change of type X start?" — so the agent re-walks
   the tree on every context rebuild to re-derive the same overview (VISION.md
   lens #3 — every wasted token is paid on EVERY turn).
2. **Onboarding a new repo is pure improvisation.** A human stepping into the
   simulator sees a wall of tabs and no compact map; a small model guesses entry
   points and misses that `pkg/cli.py` owns `main()` while `pkg/core/engine.py`
   holds the real logic, so it edits the wrong layer.
3. **Parse-only analyzers have no "where do I point you" hand-off.**
   `complexity_audit` can rank a hotspot and `change_impact` can list callers,
   but the agent still needs a path to feed them. There is no app that emits a
   short, capped module index with ready-to-paste paths for the next tool.

`repo_map` is a deterministic, read-only **repository orientation builder** for
the coding loop. From a path-guarded `working_dir` (or an offline `sources_json`
list of `{path, text}`), it parses (never imports or executes) a capped set of
`.py` files with `ast`, extracts each module's docstring line, top-level defs /
classes, import kinds (stdlib / first-party / external) and LOC, groups them by
top-level package/directory, infers coarse role tags from a fixed filename /
docstring keyword table (`cli`, `api`, `service`, `core`, `model`, `test`,
`config`, `util`, `migration`, `script`), detects entry points
(`if __name__ == "__main__":`, `def main`, package `__main__.py`) and computes a
layer hint from first-party import depth. It emits capped `modules` / `dirs` /
`entry_points` / `layers` views, a `clean` flag, a `skipped` list with reasons,
counts and ready-to-paste `code_outline` / `read_from_file` / `change_impact` /
`call_site_audit` params for the most useful module. Stdlib `ast`/`os`/`json`/
`re`/`collections` + `apps._lib.path_guard`, tab-state, no network/shell/writes,
no execution of scanned code, no new shared helper.

Distinct from `code_outline` (one file's symbol list, no cross-file roles or
entry points), `dep_guard` (import *policy*/cycles, not a layout map),
`call_site_audit` / `change_impact` (one symbol's callers), `toolchain_probe`
(build commands, not source layout), `complexity_audit` / `sast_scan` /
`dup_code_scan` (code-quality scores over a tree, no orientation view),
`list_directory` / `file_search` (raw paths, no inference) and `read_from_file`
(raw text).

## Manifest sketch (`manifest.py`)

```python
MANIFEST = {
    "app_id": "repo_map",
    "name": "Repo Map",
    "description": (
        "Deterministic read-only repository orientation builder for the coding "
        "loop: parse (never execute) a capped path-guarded .py tree or inline "
        "sources, infer per-module roles, entry points, per-dir summaries and a "
        "first-party import layer hint, and emit a compact capped map with "
        "ready-to-paste code_outline / read_from_file / change_impact / "
        "call_site_audit params. Stdlib + path_guard, tab-state, no I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🗺️",
    "parameters": [
        {"name": "op", "type": "string", "description": "map|clear (default map). map builds the orientation map; clear resets the stored map.", "required": False, "default": "map", "enum": ["map", "clear"]},
        {"name": "working_dir", "type": "string", "description": "Path-guarded working directory to scan (offline alternative: sources_json). Default '.' (agent cwd).", "required": False, "default": "."},
        {"name": "sources_json", "type": "string", "description": "Offline path: JSON list of {path,text} (already-read source files). When supplied, working_dir is ignored.", "required": False, "default": "[]"},
        {"name": "include_globs", "type": "string", "description": "Comma-separated path globs to include, relative to root (default '*.py').", "required": False, "default": "*.py"},
        {"name": "exclude_globs", "type": "string", "description": "Comma-separated path globs to exclude (default 'tests/*,test_*,*/tests/*').", "required": False, "default": ""},
        {"name": "max_files", "type": "integer", "description": "Max .py files parsed (1-60, default 30).", "required": False, "default": 30},
        {"name": "max_dirs", "type": "integer", "description": "Max directory summary rows (1-30, default 12).", "required": False, "default": 12},
        {"name": "max_chars", "type": "integer", "description": "Per module/docstring/reason/hint char cap (1-500, default 200).", "required": False, "default": 200},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the map ran (a repo with skipped files is a valid result).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "root", "type": "string", "description": "Scanned root (working_dir or '<inline>').", "required": False},
        {"name": "file_count", "type": "integer", "description": "Files actually parsed.", "required": False},
        {"name": "dir_count", "type": "integer", "description": "Top-level dirs summarized.", "required": False},
        {"name": "module_count", "type": "integer", "description": "Modules in the capped map.", "required": False},
        {"name": "entry_point_count", "type": "integer", "description": "Detected entry points.", "required": False},
        {"name": "modules", "type": "list", "description": "Capped [{path,role,doc,defs,classes,imports,loc,layer,reason}] rows.", "required": False},
        {"name": "dirs", "type": "list", "description": "Capped [{dir,files,loc,dominant_role,import_edges,reason}] rows.", "required": False},
        {"name": "entry_points", "type": "list", "description": "Capped [{path,kind,symbol,reason}] rows.", "required": False},
        {"name": "layers", "type": "list", "description": "Capped first-party import depth hints {module,depth,depends_on}.", "required": False},
        {"name": "skipped", "type": "list", "description": "Capped [{path,reason}] rows (syntax error, over-size cap, path-guard denial, glob exclusion).", "required": False},
        {"name": "clean", "type": "boolean", "description": "True when no file was skipped and at least one module was parsed.", "required": True},
        {"name": "outline_hint", "type": "string", "description": "Ready-to-paste code_outline params for the top module.", "required": False},
        {"name": "read_hint", "type": "string", "description": "Ready-to-paste read_from_file params for the top module or entry point.", "required": False},
        {"name": "impact_hint", "type": "string", "description": "Ready-to-paste change_impact / call_site_audit params for the entry point's main symbol.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when files/dirs/rows/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on malformed sources_json, bad caps, path-guard denial of root or empty tree.", "required": False},
        {"name": "agent_id", "type": "string", "description": "Agent that ran the mapper (runner-injected).", "required": False},
        {"name": "state_json", "type": "string", "description": "Capped JSON of the last map; pass back via state_json for the offline path.", "required": False},
    ],
    "config_schema": [
        {"name": "max_files", "type": "integer", "label": "Max Files", "description": "Maximum .py files parsed (1-60).", "required": False, "default": 30},
        {"name": "max_dirs", "type": "integer", "label": "Max Dirs", "description": "Maximum directory summary rows (1-30).", "required": False, "default": 12},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per text/reason/hint char cap (1-500).", "required": False, "default": 200},
    ],
}
```

## Handler plan (`handler.py`)

- Class `RepoMapHandler(AppHandler)`; imports only
  `core.app.app_manager.AppHandler` and `apps._lib.*` (`interface`, `output`,
  `path_guard`). Stdlib `ast`/`os`/`json`/`re`/`collections`. No cross-app
  imports, no core edits, no shell/network/writes, no execution of scanned code.
- **Input & safety:** prefer `sources_json` (offline path — decode JSON string
  or native list of `{path,text}`); otherwise resolve `working_dir` with
  `path_guard.resolve_fs_path` and walk only allowed `.py` files matching the
  include/exclude globs. Same hardening as the existing dev analyzers: fixed
  exclude dirs (`.git`, `__pycache__`, `.venv`, `node_modules`, ...), per-file
  byte cap (`_MAX_FILE_BYTES`, default 512 KiB), total-byte cap, `max_files`
  cap, control-char scrub. A denied root or malformed `sources_json` yields a
  clean `success=False` error. All loops bounded.
- **Parse (deterministic, never import):** `ast.parse` each source; collect
  module docstring first line, top-level function/class names, and `import` /
  `importfrom` top-level names. Classify imports as stdlib (via a fixed
  `sys.stdlib_module_names`-backed set with conservative fallback), external
  (first segment not present as a local dir / top-level module in the scanned
  set) or first-party (matches a scanned top-level module/dir). Count LOC
  (`text.splitlines()`). Syntax errors go to `skipped` with reason, never a
  guessed map.
- **Inference:** assign one `role` per module via a fixed keyword table matched
  against file path + docstring (`cli|main|__main__`→cli, `api|route|view`→api,
  `service|worker`→service, `core|engine|domain`→core, `model|schema`→model,
  `test|spec_`→test, `config|settings`→config, `util|helper`→util, `migration`
  →migration, `script|tool`→script; default `module`). Entry points: a
  `__main__.py`, an `if __name__ == "__main__":` guard or a top-level `def main`
  → `{path,kind,symbol,reason}`. Per-dir rows aggregate files, total LOC,
  dominant role and first-party import-edge count. `layers` assigns a first-
  party import depth with cycle-safe DFS (stable tie-break) — a hint, not a
  policy verdict (that is `dep_guard`).
- **Ranking & handoffs:** order `modules` by role priority (cli/core/api/service
  first), then entry-point presence, then LOC desc. `outline_hint` /
  `read_hint` target the top module; `impact_hint` targets the entry point's
  `main` symbol (or the top module's largest public function) for
  `change_impact` / `call_site_audit`. `clean = skipped == [] and module_count >
  0`; an empty tree is a clean `success=False` error, not a "clean map".
- **generate_interface:** `interface.build_interface` — header `[repo_map]
  (label)`, line `Files: <f>  Dirs: <d>  Modules: <m>  Entries: <e>  Clean:
  <bool>`, capped `<path> [<role>] <defs>/<classes> loc=<n> layer=<d>` module
  rows, capped `Dirs:` / `Entry:` / `Next:` lines via `output.truncate_lines`
  (~50 lines). Empty hint: `execute with {"sources_json":[{path,text}]}` or
  `{"working_dir":"."}`.
- **get_action_summary:** `repo_map: <op> -> files=<f> modules=<m> entries=<e> clean=<bool>`.
- **Safety:** deterministic, tab-state only (last map echoed via `_update_tabs`),
  read-only/path-guarded file reads, no execution, no secrets; bounded
  files/dirs/rows/chars; never mutates or runs another app, never imports
  scanned code. No new shared helper (reuses `interface`/`output`/
  `path_guard`).

## Simulator test steps (observe, don't assert)

1. `python main.py -s` → select agent → install/enable `repo_map`,
   `code_outline`, `read_from_file`, `change_impact`, `call_site_audit`,
   `path_guard`-backed tools.
2. `{"open_app":"repo_map","params":{}}` → READ header + "provide sources_json
   or working_dir" hint.
3. `map` with an offline `sources_json` tree of four files — `pkg/__init__.py`,
   `pkg/cli.py` (module docstring + `def main` + `__main__` guard, imports
   `pkg.core`), `pkg/core/engine.py` (class + two functions),
   `tests/test_engine.py` → READ `file_count=4`, module rows with roles
   `cli/core/module/test`, `entry_points` naming `pkg/cli.py`, a first-party
   import edge from cli→core, and a `dirs` row for `pkg` with dominant role
   `core`/`cli`.
4. READ `outline_hint`; paste into `code_outline` → READ accepted params.
   READ `read_hint`; paste into `read_from_file` → READ accepted. READ
   `impact_hint`; paste into `change_impact` and `call_site_audit` → READ
   accepted params naming the entry symbol.
5. `working_dir` path (a tiny real temp tree) with `include_globs="*.py"` and
   `exclude_globs="tests/*"` → READ the same map minus the test module.
6. Include one file with a syntax error and one over the per-file byte cap →
   READ `clean=false`, `skipped` rows with reasons, never a fabricated role for
   those files.
7. Import classification: a `import os`/`import json` row → stdlib;
   `import requests` → external; `from pkg.core import engine` → first-party
   with a `layers` depth row.
8. Edge/error: malformed `sources_json`, bad `max_files`/`max_chars`, a
   path-guard-denied `working_dir`, an empty tree → each READ a clean
   `success=False`; `max_files=2`, `max_dirs=1`, `max_chars=6` → READ
   `truncated=true`.
9. `op=clear` → READ an empty map; `{"list_tabs":true}` → confirm a single
   repo_map tab; `{"close_tab":"<id>"}` → close it.

## Owning dept: **dev**

Rationale: it is the missing *orientation* layer of the coding loop, beside the
parse-only analyzers dev already owns (`complexity_audit`, `sast_scan`,
`dup_code_scan`) — read-only/path-guarded, offline, tab-state, stdlib, no I/O,
no execution, no new shared helper, and it emits params only. Queue rank:
**first in the dev queue** (ahead of the now-built `dependency_audit` /
`toolchain_probe` lines) — dev's entire stack assumes the agent already knows
where the relevant module is, so every fresh repo and every "where do I start"
question re-walks the tree by eye each turn; this cheap map gives the whole
stack a starting path. It does not overlap `code_outline` (one file),
`dep_guard` (import policy), `call_site_audit` / `change_impact` (one symbol),
`toolchain_probe` (commands), the code-quality scanners (scores, not layout),
`list_directory` / `file_search` (raw paths) or `read_from_file` (raw text).
Proposed by ideate 2026-11-18.

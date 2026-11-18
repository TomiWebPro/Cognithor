# Proposal: `dup_code_scan` (dev)

Status: accepted by gate (2026-11-18) — built by dept/dev (commit d0e1c3b) and merged to main by gate (2026-11-18, merge 431b8a6); live in `apps/dup_code_scan/`, checked off in `BATCH-QUEUE.md` and listed in README. Gate's post-merge `tests/sim_observe.py` (exit 0, all 43 checked manifests OK, 97-app catalog incl. dup_code_scan; clone pair, similarity/caps and read_from_file + change_impact hand-offs observed) is the final proof.
See `proposals/README.md`.

## Purpose (the weakness)

The coding loop has finders for nearly everything *about a known target* —
`code_grep` (text), `code_outline` (structure), `call_site_audit` (callers),
`change_impact` (blast radius), `dead_symbol_scan` (unused code),
`complexity_audit` (tangled code), `sast_scan` (security), `lint_report`
(formatted linter output), `api_diff` (two revisions) — but nothing finds
**two implementations of the same thing**. Concretely:

1. **Duplication ships green.** An agent (or two agent runs) writes the same
   helper in `module_a.py` and `module_b.py`. Every existing gate passes: both
   functions are used, simple, secure and lint-clean. A later fix touches one
   copy; the other silently drifts and the bug comes back — a direct break of
   the "re-derive by eye every turn" cost in VISION.md lens #3.
2. **Refactor targets are guessed.** `dead_symbol_scan` finds *unused* code and
   `complexity_audit` finds *complex* code, so the highest-leverage refactor —
   consolidate N near-identical functions — has no detector. The agent either
   misses it or re-reads the whole tree each turn to spot clones by eye.
3. **No human-inspectable clone view.** A person stepping into the simulator
   sees clean audit tabs but no side-by-side "these two functions are 92%
   identical, here are both line refs" — the human-drivability rule fails
   exactly where a consolidating edit is risky.

`dup_code_scan` is a deterministic, read-only **clone detector** for the coding
loop: parse (never execute) path-guarded working-dir `.py` files or bounded
inline sources, tokenize each function/method body into a normalized token
stream (identifiers + keywords, comments/strings/numbers/whitespace stripped),
compute a fixed similarity over token shingles, and emit capped clone pairs
(`a`/`b` file + line + name, similarity, shared tokens, exact|near, reason),
per-risk counts, a `clean` flag and ready-to-paste `read_from_file` +
`change_impact` params for the pair. `list`/`clear` manage state. Stdlib
`ast`/`os`/`re`/`json` + `apps._lib.path_guard`, parse-only, tab-state, no I/O
beyond path-guarded reads, no new shared helper. Distinct from
`dead_symbol_scan` (unused, not duplicated), `complexity_audit` (complexity),
`code_outline` (structure only), `change_impact` (one target's callers),
`api_diff` (two revisions of one API), `sast_scan` (security constructs) and
`text_diff` (two pasted texts, no tree scan or function pairing).

## Manifest sketch (`manifest.py`)

```python
MANIFEST = {
    "app_id": "dup_code_scan",
    "name": "Duplicate Code Scan",
    "description": (
        "Deterministic read-only clone detector for the coding loop: parse "
        "(never execute) path-guarded working-dir .py files or bounded inline "
        "sources, tokenize each function/method body, and emit capped clone "
        "pairs with similarity, line refs, per-risk counts, a clean flag and "
        "ready-to-paste read_from_file / change_impact params. Stdlib + "
        "path_guard, parse-only, tab-state."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🧬",
    "parameters": [
        {"name": "op", "type": "string", "description": "scan|list|clear (default scan). scan parses sources and reports clone pairs.", "required": False, "default": "scan", "enum": ["scan", "list", "clear"]},
        {"name": "paths_json", "type": "string", "description": "JSON list of .py paths relative to working_dir (default: scan working_dir tree up to max_files).", "required": False, "default": "[]"},
        {"name": "sources_json", "type": "string", "description": "Optional JSON list of {name,code} inline sources to scan alongside files.", "required": False, "default": "[]"},
        {"name": "working_dir", "type": "string", "description": "Base directory for relative paths (path-guard anchored here; default agent cwd).", "required": False, "default": ""},
        {"name": "min_tokens", "type": "integer", "description": "Minimum normalized token-stream length for a function to be compared (4-100, default 12).", "required": False, "default": 12},
        {"name": "threshold", "type": "string", "description": "Similarity needed to report a clone pair (0-1, default 0.8). String: validated in handler.", "required": False, "default": "0.8"},
        {"name": "exact_threshold", "type": "string", "description": "Similarity at or above which a pair is labelled exact rather than near (0-1, default 0.98).", "required": False, "default": "0.98"},
        {"name": "max_files", "type": "integer", "description": "Max files parsed (1-200, default 60).", "required": False, "default": 60},
        {"name": "max_units", "type": "integer", "description": "Max functions/methods compared (1-400, default 200).", "required": False, "default": 200},
        {"name": "max_pairs", "type": "integer", "description": "Max clone pairs emitted (1-60, default 20).", "required": False, "default": 20},
        {"name": "max_chars", "type": "integer", "description": "Per name/reason/snippet char cap (1-500, default 200).", "required": False, "default": 200},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when parse + comparison completed (clean/no pairs is a valid result).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "files_scanned", "type": "integer", "description": "Files parsed (capped).", "required": False},
        {"name": "units", "type": "integer", "description": "Functions/methods compared (capped).", "required": False},
        {"name": "pairs", "type": "list", "description": "Capped [{a:{file,line,name}, b:{file,line,name}, similarity, shared_tokens, kind, reason}] rows sorted by similarity desc.", "required": False},
        {"name": "dup_count", "type": "integer", "description": "Number of clone pairs found (capped).", "required": False},
        {"name": "exact_count", "type": "integer", "description": "Pairs at or above exact_threshold.", "required": False},
        {"name": "clean", "type": "boolean", "description": "True when no pair met the threshold.", "required": True},
        {"name": "read_hint", "type": "string", "description": "Ready-to-paste read_from_file params for both pair members (top pair).", "required": False},
        {"name": "impact_hint", "type": "string", "description": "Ready-to-paste change_impact params for one member of the top pair (consolidation target).", "required": False},
        {"name": "skipped", "type": "list", "description": "Capped [{path,reason}] rows for syntax errors, binary files, short functions.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when files/units/pairs/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on malformed JSON, path-guard denial, bad op/threshold/caps.", "required": False},
    ],
    "config_schema": [
        {"name": "min_tokens", "type": "integer", "label": "Min Tokens", "description": "Min token-stream length to compare (4-100).", "required": False, "default": 12},
        {"name": "threshold", "type": "string", "label": "Similarity Threshold", "description": "Similarity to report a clone pair (0-1).", "required": False, "default": "0.8"},
        {"name": "max_pairs", "type": "integer", "label": "Max Pairs", "description": "Max clone pairs emitted (1-60).", "required": False, "default": 20},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per name/reason char cap (1-500).", "required": False, "default": 200},
    ],
}
```

## Handler plan (`handler.py`)

- Class `DupCodeScanHandler(AppHandler)`; imports only
  `core.app.app_manager.AppHandler`, `apps._lib.path_guard` (`resolve_fs_path`,
  `PathAccessError`) and `apps._lib.*` (`interface`, `output`). Stdlib
  `ast`/`os`/`re`/`json`. No cross-app imports, no core edits, no shell/network
  I/O, no execution — it parses source text only.
- **Path guard:** resolve `working_dir` and every `paths_json` entry through
  `resolve_fs_path` anchored at the agent cwd / allowed roots; absolute escapes
  (`/etc/passwd`) and symlink escapes are rejected with a clean `success=False`
  `error`. Default scan = `os.walk` the working dir for `.py` files up to
  `max_files`. Inline `sources_json` needs no path guard.
- **Parse + tokenize (parse-only, never import/execute):** `ast.parse` each
  source; collect module functions, async functions, methods and nested defs
  with `{file,line,name,tokens}`. Token stream = regex `[A-Za-z_]\w*` over
  `ast.get_source_segment` with string/number literals replaced by a single
  placeholder and comments stripped (so two bodies differing only in literals
  still match); lowercase identifiers; drop functions shorter than
  `min_tokens`. Syntax errors and short functions go to capped `skipped`.
- **Similarity (deterministic):** shingle each token stream into ordered bigrams
  (or trigrams for longer streams) as a multiset; `similarity =
  2*|shared| / (|a|+|b|)` (dice over shingle multisets), clamped. Compare every
  unit pair (bounded by `max_units`), emit pairs at/above `threshold`, label
  `exact` at/above `exact_threshold` else `near`, fixed `reason` phrases
  ("near-identical token stream", "identical after literal normalization").
  Deterministic tie-break by file/line/name.
- **Hand-offs:** `read_hint` = `read_from_file` params for both top-pair members
  (`path`, capped `line` window); `impact_hint` = `change_impact` params for the
  first member (rename/consolidation target); omit with a hint when `clean`.
  One denied/stale pair is a valid `success=True` observation.
- **generate_interface:** `interface.build_interface` — header
  `[dup_code_scan] (label)`, line `Files: <n>  Units: <u>  Pairs: <p>  Exact: <e>  Clean: <bool>`,
  capped `<exact|near> <a.file>:<line> <a.name> ~ <b.file>:<line> <b.name> (<similarity>)` rows
  and a capped `Next:` line via `output.truncate_lines` (~50 lines). Empty hint:
  `execute with {"working_dir":"...","paths_json":["a.py","b.py"]}`.
- **get_action_summary:** `dup_code_scan: <op> -> files=<n> units=<u> pairs=<p> clean=<bool>`.
- **State:** last report in this app's own tab via `_update_tabs` (tab-authoritative
  — no new module global, no #115 instance); `op=list` re-reads via the injected
  context, `op=clear` resets. Harness keys trusted; caps via
  `ctx.get_app_config` (`_app_config_from`) with in-action fallback.
- **Safety:** deterministic, read-only on other tabs, path-guarded reads only,
  no writes/network/shell/no execution, no secrets; bounded files/units/pairs/
  chars; never mutates or runs another app. No new shared helper (reuses
  `path_guard`/`interface`/`output`).

## Simulator test steps (observe, don't assert)

1. `python main.py -s` → select agent → install/enable `dup_code_scan`,
   `read_from_file`, `change_impact` (temp working dir with `a.py`, `b.py` holding
   near-identical `normalize()` helpers, `c.py` distinct, `broken.py` syntax error).
2. `{"open_app":"dup_code_scan","params":{}}` → READ header + scan hint.
3. `scan` over `a.py`/`b.py`/`c.py` → READ `files_scanned=3`, `units`, the `pairs`
   row (`a.py:.. ~ b.py:..`, similarity ~0.9, `kind=near`, reason),
   `dup_count`, `clean=false`, `read_hint`, `impact_hint`, `skipped` (broken.py).
4. Paste `read_hint` into `read_from_file` for both paths → READ the two bodies;
   paste `impact_hint` into `change_impact` → READ the caller list for the
   consolidation target.
5. `threshold="0.99"` → READ no pairs + `clean=true`; `exact_threshold="0.5"`
   → READ the pair relabelled `exact`; `min_tokens=100` → READ no pairs and a
   short-function entry in `skipped`.
6. `sources_json` inline two `{name,code}` snippets with identical bodies but
   different literals → READ a pair (literal normalization) with no file I/O.
7. Path guard: `paths_json=["/etc/passwd"]` → READ a clean `success=False`
   path-guard denial; a symlink escaping `working_dir` likewise.
8. Edge/error: malformed `paths_json`/`sources_json`, bad `op`, bad
   `threshold`, empty working dir → each READ a clean `success=False` or empty
   clean result; `max_files=1`, `max_pairs=1`, `max_chars=5` → READ
   `truncated=true`.
9. `op=list` → READ the last report re-read from the tab; single tab;
   `op=clear` → READ empty; `{"close_tab":"<id>"}` → close it.

## Owning dept: **dev**

Rationale: it is a static code-analysis gate beside `dead_symbol_scan`,
`complexity_audit` and `change_impact` — stdlib + path guard, parse-only, no
execution, no network/shell writes, tab-state, no new shared helper, and it
emits params only. Queue rank: **first in the dev queue** — dev is fully built
and its pending apps (`sast_scan`, `complexity_audit`) each check a different
property of a *single* target; none finds the same implementation written
twice, which is the most common source of silent drift and re-derived work in
this codebase (VISION.md lens #3). It is cheap, offline and directly hands the
two line refs to `read_from_file` + `change_impact` for consolidation. It does
not overlap `dead_symbol_scan` (unused, not duplicated), `complexity_audit`
(complexity, not similarity), `code_outline` (structure only), `change_impact`
(one target's callers), `api_diff` (two revisions of one API), `sast_scan`
(security constructs) or `text_diff` (two pasted texts, no tree scan or function
pairing). Proposed by ideate 2026-11-18.

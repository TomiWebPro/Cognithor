# Proposal: `traceback_explain` (dev)

Status: accepted by gate (2026-11-17) — built by dept/dev and merged to main by gate (2026-11-17); live in `apps/traceback_explain/`. See `proposals/README.md`.

## Purpose (the weakness)
The coding loop's back half is `… → terminal`/`python_sandbox` → `test_report`
→ `git`. `test_report` (pending) now gives a clean pass/fail gate from a test
log, but **diagnosis is still manual**: when a test or run fails, the raw
traceback is dumped as a wall of text and the agent must, every turn:

1. **Eyeball a wall of frames** — `FAILED tests/…` plus a multi-frame Python
   traceback is easy to skim wrong; the agent repeatedly re-reads it to find
   the one frame that is the actual error site.
2. **Re-open source by hand** — each frame names `file:line:func`; the agent
   must read the file, seek the line, and rebuild that context from scratch
   because tab state is recreated each turn and past-actions only keeps a
   truncated outcome.
3. **Lose the failure across turns** — there is no compact, structured record
   of exception type + ordered frames + the focused source line that the next
   `edit_file`/`patch_apply` can be planned against.

`traceback_explain` is a read-only **traceback parser**: given explicit error
`text` (or a path-guarded log file), it extracts the exception type/message and
a capped ordered list of frames (`file`, `line`, `func`, plus the referenced
source line read via `path_guard`), picks the deepest resolvable frame as the
`focus`, and emits a ready-to-paste `read_params` sketch for `read_from_file`.
It is deliberately distinct from `test_report` (which counts pass/fail and lists
failing-test *names*) — this app answers **"where and why did it break?"**. Pure
stdlib (`re` + `path_guard`), no execution, no writes, bounded, fully
human-observable in the simulator.

## Manifest sketch (`manifest.py`)
```python
MANIFEST = {
    "app_id": "traceback_explain",
    "name": "Traceback Explain",
    "description": (
        "Read-only traceback parser: extract exception type/message and capped "
        "ordered frames with path-guarded source lines, focus the deepest frame, "
        "and emit a ready-to-paste read_from_file params sketch. No execution."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🧭",
    "parameters": [
        {"name": "text", "type": "string", "description": "Explicit traceback/error text to parse (primary offline path).", "required": False},
        {"name": "path", "type": "string", "description": "Path-guarded log file to read instead of `text`.", "required": False},
        {"name": "working_dir", "type": "string", "description": "Root for resolving relative frame paths (default cwd).", "required": False},
        {"name": "focus_index", "type": "integer", "description": "1-based frame to focus; default deepest resolvable frame.", "required": False},
        {"name": "include_source", "type": "boolean", "description": "Read each frame's source line via path_guard (default true).", "required": False, "default": True},
        {"name": "max_frames", "type": "integer", "description": "Frame cap (max 30).", "required": False, "default": 12},
        {"name": "max_source_lines", "type": "integer", "description": "Source context lines per frame (max 10).", "required": False, "default": 3},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when a traceback was parsed.", "required": True},
        {"name": "exception_type", "type": "string", "description": "Exception class name (e.g. ValueError).", "required": False},
        {"name": "exception_message", "type": "string", "description": "Exception message text.", "required": False},
        {"name": "frames", "type": "list", "description": "Capped [{file, line, func, source, skipped}] rows in traceback order.", "required": True},
        {"name": "frame_count", "type": "integer", "description": "Number of frames parsed.", "required": True},
        {"name": "focus", "type": "object", "description": "Focused frame {file, line, func, source}.", "required": False},
        {"name": "read_params", "type": "object", "description": "Ready-to-paste read_from_file params for the focus frame, e.g. {\"path\": \"...\"}.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when frames or source context were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Error on empty/unparseable input or an outside-root `path`.", "required": False},
    ],
    "config_schema": [
        {"name": "max_frames", "type": "integer", "label": "Max Frames", "description": "Maximum frames kept (1-30).", "required": False, "default": 12},
        {"name": "max_source_lines", "type": "integer", "label": "Max Source Lines", "description": "Source context lines per frame (1-10).", "required": False, "default": 3},
        {"name": "max_text_chars", "type": "integer", "label": "Max Input Chars", "description": "Traceback input char cap (max 8000).", "required": False, "default": 4000},
    ],
}
```

## Handler plan (`handler.py`)
- Class `TracebackExplainHandler(AppHandler)`; imports only
  `core.app.app_manager.AppHandler` and `apps._lib.*` (`path_guard`,
  `interface`, `output`). No cross-app imports, no core edits, no shell/exec.
- **Input:** `text` is the primary path; if only `path` is given, read it via
  `path_guard.resolve_fs_path` (outside-root → clean `success=False` error).
  Cap input with `output.truncate_text(max_text_chars)`; empty input → clean
  error.
- **Parse (stdlib `re`):** frame rows match
  `File "<path>", line <n>, in <func>` (tolerate indented/repeated frames and
  pytest-style `tests/...` paths); the terminal line matches
  `<ExceptionType>: <message>` and optional `E   <Type>: <msg>` variants.
  Keep frame order, cap at `max_frames`, set `truncated` if capped. If no frame
  and no exception line parse → `success=False` with a clean error (no silent
  empty result).
- **Source lines:** for each frame when `include_source`, resolve the frame path
  against `working_dir` via `path_guard.resolve_fs_path`; read the referenced
  line ± (`max_source_lines`//2) context, capped per frame via
  `output.truncate_text`. A frame whose path is outside allowed roots (or a
  missing file) is kept with `source=""` and `skipped="path not readable"`
  rather than failing the whole parse — diagnosis still succeeds.
- **focus:** default to the deepest *resolvable* frame (last frame with a
  source line), or `focus_index` when given (validate range). Expose `focus`
  and `read_params = {"path": <frame path>}` (plus a line hint field if the
  target app accepts one) ready to paste into `read_from_file`.
- **generate_interface:** `interface.build_interface` — header
  `[traceback_explain] (label)`, an exception line `ValueError: bad input`,
  a `Frames: N (focus: file:line in func)` line, then capped numbered
  `file:line in func — source` rows via `output.truncate_lines` (~30 lines).
  Empty hint: `execute with {"text": "<traceback>"}` or `{"path": "logs/fail.log"}`.
- **get_action_summary:** `traceback_explain: <Type> -> frames=N focus=<file:line>`.
- **State/echo:** stateless parse; when opened with a `tab_label`, return
  `_update_tabs` rewriting this app's own tab params with the last result
  summary so the diagnosis survives the per-turn context rebuild (the
  `test_report`/`stage_digest` pattern). No shared mutable state.
- **Safety:** deterministic, stdlib only; reads only path-guarded files; no
  writes, no shell, no network, no secrets; bounded frames/source/input. No new
  shared helper required (reuses `path_guard`/`interface`/`output`).

## Simulator test steps (observe, don't assert)
1. `python main.py -s` → select agent → install/enable `traceback_explain`.
2. `{"open_app": "traceback_explain", "params": {}}` → READ header + "Not
   executed yet" hint (`execute with {"text": ...}`).
3. Feed a sample traceback (create `crash.py` with a function raising
   `ValueError: bad input`, run it, pass stderr as `text`) → READ
   `ValueError: bad input`, `Frames: 2 (focus: crash.py:… in …)` and numbered
   frame rows carrying the referenced source line.
4. `{"op"-less execute with "focus_index": 1}` → READ the focus moved to the
   outer frame and `read_params` now points at that file.
5. `{"op"-less execute with "path": "logs/fail.log"}` (write the same
   traceback to a workspace log first) → READ the same structured result from
   the file path.
6. `{"path": "/etc/passwd"}` → READ clean `success=False` path-guard error;
   `{"text": "no traceback here"}` → READ clean unparseable error, no frames.
7. Long traceback with `max_frames: 2` → READ `truncated=True`, exactly 2
   frame rows; a frame pointing outside the workspace → READ it kept with
   `skipped="path not readable"`, parse still `success=True`.
8. `{"list_tabs": true}` → confirm `_update_tabs` kept a single explainer tab;
   `{"close_tab": "<id>"}` → close loop.

## Owning dept: **dev**
Rationale: it is the diagnosis step of the coding loop beside dev's
`code_grep`/`code_outline`/`text_diff`/`python_sandbox`/`test_report`, uses
`path_guard` exactly like other dev apps, and needs no new shared helper. Queue
rank: **second in the dev queue**, directly behind the pending `test_report` —
`test_report` gives the pass/fail gate, `traceback_explain` turns a failed run
into a focused `file:line` plus a ready-to-paste read, so the loop can go from
"a test failed" to "here is the failing line" without re-reading raw stderr
every turn.

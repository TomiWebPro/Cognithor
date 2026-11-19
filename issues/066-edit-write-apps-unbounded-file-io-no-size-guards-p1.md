# [P1] `edit_file`/`write_to_file` perform unbounded file I/O with no size/content guards

- Status: done
- Area: security
- Found: 2026-11-17 by cognithor-audit (run #current)
- App/core paths:
  - `apps/edit_file/handler.py:26-27,58-59,62-67` (`execute_edit_file`)
  - `apps/write_to_file/handler.py:16-23` (`execute_write_file`)
  - (contrast) `apps/read_from_file/handler.py:10-23` already caps preview for context, but edit/write have no analogous bounds

## Problem
File mutation apps operate on whole contents without limits:

- `edit_file` reads the entire target file into memory (`with open(...).read()`), performs `str.replace` over the full content, and rewrites the full file regardless of size.
- `write_to_file` accepts arbitrary `content` from params and writes it directly, creating parent dirs as needed, with no maximum length/size checks or guardrails.

```python
# apps/edit_file/handler.py
with open(abs_path, "r", encoding="utf-8", errors="replace") as f:
    content = f.read()
...
new_content = content.replace(old_string, new_string[, 1])
with open(abs_path, "w", encoding="utf-8") as f:
    f.write(new_content)

# apps/write_to_file/handler.py
with open(abs_path, "w", encoding="utf-8") as f:
    f.write(content)
bytes_written = len(content.encode("utf-8"))
```

A very large file/content can cause high memory/CPU use, long blocking I/O, and degrade or stall the agent/simulator turn. Results are small today, but the operations themselves are unbounded.

## Why it matters (vision link)
VISION.md: "Safe by default..." and "Lean and fast... bloat is the enemy." Unbounded filesystem mutations/reads inside app execution are unsafe-by-default for a harness that must stay responsive and human-drivable via the simulator.

## Suggested fix
App-shaped, one-session hardening (no core changes):
1. Introduce conservative size guards in both handlers (e.g. max file size to edit, max content bytes/chars to write) with clear, structured error results when exceeded; make limits constants/configurable via app params or existing app-config patterns if easy.
2. For `edit_file`, check `os.path.getsize` (and/or streamed/early checks) before full read and reject or safely handle oversized files; avoid loading/writing multi-hundred-MB files in one shot.
3. Keep normal small-file behavior unchanged and ensure interface/past-action summaries remain informative.
4. (Inventive) add a shared small helper in `apps/_lib/fs.py` or `apps/_lib/output.py` for byte/char size limit checks so future FS-mutating apps reuse consistent safe defaults.

## Builder notes
- Added app-local, conservative I/O size guards (no core or `apps/_lib/` edits). Both handlers use a 1 MiB hard cap (`_MAX_FILE_BYTES`) that per-agent app config may lower via `max_file_bytes`, never raise.
  - `apps/edit_file/handler.py`: `os.path.getsize` check before the full read (rejects oversized sources before any whole-file read/rewrite), plus a post-replacement encoded-size check so a growing replacement cannot trigger an oversized write. Error results carry `error`/`size`/`max_bytes`; success now reports `bytes_written`; interface renders the size/limit on error.
  - `apps/write_to_file/handler.py`: validates `content` is a string and measures UTF-8 byte length **before** `resolve_fs_path`/any filesystem work, rejecting oversized payloads with a structured error; reuses the computed byte count for `bytes_written`.
  - Manifests bumped to 1.0.1 with the cap documented in the description. Existing small-file behavior unchanged; no new params added (avoided per-turn affordance bloat).
- Verified by observation, not assertion:
  - `python3 tests/sim_observe.py` (full scripted human-simulation session) exit 0 — `write->read roundtrip: wrote=True`, `edit_file: success=True replacements=2`, "OBSERVE SESSION COMPLETE".
  - Live simulator CLI (`python3 -m cli_service.server -s`, the `-s` entry point) with a 1,048,592-byte payload/file: `write_to_file` returned "Content too large to write: 1048592 bytes exceeds the 1048576-byte limit", `edit_file` returned "File too large to edit: 1048592 bytes exceeds the 1048576-byte limit"; both errors visible in the rebuilt context past-actions. The oversized write target was not created and the oversized source file remained unchanged (all `x`), confirming rejection happens before I/O. A small write ("hello from simulator") succeeded.
  - Config override can only tighten: `max_file_bytes: 3` rejected a 6-byte write.
- Scope: only `apps/edit_file/{handler,manifest}.py`, `apps/write_to_file/{handler,manifest}.py`, and this issue file. No `core/`, `api_service/`, `endpoint/`, `apps/_lib/`, README.md, BATCH-QUEUE.md changes; no new issues/apps. Commit: `fix: 066-edit-write-apps-unbounded-file-io-no-size-guards`.

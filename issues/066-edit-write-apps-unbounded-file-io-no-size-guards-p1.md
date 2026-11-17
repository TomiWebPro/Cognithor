# [P1] `edit_file`/`write_to_file` perform unbounded file I/O with no size/content guards

- Status: open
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
(leave empty; builder fills in what it did + commit)

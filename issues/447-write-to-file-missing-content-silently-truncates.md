# [P1] Missing `content` silently truncates the target file

- Status: done
- Area: drift
- Found: 2026-11-27 by cognithor-app-audit-a (relay A, `write_to_file` review)
- App/core paths: `apps/write_to_file/manifest.py:18-23`,
  `apps/write_to_file/handler.py:170-173`, `apps/write_to_file/handler.py:76-79`,
  `apps/write_to_file/handler.py:185-188`
  (dispatch passes `action` straight through: `core/agent/runner.py:870`,
  `sim_agent_service/simulator.py:648`)

## Problem
`content` is declared `required=True` in the manifest, but the handler turns a
missing value into an empty string and performs the write anyway:

```python
# handler.py:172 (WriteFileHandler.execute)
content = params.get("content", "")   # absent -> ""
# handler.py:76-79 (execute_write_file)
content_bytes = len(content.encode("utf-8"))   # 0 -> passes the size check
...
with open(abs_path, "w", encoding="utf-8") as f:
    f.write(content)                   # truncates an existing file to 0 bytes
```

Nothing validates required params before `handler.execute(action)` on either
the runner or simulator path, so an agent that omits `content` gets a
**successful** write that empties an existing file, with no error and no
warning. Observed on this box:

```
file before: "IMPORTANT DATA"
execute({filePath: p})   # content omitted
-> {'success': True, 'path': p, 'bytes_written': 0}
file after:  ""          # truncated
```

The past-action summary (`handler.py:185-188`) is `Wrote 0 bytes to <path>` —
technically accurate but easy to read as a harmless no-op, so neither the model
nor a human stepping through the simulator sees that data was destroyed. The
sibling `filePath` omission fails cleanly via `resolve_fs_path` (`:92-98`);
there is no equivalent guard for `content`. This is the same anti-pattern as
#413 (`edit_file` missing `newString`) but in a different app: overwriting is
by design here, yet *absence of a required param* must not be indistinguishable
from an intentional empty write.

## Why it matters (vision link)
`VISION.md:26-27` — "Safe by default": forgetting a parameter is the normal
LLM failure mode, and here it is silent data loss rather than a recoverable
error. `VISION.md:32` — Drift: the manifest contract says `content` is required
while the handler accepts its absence. `VISION.md:22-23` — a human in the
simulator should see the same honest result the agent sees; success for an
accidental truncation is not honest.

## Suggested fix
In `WriteFileHandler.execute` (`handler.py:172`), stop defaulting `content` to
`""`: read `params.get("content")` and return
`{"success": False, "error": "content is required"}` when it is absent or
`None`, while preserving an explicit `""` as a legitimate empty-file write.
Add a smoke next to `test_directory_target_fails_cleanly`
(`tests/test_apps_write_to_file.py:58-74`) asserting an existing file's bytes
are unchanged and `success is False` when `content` is omitted. App-shaped
only; no `core/`, no shared helper needed. Verify with
`python3 -m pytest tests/test_apps_write_to_file.py -q` and
`python3 tests/sim_observe.py`.

## Builder notes
Batch-M2 (9964643, merged 860cbea): fix + regression test (tests/test_batch_m2_fixes.py, 22 pass); touched suites 74 + parity 46 pass, sim_observe green.

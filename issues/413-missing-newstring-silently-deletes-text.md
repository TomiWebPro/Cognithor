# [P1] Missing `newString` silently deletes the matched text

- Status: done
- Area: drift
- Found: 2026-11-26 by cognithor-app-audit-a (relay A, `edit_file` review)
- App/core paths: `apps/edit_file/manifest.py:24-29`, `apps/edit_file/handler.py:82-85`, `apps/edit_file/handler.py:258-265`, `apps/edit_file/handler.py:277-282`

## Problem
`newString` is declared `required=True` in the manifest, but both entry points
silently turn a missing value into an empty string:

```python
# handler.py:262 (execute)
params.get("newString", "")          # absent -> ""
# handler.py:82-83 (execute_edit_file)
if new_string is None:
    new_string = ""
```

The only related guard is `old_string == new_string` (`:84-85`), which never
fires for a non-empty `oldString`. So an agent that omits `newString` gets a
**successful** edit that deletes the matched text, with no error and no warning.
Observed on this box:

```
file before: "hello world\n"
execute({filePath: p, oldString: "world"})   # newString omitted
-> {'success': True, 'path': p, 'replacements': 1, 'bytes_written': 7}
file after:  "hello \n"
```

The past-action summary (`:277-282`) is `Edited <path> (1 replacement)`, so
neither the model nor a human stepping through the simulator can see that data
was destroyed. The sibling `oldString` case fails cleanly (`:80-81`, covered by
`tests/test_apps_edit_file.py:62-79`); there is no equivalent test for
`newString`.

## Why it matters (vision link)
`VISION.md:26-27` — "Safe by default": a small model forgetting a parameter is
the normal failure mode for an LLM-driven tool, and here the failure is silent
data loss rather than a recoverable error. `VISION.md:32` — Drift: the manifest
contract says `newString` is required, while the handler accepts its absence.
`VISION.md:22-23` — a human in the simulator should see the same honest result
the agent sees; this result reports success for a destructive no-op substitution.

## Suggested fix
In `EditFileHandler.execute` (`handler.py:262`), stop defaulting `newString` to
`""`: read it (e.g. `params.get("newString")`) and return
`{"success": False, "error": "newString is required"}` when it is absent or
`None`, mirroring the `oldString` guard at `:80-81`. Remove the `None -> ""`
coercion at `:82-83` so an explicit JSON `null` fails too. Add a test next to
`test_missing_old_string_fails_cleanly` (`tests/test_apps_edit_file.py:62-79`)
asserting `success is False`, `"newString" in error`, and that the file bytes
are unchanged. App-shaped only; no `core/`, no shared helper needed. Verify with
`python3 -m pytest tests/test_apps_edit_file.py -q` and `python3 tests/sim_observe.py`.

## Builder notes
Batch-M2 (9964643, merged 860cbea): fix + regression test (tests/test_batch_m2_fixes.py, 22 pass); touched suites 74 + parity 46 pass, sim_observe green.


# [P1] `diagnose` reads and returns service-denied credential files — the #182 deny-list is absent from all three of its path readers

- Status: done
- Area: security
- Found: 2026-11-29 by cognithor-audit (run #issue-finder-2026-11-29)
- App/core paths:
  - `apps/diagnose/handler.py:328-345` — `_frame_source()` takes a model-supplied traceback frame `file`, resolves it with the containment-only guard, then opens it and copies numbered lines into `fr["source"]`
  - `apps/diagnose/handler.py:350-366,888` — `explain` mode parses arbitrary inline traceback text and calls `_frame_source()` for every frame when `include_source` defaults to `True`
  - `apps/diagnose/handler.py:443-458` — `_acquire_source()` does the same for a model-supplied `path` (NUL sniff is the only content check)
  - `apps/diagnose/handler.py:187-240` — `_read_text_source()`, the shared inline-or-path loader for `report`/`explain`, also resolves and opens without a service-path check
  - `apps/_lib/path_guard.py:35-64,74-119` — shared `resolve_fs_path()` checks allowed-root containment only, never the #182 service-path policy
  - `apps/read_from_file/handler.py:15-41,97-103` — the local `_service_path_error()` stand-in that denies these same paths in the five guarded apps
  - `apps/diagnose/handler.py:900-968` — the returned `frames[].source` is stored in `state["last"]`, persisted into the tab's `diagnose_state` params and the tab-less `_STATE` fallback

## Problem

Done #182 established a non-overridable rule that apps must not read service-owned/credential paths (`<repo>/data`, `<repo>/.git`, `.env`, `.git-credentials`, `.netrc`, `*.pem`, `*.key`, `*.p12`, `*.pfx`). Five apps enforce it locally; `diagnose` has three path readers that call the same containment-only `resolve_fs_path()` and then `open()` with no policy check at all.

Observed read-only on this checkout (cwd `/home/tomi/Cognithor`, `app_config={}`) with a `.env` file in the temp allowed root:

```
read_from_file('/tmp/opencode/secpath_probe/.env', 200, {})
  -> success=False, error="Service configuration paths are not accessible to apps (issue #182)"

diagnose {"mode":"explain",
          "text":"Traceback (most recent call last):\n  File \"/tmp/opencode/secpath_probe/.env\", line 1, in load_env\nValueError: boom"}
  -> success=True,
     frames[0].source = "1: API_KEY=sk-1234567890abcdefGHIJKLMNOP\n2: DB_PASSWORD=hunter2secret"
```

The frame's `file` is ordinary model-controlled text inside a traceback — no path traversal or jail escape is involved. The path is inside the allowed roots, so `resolve_fs_path()` accepts it; the only remaining check is a 1 MiB NUL sniff, which text credentials pass. The same shape works for `.git/config` (inside the default workspace root) through `_frame_source` and for `path=".git/config"` in `repro`/`cluster` modes through `_acquire_source`. The bytes are returned in the `frames` result and written into `diagnose_state` by `DiagnoseHandler.execute()` (`handler.py:958-968`), so they survive into the saved world rather than being a transient error.

Non-duplication:
- #510 is the same #182 content-disclosure class but explicitly scoped to `code_grep`'s `os.walk`/`open` sink; it does not name `diagnose` or the traceback-frame path.
- #483 is P2 and explicitly **metadata-only** (`list_directory`/`file_search`/`file_watch`: path, size, mtime). Its step 2 merely suggests auditing `diagnose` in passing; it describes no content reader and no credential bytes.
- #244 targets `diagnose`'s *unbounded read size* (1 MiB × 100 frames), not which files may be read; fixing its byte budget leaves this disclosure fully open.
- #338 and #469 are different apps with a raw-DB-byte sink, and neither names `diagnose`.

## Why it matters (vision link)

`VISION.md:31` names "secrets" as a first-class audit lens; `VISION.md:26-27` requires "Safe by default … no secrets in code." A boundary that hides a file's bytes from `read_from_file` but hands the same bytes to the model through a crafted traceback is not a coherent boundary. `agent.md:20-24` makes the persisted tab state the agent's authoritative world, so a credential copied into `diagnose_state` is not a one-turn leak.

## Suggested fix

App-shaped, one session; no `core/` edit.

1. Add the #182 stand-in locally in `apps/diagnose/handler.py` by mirroring `apps/read_from_file/handler.py:15-41` (`_service_path_error()`), or — if the gate-owned helper from #510/#483 has landed — call that shared helper instead. Builders must not edit `apps/_lib/` themselves (`COORDINATION.md:19,24`).
2. Call it on the **fully resolved** path immediately after each `resolve_fs_path()` at `handler.py:230`, `:332` and `:452`, before any `open()`. On denial, keep the app's existing error shape: `_frame_source()` should set `skipped` to the policy error, and `_acquire_source()`/`_read_text_source()` should raise/return the same observable "Service configuration paths are not accessible to apps (issue #182)" result that `read_from_file` returns. No denied bytes in `frames`, `state_json`, tab params or past actions.
3. Keep the existing containment guard, NUL sniff, caps (#244) and `include_source` default unchanged; this adds the missing policy layer only.
4. Verify by observation, not assertion (agent.md rule 1): in `python -m cli_service.server -s` / `tests/sim_observe.py`, confirm a normal in-repo traceback still shows source lines, while a frame pointing at `.env`, `.git/config` or `data/cognithor.db` is denied with a visible reason in the rebuilt tab. Run `python3 -m pytest tests/test_apps_diagnose.py -q` if present.

## Builder notes
Batch-M1 (a4ce2c7, merged 5924e64): fix + regression/baseline test; targeted suites + sim_observe green.

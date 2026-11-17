# [P0] file_watch bypasses filesystem path jail and allowed-root checks

- Status: done
- Area: security
- Found: 2026-11-17 by cognithor-audit (run #manual)
- App/core paths: `apps/file_watch/handler.py:24-70`, `apps/file_watch/handler.py:88-116`, `apps/file_watch/handler.py:187-201`; compare guarded pattern in `apps/_lib/path_guard.py:35-53,70-139` and `apps/file_search/handler.py:51-58`

## Problem
`file_watch` resolves and traverses user-supplied paths with plain `os.path.abspath`/`os.path.expanduser` + `os.stat`/`os.scandir`/`os.walk` and never applies `apps._lib.path_guard.resolve_fs_path` or any allowed-root/symlink-escape policy.

```python
# apps/file_watch/handler.py
def _build_snapshot(path: str, recursive: bool = False, include_hidden: bool = False) -> tuple[dict | None, str | None, str]:
    abs_path = os.path.abspath(os.path.expanduser(path or ""))
    if not path:
        return None, "path is required", abs_path
    if not os.path.exists(abs_path):
        return None, f"Path not found: {abs_path}", abs_path
    ...
    if os.path.isfile(abs_path):
        snapshot["."] = _entry_info(abs_path, is_dir=False)
        return snapshot, None, abs_path
    if not os.path.isdir(abs_path):
        return None, f"Not a file or directory: {abs_path}", abs_path

    if recursive:
        for dirpath, dirnames, filenames in os.walk(abs_path, followlinks=False):
            ...
    else:
        with os.scandir(abs_path) as it:
            ...
```

`execute_file_watch` returns the full snapshot over the collected path and, when `tab_label` is present, persists it into tab params via `_update_tabs` (`handler.py:88-116,187-201`). Other filesystem apps (`read_from_file`, `write_to_file`, `edit_file`, `list_directory`, `file_search`) route through `resolve_fs_path` and reject out-of-root targets; `file_watch` is not covered by issue 013's listed app set.

## Why it matters (vision link)
Violates VISION "Safe by default: `terminal` jailed, network calls capped..." and auditor lens "Security: unjailed shell, unbounded fetch..." / "file system jail issues" spirit. It allows an agent to observe arbitrary filesystem metadata outside intended roots and leak structure into results, past actions, and persisted tab state, breaking the harness safety boundary for app-shaped capabilities.

## Suggested fix
- In `apps/file_watch/handler.py`, resolve `path` via `resolve_fs_path(path or ".", app_config=params.get("_app_config"), default=".", must_exist=True, expect=None or dir-as-needed)` before any stat/scan/walk; reject/normalize with `path_error_result` on failure so behavior is observable and consistent.
- Ensure recursive/non-recursive snapshot building operates only within the resolved allowed root and does not follow symlink escapes outside policy.
- Keep the change app-local (no core edits) and preserve existing snapshot/diff semantics for allowed paths.

## Builder notes
- `apps/file_watch/handler.py`: now imports `resolve_fs_path`/`path_error_result` from `apps._lib.path_guard`; `_build_snapshot` resolves `path` via `resolve_fs_path(..., app_config=app_config, default=".", must_exist=True)` before any `stat`/`scandir`/`walk` and returns normalized guard errors; `execute_file_watch`/`FileWatchHandler.execute` pass `params.get("_app_config")`. Snapshot/diff/tab-update semantics unchanged for allowed paths.
- Observed: `python3 tests/sim_observe.py` (file_watch baseline success/entries=4, diff has_changes=True with added/removed/modified as before). Scripted simulator-style drive via dispatch helpers: `open file_watch` (tab_label watch1) -> `execute` on temp work dir -> `context` showed `[file_watch]` tab and snapshot results; `python main.py -s` available for interactive step-in (non-interactive dispatch used here mirrors `_dispatch`/AppTabManager path). No commit created.

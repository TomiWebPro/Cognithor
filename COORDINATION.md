# Cognithor Department Coordination (binding for all scheduler loops)

## Model
An app = `apps/<app_id>/` with `manifest.py` + `handler.py`. Directory name MUST equal `manifest["app_id"]`.
Apps import only `core.app.app_manager.AppHandler` + `apps._lib.*`, never each other.
Discovery (`AppRegistry.scan_apps_directory` + `AppTabManager.scan_app_handlers`) is automatic; no core edits ever.

## Departments = fixed app_id ownership (single-writer)
| Dept | Worktree / branch | Owns these app dirs (ONLY these) |
|---|---|---|
| fs | `~/Cognithor-wt/fs` / `build/fs` | `read_from_file`, `list_directory`, `write_to_file`, `edit_file`, `file_search`, `file_watch`, `sqlite_query` + new local apps assigned in `queues/fs.md` |
| net | `~/Cognithor-wt/net` / `build/net` | `fetch_url`, `web_search`, `feed_reader`, `http_api` |
| mem | `~/Cognithor-wt/mem` / `build/mem` | `memory_search`, `cron_job`, `reminder`, `notify` |
| dev | `~/Cognithor-wt/dev` / `build/dev` | `git`, `python_sandbox`, `terminal` |
| media | `~/Cognithor-wt/media` / `build/media` | `pdf_reader`, `csv_table`, `image_describe`, `workflow` |
| fix | `~/Cognithor-wt/fix` / `build/fix` | issue fixes (code outside dept-owned app dirs + issue status flips) |
| check | per-dept worktree (read-only, commit nothing) | verify `build/<dept>` before merge: manifest parses, handler contract, sim smoke, owned-paths only; verdict per app/issue |
| ideate | `~/Cognithor` (main) | `apps/IDEAS.md`, `proposals/`, `queues/*.md` ranking only |
| gate | `~/Cognithor` (main) | merges `build/*` → main, `README.md`, `BATCH-QUEUE.md`, `apps/_lib/` (SOLE editor) |
| audit | `~/Cognithor` (main) | new files in `issues/` ONLY (never edit existing status) |

## Hard rules
1. Builders: up to 2 apps per run, one commit per app. Work only your queue. Verify each via `tests/sim_observe.py` semantics (open → execute → READ context). App work never touches `apps/_lib/`, `README.md`, `BATCH-QUEUE.md`, `issues/`. `core/`, `api_service/`, `endpoint/` change only through the reviewed-core lane (issue #353): security, runtime, or cross-cutting fixes via the fix/gate lane, each stating why an app-shaped fix is insufficient.
2. Missing shared helper? Do NOT edit `apps/_lib/` — write `proposals/_lib-requests.md` (gate owns `_lib/`).
3. Testing = observe, don't assert (agent.md binding). One smoke per app. Simulator is the contract; simulator/runner drift = P0, stop and file via gate.
4. Fix loop: oldest open P0 first, then P1. Never touch dept-owned app dirs. Flip Status + fill Builder notes in the issue file you fixed.
5. Gate: idempotent. If no new `build/*` commits since last gate, report NO-OP exit 0. Else merge ONLY branches whose latest `<dept>-check` verdict is PASS (see 7), run `tests/sim_observe.py`, READ full output, regenerate README table, update `BATCH-QUEUE.md`, mark accepted proposals. Only gate merges to main.
6. Chains: builders `--trigger` their `<dept>-check`; checks `--trigger cognithor-gate` (SUCCESS only — failed checks don't wake gate); `cognithor-audit-v2 --trigger cognithor-fix`; `cognithor-fix --trigger cognithor-fix-check`; `cognithor-ideate --trigger` all 5 builders (fan-out). Timer crons are fallback.
7. Gate merges ONLY branches whose latest `<dept>-check` run verdict is PASS — inspect via `python3 ~/opencode-scheduler/scheduler.py state cognithor-<dept>-check` before merging; skip un-checked/FAIL branches and report them. Gate still re-runs `sim_observe.py` after merge as final proof.
8. Commit messages: `dept/<dept>: add <app_id> app` / `fix: <issue> ...` / `gate: merge ...`. Check jobs are read-only: commit nothing.

# [P1] `code_gate` ingest reads and re-emits service-denied credential files (`.git/config`, `.env`, `*.pem`)

- Status: done
- Area: security
- Found: 2026-11-29 by cognithor-audit (issue-finder, run #issue-finder-2026-11-29)
- App/core paths:
  - `apps/code_gate/handler.py:116-132` — `_read_direct()` resolves a model-supplied `path` through `resolve_fs_path()` and opens it with no service-path deny-list check
  - `apps/code_gate/handler.py:628-658` — `run_ingest()` returns the whole file as `clean_text` and re-embeds it in `next_hint` when `safe=True`
  - `apps/code_gate/handler.py:612` — `INJ_RULES` redacts only prompt-injection phrases / long base64; it does not match `KEY=value` secrets or credential-helper URLs
  - `apps/code_gate/handler.py:811` (dispatch) and `:828-834` — full result persisted into the labeled tab via `_update_tabs`
  - `apps/_lib/path_guard.py:35-64,99-119` — shared guard enforces containment only; no service-path policy
  - Contrast: `apps/read_from_file/handler.py:12-41` — the non-overridable `_service_path_error()` deny-list (`data/`, `.git/`, `.env`, `*.pem`, …) that `code_gate` omits

## Problem

`resolve_fs_path()` confines the path to the allowed roots, which include the repository
working directory. It does **not** apply the service-owned-path deny-list that
`read_from_file` (issue #182) and several other content readers enforce. A model can call:

```json
{"command": "execute", "app_id": "code_gate",
 "params": {"mode": "ingest", "path": ".git/config"}}
```

```python
# apps/code_gate/handler.py:122-127
raw_path = str(params.get("path") or "").strip()
wd = str(params.get("working_dir") or cfg.get("working_dir", ".") or ".").strip() or "."
cand = raw_path if os.path.isabs(raw_path) else os.path.join(wd, raw_path)
resolved = resolve_fs_path(cand, app_config=cfg, expect="file", must_exist=True)
with open(resolved, "rb") as fh: data = fh.read(MAX_BYTES + 1)   # no deny-list check
```

`run_ingest()` then scans for injection phrases only and returns the file verbatim:

```python
# apps/code_gate/handler.py:652-658
safe = not spans
clean_text, clean_tr = _redact("\n".join(lines), kept, max_chars)
...
if safe:
    next_hint = _capstr(json.dumps({"app_id": "claim_extract",
                                    "action": {"text": clean_text}}, ...), 600)
return {..., "clean_text": clean_text, "next_hint": next_hint, ...}
```

Because `INJ_RULES` (`:612`) never matches `KEY=value` or a `helper = ... token=...`
credential URL, `safe=True` and the entire file is returned in **both** `clean_text`
and `next_hint`, then persisted into tab params at `:833-834` — so the secret is
re-rendered on every subsequent turn. The same bypass applies to a workspace `.env`,
`*.pem`, `*.key`, or `endpoint_config.json`.

This is not covered by open #510 (`code_grep` only), #522 (`diagnose` only), #469
(`text_diff`), #338 (`csv_table`), or #483 (metadata enumeration only). No existing
issue names `code_gate` for service-path content disclosure; done #177 concerns glob
`..` jail escapes, a different defect.

## Why it matters (vision link)

VISION.md:31 — "Security: unjailed shell, unbounded fetch, missing timeouts, secrets";
VISION.md:27 — "Safe by default: ... no secrets in code." The harness deliberately
keeps service DBs, `.env` and credentials out of the agent's tab world; this reader
hands them straight to the model and pins them into the rebuilt context every turn.
It is the same class already being swept app-by-app (#338/#469/#510/#522) and
`code_gate` is an unpatched instance, not a duplicate of any one of them.

## Suggested fix

App-shaped, one-session fix, no core edits:

1. In `apps/code_gate/handler.py`, add the `_service_path_error()` deny-list from
   `apps/read_from_file/handler.py:12-41` verbatim (same five directories/file names
   and `.pem/.key/.p12/.pfx` suffixes) and call it on the resolved path in
   `_read_direct()` at `:126-127`, returning `path_error_result(...)` when denied.
2. Do the same for every other `open()`/path-reader call site in this handler that
   accepts a model-supplied path (e.g. `_collect_py` at `:161-189` already re-validates
   the jail but not the service deny-list).
3. Do NOT edit `apps/_lib/` (gate-owned). If a shared helper is wanted, add a request
   to `proposals/_lib-requests.md` referencing this issue and #510/#522, but land the
   local guard first so the leak is closed this run.

## Builder notes
Batch-M1 (a4ce2c7, merged 5924e64): fix + regression/baseline test; targeted suites + sim_observe green.


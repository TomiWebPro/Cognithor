# Proposal: `secret_scan` (dev)

Status: accepted by gate (2026-11-17) — ranked third in `queues/dev.md`
(after the pending `test_report` and `traceback_explain`); pending build.
See `proposals/README.md`.

## Purpose (the weakness)
The coding loop is `list_directory` → `code_grep`/`code_outline` →
`read_from_file` → `edit_file`/`patch_apply` → `text_diff` →
`terminal`/`python_sandbox` → `test_report` → `git`. Its last two steps cover
*correctness* but not *safety*: `test_report` (pending) gives a pass/fail gate and
`traceback_explain` (pending) points at the failing line, but nothing checks that
an edit or a staged patch did not introduce a credential before it is committed.
Concretely, agents:

1. **Commit secrets by accident** — an `api_key = "..."`, a pasted PEM private
   key, a JWT or a Slack/GitHub token in an edited file is invisible in a wall of
   `text_diff`/`git diff` output; the agent eyeballs the diff and ships it.
2. **Have no compact safety signal** — unlike `test_report`'s `ok`, there is no
   `ok=false` "stop before commit" flag gating `git`, so the loop either skips
   the check or re-reads raw diffs every turn to guess at risk.
3. **Cannot audit a patch systematically** — path-guard bypass via an absolute
   path, or a high-entropy blob buried in a long file, is easy to miss when the
   context is rebuilt from scratch each turn.

`secret_scan` is a read-only **credential scanner**: given explicit `text` (e.g.
the diff from `text_diff`, or pasted file content) or one or more path-guarded
files, it detects secret-shaped patterns (private-key headers, cloud/API tokens,
password/secret assignments, JWTs, and high-entropy candidate blobs), emits a
capped list of `{path, line, type, redacted_snippet}` findings with a `ok` flag
and a ready-to-paste `git` safety hint. It does **not** modify or commit anything
— it is a pre-commit inspection step. Pure stdlib (`re`, `math`, `urllib.parse`
+ `path_guard`), bounded, fully human-observable in the simulator.

## Manifest sketch (`manifest.py`)
```python
MANIFEST = {
    "app_id": "secret_scan",
    "name": "Secret Scan",
    "description": (
        "Read-only pre-commit credential scanner over explicit text or "
        "path-guarded files: private keys, API/cloud tokens, password/secret "
        "assignments, JWTs and high-entropy candidates -> capped findings with "
        "redacted snippets, an ok flag and a git safety hint. No writes or "
        "execution."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🔐",
    "parameters": [
        {"name": "text", "type": "string", "description": "Explicit text/diff to scan (takes priority over paths).", "required": False},
        {"name": "paths", "type": "list", "description": "Path-guarded files/dirs to scan when text is absent.", "required": False},
        {"name": "working_dir", "type": "string", "description": "Root for resolving relative paths (default cwd).", "required": False},
        {"name": "max_findings", "type": "integer", "description": "Max finding rows retained (max 30).", "required": False, "default": 12},
        {"name": "min_entropy", "type": "float", "description": "Shannon entropy threshold for generic candidates (default 4.0).", "required": False, "default": 4.0},
        {"name": "allow_placeholders", "type": "boolean", "description": "Ignore obvious placeholders (example/dummy/xxx/<...>) (default true).", "required": False, "default": True},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when input was scanned (even if findings > 0).", "required": True},
        {"name": "findings", "type": "list", "description": "Capped [{path, line, type, reason, redacted}] rows.", "required": True},
        {"name": "finding_count", "type": "integer", "description": "Number of findings retained.", "required": True},
        {"name": "scanned", "type": "integer", "description": "Number of text units/files actually scanned.", "required": False},
        {"name": "ok", "type": "boolean", "description": "True when finding_count == 0 (safe to commit).", "required": True},
        {"name": "git_hint", "type": "string", "description": "Capped 'review before git commit' hint when findings exist.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when findings or input were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Error on empty input, unreadable/outside-root path or bad params.", "required": False},
    ],
    "config_schema": [
        {"name": "fs_allow_roots", "type": "string", "label": "Allowed Roots", "description": "Roots a scanned path must stay inside (workspace + temp by default).", "required": False, "default": ""},
        {"name": "max_findings", "type": "integer", "label": "Max Findings", "description": "Maximum finding rows retained (1-30).", "required": False, "default": 12},
        {"name": "max_file_bytes", "type": "integer", "label": "Max File Bytes", "description": "Cap on bytes read per file (max 512000).", "required": False, "default": 200000},
    ],
}
```

## Handler plan (`handler.py`)
- Class `SecretScanHandler(AppHandler)`; imports only
  `core.app.app_manager.AppHandler` and `apps._lib.*` (`interface`, `output`,
  `path_guard`). No cross-app imports, no core edits, no shell/execution/network.
- **Input source (two paths):**
  1. Explicit `text` wins — pure, offline, human-drivable path (e.g. paste a
     `text_diff` unified diff).
  2. Else each entry in `paths` is resolved with
     `path_guard.resolve_fs_path(..., app_config=_app_config, working_dir=...,
     expect="file", must_exist=True)`; read at most `max_file_bytes`, decode with
     replacement, reject NUL/binary. An outside-root/denied path is a clean
     `success=False` error (never silently skipped). Neither source → error with
     a hint to pass `text` or `paths`.
- **Detection (stdlib `re` + `math`, no execution):**
  - PEM private-key header (`-----BEGIN ... PRIVATE KEY-----`).
  - Cloud/token shapes: AWS access key `AKIA[0-9A-Z]{16}`, Slack `xox[baprs]-…`,
    GitHub `gh[pousr]_…`, generic `Bearer <token>`, and JWT
    `eyJ…\.eyJ…\.[A-Za-z0-9_-]+`.
  - Assignment patterns: `(api[_-]?key|secret|token|password|passwd|pwd)\s*[:=]\s*['"]?(\S+)`.
  - Generic high-entropy candidate: a quoted/longenough blob whose Shannon
    entropy ≥ `min_entropy` and that is not an obvious placeholder — reported
    as type `entropy_candidate`, reason includes the entropy score.
  - With `allow_placeholders`, skip values matching `example|dummy|sample|xxx|PLACEHOLDER|<...>|changeme` (case-insensitive) to cut false positives.
  - **Findings:** `{path, line (1-based), type, reason, redacted}` where
    `redacted` masks the middle of the value (`AKIA…****…ABCD`) so the finding is
    readable but the secret is not echoed. Cap at `max_findings`, set
    `truncated`; `ok = (finding_count == 0)`.
  - No findings is a valid result (`success=True, ok=True`) — unlike
    `test_report`, an empty scan is not an error.
- **Result:** `success`, `findings`, `finding_count`, `scanned`, `ok`,
  `git_hint` ("Review N findings before `git commit`" or empty), `truncated`,
  and `past_action_summary`. Execution is read into `_update_tabs` self-tab
  rewrite when `_tab_label` is present (standard pattern).
- **generate_interface:** `interface.build_interface` — header
  `[secret_scan] (label)`, `Findings: N  ok=<bool>`, capped
  `path:line  type  redacted` rows via `output.truncate_lines` (~25 lines); a
  `Verify:` hint to re-run after fixing. Empty hint:
  `execute with {"text": "<diff or file content>"}` or `{"paths": ["src/app.py"]}`.
- **get_action_summary:** `secret_scan: ok=<bool> findings=N`.
- **Safety:** read-only, deterministic, stdlib only; path-guarded file reads;
  bounded bytes/findings; secrets never echoed in clear (redacted snippets);
  no writes, no shell, no network, no new shared helper (reuses
  `interface`/`output`/`path_guard`).

## Simulator test steps (observe, don't assert)
1. `python main.py -s` → select agent → install/enable `secret_scan`.
2. `{"open_app": "secret_scan", "params": {}}` → READ header + "Not executed
   yet" hint.
3. `{"command": "execute", "app_id": "secret_scan", "action": {"text": "api_key = \"AKIA1234567890ABCDEF\"\npassword = 'hunter2'"}}`
   → READ `ok=false`, two findings with `type` (`aws_key`/`assignment`) and
   redacted snippets (no clear secret in the tab).
4. Feed a PEM header and a JWT → READ those finding types too.
5. Execute with clean text (`"def add(a, b): return a + b"`) → READ
   `success=true`, `findings=[]`, `ok=true`.
6. Execute with `{"paths": ["<a saved file with a secret>"]}` → READ the same
   structured finding with `path:line`; `{"paths": ["/etc/passwd"]}` → READ a
   clean path-guard `success=false` error.
7. `{"allow_placeholders": true}` on `api_key = "example"` → READ no finding
   (placeholder ignored); with a high-entropy blob → READ an
   `entropy_candidate` finding carrying its score.
8. Multi-secret text with `max_findings: 1` → READ `truncated=true` and one row;
   empty `text` → READ a clean `success=false` error.
9. `{"list_tabs": true}` → confirm `_update_tabs` kept a single scanner tab;
   `{"close_tab": "<id>"}` → close loop.

## Owning dept: **dev**
Rationale: it is the pre-commit safety gate of the coding loop beside dev's
`text_diff`/`test_report`/`traceback_explain`/`git`, uses `path_guard` exactly
like other dev apps, and needs no new shared helper. Queue rank: **third in the
dev queue**, directly behind the pending `test_report` (pass/fail gate) and
`traceback_explain` (diagnosis) — those answer "does it work / where did it
break?", this answers "is it safe to commit?", so the loop ends with a green
correctness *and* safety signal before `git`.

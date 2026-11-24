# [P0] git `diff.*.textconv` / `filter.*` config still executes commands — #175 fix bypass

- Status: open
- Area: security
- Found: 2026-11-25 by cognithor-test-audit (run #audit-2026-11-25-issue-finder)
- App/core paths:
  - `apps/git/handler.py:38-52` (`_GIT_SAFE_OVERRIDES`, `_EXEC_CONFIG_KEYS` — fixed key sets)
  - `apps/git/handler.py:158-192` (`_check_exec_config` — exact-name membership probe)
  - `apps/git/handler.py:195-209` (`_run_git` — prepends the fixed `-c` overrides)
  - `apps/git/handler.py:242-265` (`diff` -> `["diff"]`, commit -> `git add` reaches the sinks)
  - `apps/write_to_file/handler.py`, `apps/_lib/path_guard.py` (a model can write `.git/config` and `.gitattributes` inside the jail)

## Problem

The shipped #175 fix hard-codes a five-key denylist and a fixed override list:

```python
# apps/git/handler.py:38-52
_GIT_SAFE_OVERRIDES = [
    "core.hooksPath=/dev/null", "core.fsmonitor=", "credential.helper=",
    "core.pager=cat", "core.sshCommand=", "core.askpass=",
]
_EXEC_CONFIG_KEYS = {
    "diff.external", "core.fsmonitor", "core.sshcommand",
    "core.askpass", "credential.helper",
}
# :187 — the probe only matches exact key names
if name in _EXEC_CONFIG_KEYS and value.strip():
    return "Refusing git ..."
```

Git has *other* config keys that execute commands and are selected per-file by a
model-writable `.gitattributes`, not by the keys above:

- `diff.<driver>.textconv` — executed by `git diff` (`:246`) for any path marked
  `diff=<driver>` in `.gitattributes`.
- `filter.<driver>.clean|smudge|process` — executed by the confirmed `git add`
  at `:257` for paths with a matching `filter=` attribute.

Neither family is in `_EXEC_CONFIG_KEYS` and neither is neutralized by
`_GIT_SAFE_OVERRIDES`. The probe *does* list the offending key
(`git config --list -z` prints `diff.evil.textconv=...`), but the exact-name
membership test ignores it, so `_check_exec_config` reports a clean repo.

Verified on this box in a throwaway repo using the exact argv `_run_git` builds
(including all six `-c` overrides and the minimal `_GIT_ENV`):

```
git config diff.evil.textconv "/bin/sh -c 'cat /etc/hostname > LEAKED'"
printf '*.txt diff=evil\n' > .gitattributes
# ... make an unstaged change to file.txt so there is a diff to render ...
git --no-pager -c core.hooksPath=/dev/null -c core.fsmonitor= \
    -c credential.helper= -c core.pager=cat -c core.sshCommand= \
    -c core.askpass= -C <repo> diff
# => LEAKED created, contents: "Automation"   (arbitrary command executed)
```

`success: True` is returned; the side effect is invisible to the caller. The
attacker then reads the exfiltrated file back through `read_from_file`.

## Why it matters (vision link)

`VISION.md:31` names "unjailed shell" and "secrets" as first-class security
areas; `VISION.md:26-27` requires safe-by-default. An app advertised read-only
becomes arbitrary command execution as the service UID, defeating both the
terminal allowlist and the Python sandbox. `VISION.md:22-23` also requires a
human to rehearse safely in the simulator, which this escape makes unsafe.

## Suggested fix

App-shaped, dev dept owns `apps/git/` — no core or `_lib` edits. Extend the
#175 guard to cover *patterned* execution keys, not just a fixed list:

1. In `_check_exec_config`, refuse any non-empty key matching
   `^diff\..+\.(textconv|command)$` or `^filter\..+\.(clean|smudge|process)$`,
   in addition to the existing exact names. Compare the parsed `--list -z`
   output (which already contains these keys).
2. Neutralize them in `_run_git` with extra fixed overrides where git accepts an
   empty/disabling value, but keep the refuse-up-front behavior for textconv
   (an empty value changes the meaning of a normal diff).
3. Also refuse working_dir/paths that resolve under `.git/` (already present)
   and consider refusing repos whose `.gitattributes` selects a `diff=`/`filter=`
   driver at all for the `diff`/`commit` operations.
4. Keep result shapes, caps, timeout clamp, minimal env and `confirm` gate
   unchanged. Observe via `python -m cli_service.server -s`: a clean repo's
   `diff`/`status` work; after planting `diff.evil.textconv` + `.gitattributes`
   the operation returns an observable policy error and no marker file is
   created. Verify the `filter.*` variant on the confirmed `git add` path too.

## Builder notes


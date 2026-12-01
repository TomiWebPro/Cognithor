# [P1] `terminal` child inherits the full host environment — shell/unrestricted modes leak the DB key and provider API keys into agent-visible output

- Status: done
- Area: security
- Found: 2026-11-27 by cognithor-audit (run #issue-finder-2026-11-27)
- App/core paths:
  - `apps/terminal/handler.py:406-415` — `subprocess.run(...)` has **no `env=` argument**, so the child inherits `os.environ`;
    `:151-161` (`allow_shell = _as_bool(cfg.get("allow_shell"), mode == "unrestricted")`) and the manifest's
    `mode=unrestricted` / `extra_binaries` knobs are the config paths that turn this into a disclosure.
  - `apps/terminal/handler.py:220-224` — the metacharacter guard is skipped entirely when `allow_shell` is on
    (`if not policy["allow_shell"] and _FORBIDDEN_CHARS.search(command):`), so `$VAR` and `$(...)` reach `/bin/sh`.
  - `apps/terminal/handler.py:237-245` — the binary allowlist checks only `argv[0]`; in shell mode the whole
    command runs through `/bin/sh`, so any env-printing builtin/command inside it is unconstrained.
  - `apps/terminal/handler.py:419-429, 470-507, 539` — the captured `stdout` is returned verbatim (capped only by
    char count), written into the tab's `params`, and re-rendered into the interface on every turn.
  - Contrast — the two sibling subprocess apps already treat env inheritance as a security boundary:
    `apps/python_sandbox/handler.py:24-28` (`_SANDBOX_ENV`, comment "environ may carry host secrets (tokens, keys)")
    and `:342` (`env=_SANDBOX_ENV`); `apps/git/handler.py:22-33` (`_GIT_ENV`, comment "It carries provider API
    keys, the JWT secret and DB key material") and `:246,280` (`env=_GIT_ENV`). `terminal` is the only remaining
    subprocess-spawning app with no `env=`.
  - Real secrets that live in that environment: `secure_db_service/key_manager.py:11`
    (`DEFAULT_KEY_ENV_VAR = "COGNITHOR_DB_KEY"`, the at-rest SQLCipher key) and
    `endpoint/config.py:10,29-64` (`ENDPOINT_VAR_PREFIX = "COGNITHOR_"`, `COGNITHOR_<provider>_api_key`).
  - Non-duplication: open #424/#425 concern the *filesystem* jail (path-qualified `date`, `sandbox_filesystem`
    in unrestricted mode); #297/#337/#209/#252/#255 are secrets in *network/API responses*. Done #002 listed
    "no environment restrictions" among many missing controls, but its Builder notes implemented only the
    allowlist/metachar/timeout/output caps — the `env=` omission was never fixed. The `allow_shell` /
    `mode=unrestricted` paths that expose it did not exist when #002 was closed.

## Problem

The terminal is advertised as "safe by default", and default `mode=safe` (`allow_shell=false`, allowlist of
benign read-only binaries) is not affected. But the app exposes config knobs that deliberately relax the
policy, and on those paths the child process inherits every host environment variable:

```python
# apps/terminal/handler.py:408-415
result = subprocess.run(
    run_target,
    shell=policy["allow_shell"],
    capture_output=True,
    text=True,
    timeout=timeout_seconds,
    cwd=workspace,
)                       # <-- no env=  => child gets COGNITHOR_DB_KEY, provider keys, JWT secret, ...
```

Two concrete reproductions (no repo files changed; sentinel env var only, verified on this checkout):

1. With `{"mode": "safe", "allow_shell": true}`, `_validate_and_tokenize_command` skips the
   `_FORBIDDEN_CHARS` check (`handler.py:220`), so `echo $Cognithor_AUDIT_SENTINEL` is accepted and
   `/bin/sh` expands it. Observed result: `success=True shell=True`, `stdout='SENTINEL-SECRET-12345\n'`.
   Substituting `COGNITHOR_DB_KEY` (SQLCipher at-rest key) or a `COGNITHOR_<provider>_api_key` prints the
   real secret into stdout, which is persisted in the terminal tab params (`:539`) and re-rendered to the
   model every subsequent turn (`:470-507`).
2. Without touching shell mode, an operator who adds an env-printing binary to `extra_binaries` /
   `allowed_binaries` (e.g. `env`, `printenv`) can dump the same variables even in `mode=safe` —
   `_confined_argv` only path-guards `_FS_ARG_BINARIES = {"cat", "ls"}`, so an env-printing binary's
   output is never inspected and is capped only by character count.

Once the secret is in agent-visible context, the model can forward it off-host with `fetch_url`, `http_api`
or `notify`. The interface reports `Mode: …` / `Shell: …` but gives no hint that host secrets are in scope,
so neither the human rehearsing in the simulator nor the agent can see the boundary being crossed.

## Why it matters (vision link)

`VISION.md:31` — the auditor's security lens explicitly names "secrets" alongside unjailed shell and
unbounded fetch. `VISION.md:26-27` — "Safe by default: `terminal` jailed, network calls capped, timeouts
enforced, confirmations honored, **no secrets in code**." This repo already encodes the policy in two
sibling apps (#099 `python_sandbox`, #175 `git`) precisely because environment variables carry host
secrets; leaving the third subprocess app unscrubbed means a single config flag turns a routine command
into a credential-disclosure primitive. `VISION.md:22-23` requires the human to step into the agent's
shoes and see what it sees — here the secret crosses into the shared world with no observable signal.

## Suggested fix

App-shaped, one session, no frozen-core edits:

1. In `apps/terminal/handler.py`, define a minimal child env mirroring the siblings, e.g.
   `_TERMINAL_ENV = {"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8"}`, and pass
   `env=_TERMINAL_ENV` to `subprocess.run` at `:408` for **all** modes. Keep `GIT_TERMINAL_PROMPT`-style
   non-secret knobs only if an allowlisted binary needs them; never copy `os.environ`.
2. Keep the binary allowlist, metacharacter filter, cwd/path jail, timeout and output caps byte-identical —
   this change only removes inherited variables, it does not relax any existing control.
3. Update `apps/terminal/manifest.py` to state that even `allow_shell=true` / `mode=unrestricted` do not
   expose host secrets to the child, so the guarantee is observable in the app's own documentation.
4. Observe, don't assert: via `python -m cli_service.server -s` (and `python3 tests/sim_observe.py`), with
   `{"mode": "safe", "allow_shell": true}` run `echo $COGNITHOR_DB_KEY` (or a sentinel) and confirm no
   secret appears in stdout or the rebuilt context, while `echo hello` and `pwd` still work. Read the full
   output.

## Builder notes
Batch-B (8af15d5/7296401, merged 003aa26): fix + regression test; 91 targeted green, sim_observe green. Encrypted-DB live paths structurally covered (no SQLCipher driver on box).

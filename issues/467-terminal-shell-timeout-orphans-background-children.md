# [P1] `allow_shell` timeout leaves backgrounded children running unjailed past the reported deadline

- Status: done
- Area: security
- Found: 2026-11-27 by cognithor-audit (run #issue-finder-2026-11-27)
- App/core paths:
  - `apps/terminal/handler.py:389-399` — with `allow_shell=true` the raw command string is passed straight to `subprocess.run` as `run_target`; `_validate_and_tokenize_command()` (and `_confined_argv()`) are never called, so the launched process tree is not constrained by the allowlist or the path jail
  - `apps/terminal/handler.py:406-415` — `subprocess.run(run_target, shell=True, capture_output=True, text=True, timeout=timeout_seconds, cwd=workspace)` has no `start_new_session=True`, no `process_group`, and no `os.killpg()`; on `TimeoutExpired` Python kills only the direct `/bin/sh` child, never its descendants
  - `apps/terminal/handler.py:436-439` — the `TimeoutExpired` handler returns a clean error result `Command timed out after <n>ms` with no indication that work is still running
  - `apps/terminal/manifest.py:144-149` — `max_timeout_ms` is advertised as an "Upper bound for the per-call timeout" (1–600000 ms)
  - `apps/terminal/handler.py:357-360,430-434` — result reports `mode=policy["mode"]` (e.g. `"safe"`), `shell=True`, and `policy_notes`, but nothing about surviving children

## Problem

The v2 terminal advertises the per-call timeout as a hard guardrail, but in shell mode it bounds only the shell wrapper, not the processes the shell starts. `subprocess.run(timeout=...)` sends the kill signal to the direct child (`/bin/sh`) and then waits; any backgrounded/detached descendants are left in the same process group and keep running, holding their cwd, stdout pipe and capabilities.

```python
# apps/terminal/handler.py:406-415
result = subprocess.run(
    run_target,
    shell=policy["allow_shell"],
    capture_output=True,
    text=True,
    timeout=timeout_seconds,
    cwd=workspace,
)
...
# :436-439
except subprocess.TimeoutExpired:
    return _error_result(command, f"Command timed out after {timeout_ms}ms", policy, workspace)
```

Verified on this checkout with the working-tree handler (sentinel process only, no files touched; cleaned up afterwards):

```
execute_command("sleep 5 & echo started", timeout_ms=200,
                app_config={"mode":"safe","allow_shell":True})
  -> success=False, error="Command timed out after 200ms", shell=True, mode="safe"
pgrep -a -f "sleep 5" immediately after the call:
  3170953 sleep 5          <-- still running, ~4.8 s past the "deadline"
```

An agent configured with `allow_shell=true` (or `mode=unrestricted`, which enables it by default) can therefore launch exfiltration loops, watchers, miners, or long-running jobs that outlive the reported timeout, the turn, and the tab — while the execute result and the rebuilt context claim the command was stopped. Even `mode=safe` reports `mode: "safe"` on the timeout result, so neither the operator nor the human rehearsing in the simulator can see that a process is still alive. `PUT /agents/{id}/apps/terminal/config` can set `allow_shell` with any JWT (open #214), so this is also a privilege boundary.

## Why it matters (vision link)

VISION.md:26-27 — "Safe by default: `terminal` jailed, network calls capped, **timeouts enforced**"; VISION.md:31 lists "unjailed shell" as the first security lens. A timeout that reports success at killing the shell but leaves an unjailed process tree alive is not enforced. VISION.md:22-23 also requires the human to step into the agent's shoes through the simulator — here the tab-world shows a clean refusal while the host world still has a running child, so the boundary is invisible. Fix stays app-shaped (`apps/terminal`), no frozen-core edit.

## Suggested fix

App-local, one session; do not change the allowlist, metacharacter filter, cwd/path jail, output caps, or the semantics of any currently accepted command.

1. Replace `subprocess.run(...)` at `:408` with `subprocess.Popen(..., start_new_session=True)` so the child gets its own process group. In the `TimeoutExpired`/timeout path, kill the whole group (`os.killpg(proc.pid, signal.SIGKILL)` after `os.getpgid`) and call `proc.communicate()` to reap it; keep the same `_error_result` message for the human.
2. Apply the same group-kill on success only after the pipes close (and on `OSError`/`FileNotFoundError`) so no orphan survives either branch. Keep `capture_output` behaviour byte-identical otherwise.
3. Optionally add one bounded `policy_notes` line stating that shell children are killed as a group on timeout, so the guarantee is observable in the result and the tab.
4. Observe, don't assert (agent.md rule 1): via `python -m cli_service.server -s` / `tests/sim_observe.py`, run a harmless backgrounded sentinel (`sleep N &`) with `{"mode":"safe","allow_shell":true, "max_timeout_ms":200}`, READ the rebuilt context, then look at the process table — no sentinel may remain, and a normal short command must still render identically.

Not a duplicate of open #305 (buffers child output in RAM before the cap — process lifetime is untouched by a bounded reader), #227 (HTTP provider wall-clock deadline, not subprocess children), #431 / #454 / #425 / #424 (env inheritance, `extra_binaries` jail, `sandbox_filesystem` in unrestricted, and the path-qualified `date` guard — all disable confinement rather than outliving the timeout), or done #002 / #069 (hardened the default `shell=False` path; the `allow_shell` branch did not exist then).

## Builder notes
Batch-B (8af15d5/7296401, merged 003aa26): fix + regression test; 91 targeted green, sim_observe green. Encrypted-DB live paths structurally covered (no SQLCipher driver on box).

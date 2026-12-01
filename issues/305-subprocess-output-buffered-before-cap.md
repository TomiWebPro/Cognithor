# [P2] `terminal`/`git` fully buffer child stdout+stderr before applying the output cap

- Status: done
- Area: security
- Found: 2026-11-25 by cognithor-test-audit (issue-finder)
- App/core paths:
  - `apps/terminal/handler.py:19` — `_MAX_OUTPUT_CHARS = 4000` (the intended bound).
  - `apps/terminal/handler.py:169-180` — `subprocess.run(..., capture_output=True, text=True, timeout=...)`; `_cap_output` runs only **after** `communicate()` has read both streams to EOF into parent RAM.
  - `apps/terminal/handler.py:12,13` — `cat` and `ls` are allowlisted and are exactly the commands that can emit unbounded output.
  - `apps/_lib/path_guard.py:35-48` — default allowed roots are the process cwd plus the temp dir; cwd is the repo, which contains `data/cognithor.db` (~3.1 MB) and logs.
  - `apps/git/handler.py:195-209` — `_run_git` also uses `capture_output=True`; truncation at `:271-275` happens after the full result is materialised.
  - Contrast: #010 (unbounded HTTP response read), #224 (text_diff reads both files before its 200k cap) — same "buffer-then-cap" class at different call sites; neither names these subprocess handlers.

## Problem

`terminal` enforces a 4000-char render cap, but applies it to strings that are already fully materialised in the service process:

```python
# apps/terminal/handler.py:169-180
result = subprocess.run(
    argv,
    shell=False,
    capture_output=True,   # reads child stdout/stderr to EOF into parent RAM
    text=True,
    timeout=timeout_seconds,
    cwd=cwd,
)
stdout, stdout_chars, stdout_truncated = _cap_output(result.stdout or "")
stderr, stderr_chars, stderr_truncated = _cap_output(result.stderr or "")
```

`_cap_output` (`:121-126`) truncates the *rendered* value only; the full output has already been decoded into `result.stdout`/`result.stderr`. The 30 s timeout (`:170`, max 60 s at `:18`) bounds duration, not memory, and there is no OS-level byte limit.

Because `cat`/`ls` are allowlisted and the default jail is the whole workspace, an agent-driven `cat data/cognithor.db` or a recursive `ls -R` forces the API service process to buffer megabytes before it emits a 4000-char tab. Any larger file the agent can write or generate inside the jail amplifies this further; repeated/concurrent calls can exhaust the memory of the shared service and deny every agent access. `git._run_git` (e.g. `git diff` / `git log` on a large repo) has the identical shape.

## Why it matters (vision link)

VISION.md:27 — "Safe by default: terminal jailed, network calls capped, timeouts enforced" — the jail and timeout are present, but the *output* of a jailed command is uncapped at the only place it matters (parent memory). VISION.md:3 describes a shared gateway and harness; an OOM in the service process is a harness-wide outage, not an app-local one. The fix is app-local, so it fits VISION.md:12-15 extension-only growth with no core edit.

## Suggested fix

App-local, one session; no core or `_lib` edit required:

1. In `apps/terminal/handler.py`, replace `subprocess.run(capture_output=True)` with a bounded reader: spawn with `stdout=PIPE, stderr=PIPE`, read at most `_MAX_OUTPUT_CHARS + a small overshoot` bytes from each stream (e.g. `proc.stdout.read(n+1)`), then `terminate()`/`kill()` the child and close the pipes so no further bytes are buffered. Keep `_cap_output` for the rendered text and the existing timeout as a second guard.
2. Apply the same bounded-read pattern to `apps/git/handler.py::_run_git` (`:201-209`) — its `truncate_lines` at `:271-275` already caps the render, but the capture must be bounded too.
3. Observe, don't assert: in `python -m cli_service.server -s`, run a command that emits more than 4000 chars (e.g. `cat data/cognithor.db`) and READ the rebuilt context. The tab must show the same truncated text as today, the command must exit promptly, and the service process must never hold the full output. Run `tests/sim_observe.py` and read the full output.

## Builder notes
Batch-B (8af15d5/7296401, merged 003aa26): fix + regression test; 91 targeted green, sim_observe green. Encrypted-DB live paths structurally covered (no SQLCipher driver on box).


# [P1] `terminal` `cat -` inherits the harness stdin — an agent can capture operator input into its context

- Status: done
- Area: security
- Found: 2026-11-25 by cognithor-test-audit (run #audit-2026-11-25-issue-finder)
- App/core paths:
  - `apps/terminal/handler.py:14` — `cat` is in `ALLOWED_BINARIES`
  - `apps/terminal/handler.py:62-71` — arg validation does not reject `"-"`
  - `apps/terminal/handler.py:99-104` — `_confined_argv` explicitly treats `"-"` as a pass-through stdin marker instead of a path
  - `apps/terminal/handler.py:171-178` — `subprocess.run(..., capture_output=True, text=True, ...)` has no `stdin=` argument
  - `apps/terminal/handler.py:179-192` — child stdout becomes the visible result and is persisted by `execute()`

## Problem

`cat -` is a reachable, allowlisted terminal command, and the handler deliberately passes the `-` stdin marker through to the child. Because `subprocess.run` is called without `stdin=`, the child inherits file descriptor 0 from the harness process rather than a closed/null stream. With `{"command": "cat -"}` the agent reads whatever is on the harness's stdin and gets it back as `stdout`:

```python
# apps/terminal/handler.py:100-104
for arg in argv[1:]:
    if arg.startswith("-") or arg == "-":
        confined.append(arg)       # "-" passes through unchanged
        continue
# apps/terminal/handler.py:171-178
result = subprocess.run(argv, shell=False, capture_output=True, text=True,
                        timeout=timeout_seconds, cwd=cwd)   # no stdin=DEVNULL
```

In `python -m cli_service.server -s` — the human simulation contract (`agent.md:29-31`) — fd 0 is the operator's TTY. Two concrete harms follow:

1. The next line the human types (a simulator command, an app param containing a credential, an answer meant for another agent) is echoed into `stdout`, persisted into the tab params, and replayed into every rebuilt turn via `__past_actions__`. Observed locally: `execute_command("cat -", timeout_ms=2000)` with fd 0 redirected from a file returned `success=True, stdout='OPERATOR_SECRET_INPUT_LINE\n'`.
2. The turn stalls until EOF or the 60 s cap (`_MAX_TIMEOUT_MS`, `:19`) because `capture_output=True` never supplies stdin content, so a single `cat -` can wedge rehearsal for a full minute.

This is distinct from the terminal path-jail issues (#070, #079, #179, #238): those concern path operands escaping the allowed roots; here no path is involved and the data crosses from the operator into the agent. It is also distinct from #305 (output buffered before the cap), which is about volume rather than the source of the bytes.

## Why it matters (vision link)

VISION.md:26-27: "Safe by default: `terminal` jailed … no secrets in code." A shell that can read the operator's own keystrokes is not jailed in any meaningful sense. VISION.md:22-23 and `agent.md:29-31` require a human to be able to step into the agent's shoes in the simulator; here rehearsing can steal that human's input. VISION.md:31 names "unjailed shell" and "secrets" as the first audit lens.

## Suggested fix

In `apps/terminal/handler.py`, pass `stdin=subprocess.DEVNULL` to the `subprocess.run` call at `:171-178`. Optionally also stop treating bare `"-"` as a pass-through at `:100-104` for the `cat`/`ls` stdin-marker case so the policy is explicit rather than incidental. Keep the command allowlist and output cap unchanged. Verify by observation, not assertion: in `python -m cli_service.server -s`, run `{"command":"cat -"}` with fd 0 redirected from a file containing a sentinel line; READ the rebuilt context in the terminal tab and confirm the sentinel does **not** appear and that the command returns promptly. Run `python3 tests/sim_observe.py` and read the full output. No core edit and no `apps/_lib/` change needed.

## Builder notes
Batch-B (8af15d5/7296401, merged 003aa26): fix + regression test; 91 targeted green, sim_observe green. Encrypted-DB live paths structurally covered (no SQLCipher driver on box).

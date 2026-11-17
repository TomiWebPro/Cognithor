# [P0] python_sandbox restricted-builtins escape allows arbitrary host file reads

- Status: open
- Area: security
- Found: 2026-11-17 by cognithor-audit (run #audit-2026-11-17)
- App/core paths:
  - `apps/python_sandbox/handler.py:22-82` (trusted `_RUNNER`: restricted `__builtins__`, import hook)
  - `apps/python_sandbox/handler.py:68-74` (`exec(compile(...), ns, ns)` with `__builtins__ = _SAFE`)
  - `apps/python_sandbox/handler.py:171-183` (child launch; only CPU/mem/file-size/proc limits)
  - `apps/python_sandbox/manifest.py:4-7` ("No open(), no os/sys/subprocess/network imports, no file writes")

## Problem
The "sandbox" only replaces `__builtins__` and blocks imports whose top-level name is not in `_ALLOWED`. It never removes Python object introspection gadgets (`__class__`, `__base__`, `__subclasses__`, `__globals__`), so already-loaded modules are reachable. Verified reproduction against current code (reading `/etc/hostname`, which is outside the allowed roots that every FS app enforces via `path_guard`):

```python
cls = [c for c in ().__class__.__base__.__subclasses__()
       if c.__name__ == "_wrap_close"][0]
g = cls.__init__.__globals__
fd = g["open"]("/etc/hostname", g["O_RDONLY"])
print("LEAKED:", g["read"](fd, 4096))
```

Observed result: `success: True`, stdout `LEAKED: b'Automation\n'`. The same gadget can read `os.environ` and any host file readable by the agent process, including `~/.git-credentials`. `RLIMIT_FSIZE=0` blocks writes, not reads; `RLIMIT_NPROC=0` blocks forks, not file opens. The manifest's stated guarantee is false.

## Why it matters (vision link)
VISION.md:26-27 "Safe by default … no secrets in code"; VISION.md:31 "Security: unjailed shell, unbounded fetch, missing timeouts, secrets." A model-driven app can exfiltrate host secrets through a tab the human sees as a harmless calculator — a direct "safe by default" break and a secret-leak path.

## Suggested fix
All in the app-owned trusted `_RUNNER` (still extension-only): before `exec`, install `sys.addaudithook` that denies by default — `open` events whose path resolves outside the allowed roots (pass roots via argv, mirroring `path_guard.get_allowed_roots`), plus `os.system`, `subprocess.Popen`, `socket.connect`, `os.exec*`/`os.spawn*`, `ctypes.dlopen`, `pickle.loads`. Keep the existing builtins/import restrictions and resource limits as defense in depth. Update `manifest.py` to state the real guarantee. Verify via simulator observation: the `/etc/hostname` gadget above must now fail with an observable error, while `print("ok")` still succeeds.

## Builder notes

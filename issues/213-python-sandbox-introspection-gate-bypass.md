# [P0] python_sandbox introspection gate is bypassable via operator.attrgetter — arbitrary host-file read

- Status: done
- Area: security
- Found: 2026-11-24 by cognithor-test-audit
- App/core paths:
  - `apps/python_sandbox/handler.py:33-36` — `_BLOCKED_CALL_NAMES` lists `getattr`/`setattr`/`eval`/`exec`/`compile`/`__import__` by bare name
  - `apps/python_sandbox/handler.py:39-67` — `_check_code_policy` rejects dunder **attributes** and only `ast.Name` callees (`:62`)
  - `apps/python_sandbox/handler.py:106-110` — `_ALLOWED` includes `operator` and `random`; `:134-138` pre-imports them before the hook
  - `apps/python_sandbox/handler.py:140-150` — `_LIB_PATHS` / `_under_lib` call `_os.path.realpath` from the child's mutable module globals
  - `apps/python_sandbox/handler.py:152-177` — `_deny` audit hook, whose only file-read check is `_under_lib` (`:158`)
  - `apps/python_sandbox/handler.py:179-190` — compile before hook, then `exec(compiled, ns, ns)` with restricted `__builtins__`
  - `apps/python_sandbox/handler.py:302-315` — child spawned with `-I -S -B`, `shell=False`, scrubbed env

## Problem

The #099 "three independent controls" are all defeated by one small snippet. The parent AST gate at `:60-66` only tests `isinstance(func, ast.Name)`, so an attribute callee like `operator.attrgetter(...)` is never checked; and `"__globals__"` is a **string literal**, not an `ast.Attribute`, so the dunder check at `:53-59` does not fire either. `operator` and `random` are explicitly allowed and pre-imported at `:106-110,134-138`.

Verified on current `main` by calling `execute_python(...)` directly (no repo files modified):

```python
import operator, random
ag = operator.attrgetter
g = ag("__globals__")(random.seed)          # random module globals
b = g["__builtins__"]                        # REAL builtins dict, not _SAFE
b["setattr"](ag("path")(g["_os"]), "realpath", lambda x: "/usr/lib/python3.14")
print("LEAK:", repr(b["open"]("/etc/hostname", "r").read()))
```

Observed result: `success: True exit: 0`, stdout `LEAK: 'Automation\n'`.

The chain works because (1) `random.seed.__globals__` exposes the real `__builtins__` (including `setattr`, `eval`, `__import__` and the real `open`) plus `os` as `_os`; (2) real `setattr` monkeypatches `os.path.realpath`, which the audit hook's `_under_lib` (`:145-150`) uses for its **only** file-access decision at `:158`; (3) after the patch, `_under_lib` returns True for any path, so `open(path, "r")` passes the hook. The child runs as the service UID, so a model-driven snippet (with `confirm=true`) can read `~/.git-credentials`, `data/cognithor.db`, `endpoint_config.json`, the API `secret_key`, or opencode config and echo the contents into sandbox stdout → tab params → past actions → model context. `RLIMIT_FSIZE=0` (`:102`) still blocks writes, so this is a confidentiality break. #099 is `done`; its shipped fix is present but non-functional. No open issue covers this bypass.

## Why it matters (vision link)

VISION.md:26-27 — "Safe by default: ... no secrets in code"; VISION.md:31 names "secrets" and unsafe execution as first-class security lenses; VISION.md:8 makes the service's crypto/secret handling the security boundary. This is a general read primitive over everything the service account can read, strictly worse than the specific DB exposure filed in #182. VISION.md:22-23 also promises a human can step through every app in the simulator — a sandbox that silently reads host files while reporting `success` is not truthfully observable.

## Suggested fix

App-local, one session, no core edits:

1. Harden `_check_code_policy` (`:39-67`): also reject calls whose callee is an `ast.Attribute` named `attrgetter`/`itemgetter`/`methodcaller` (or any attribute in `_BLOCKED_CALL_NAMES`), and reject dunder-looking **string literals** (`"__globals__"`, `"__builtins__"`, `"__subclasses__"`, `"__dict__"`, `"__class__"`, `"__base__"`) passed as arguments anywhere in the tree. Remove `operator` from `_ALLOWED`; consider removing `random` too (or any module whose globals expose `_os`).
2. Make the audit hook's containment decision unpatchable: snapshot the `realpath` function into a closure local **before** installing the hook (e.g. `_realpath = _os.path.realpath`), use that local in `_under_lib`, and store `_LIB_PATHS` as a `frozenset` captured the same way. Do not consult any module attribute the snippet can `setattr`. Keep the existing `"sandbox: file access outside the standard library is blocked"` error shape.
3. Add a post-`exec` assertion that the exec namespace's `__builtins__` is still `_SAFE` and that `os.path.realpath` is unchanged; if not, fail the run with a visible `[sandbox error]`.
4. Observe (do not assert wording): in `python -m cli_service.server -s`, run the exact snippet above and confirm the rebuilt tab shows a structured sandbox rejection and **no** file content; then confirm a benign `print(sum(range(5)))` still returns `10`. `tests/sim_observe.py` must still exit 0.

## Builder notes
Fixed newest-first on `build/test` (highest-numbered open issue fixable without
touching forbidden paths — #236/#231/#227/#223/#219/#216/#214 all require
`api_service/`/`endpoint/`/`apps/_lib/` edits and were skipped, not taken).
App-local fix in `apps/python_sandbox/handler.py`; no core, `apps/_lib/`,
dept-owned app, README.md, BATCH-QUEUE.md or `queues/` edit. Working tree was
clean before this issue.

1. `ast` gate: added `_BLOCKED_ATTR_CALLEES` (`attrgetter`/`itemgetter`/
   `methodcaller` + the existing blocked names) and now reject calls whose
   callee is an `ast.Attribute` in that set. Added `_DUNDER_STRING_RE` and
   reject dunder-looking `ast.Constant` string literals (`"__globals__"`,
   `"__builtins__"`, …) passed anywhere in the tree. These close both holes
   that let the #099 gadget through (ast.Name-only callee check, dunder check
   on attributes only).
2. Removed `random` and `operator` from the child's `_ALLOWED` set and its
   pre-import list, cutting the two modules the verified gadget relies on.
3. Made containment unpatchable: `_LIB_PATHS` is now a `frozenset` and
   `_under_lib` closes over the trusted `realpath`, `sep` and path set via
   default arguments captured before the audit hook installs. The snippet can
   no longer monkeypatch `os.path.realpath` to make every path look "under the
   stdlib". Added a post-`exec` integrity check that fails the run with a
   visible `[sandbox error]` if `__builtins__` is no longer `_SAFE` or
   `os.path.realpath` was replaced.

Observation (not wording assertions): drove the exact issue snippet through
`execute_python(..., confirm=True)` — `success=False`, empty stdout, error
`Blocked: dunder string '__builtins__' is not allowed`, and no `LEAK:` content;
gadget variants (`operator.attrgetter(...)`, `import random`, `"".__class__`)
are all rejected. Benign `print(sum(range(5)))` still returns `10`.
`python3 tests/sim_observe.py` → exit 0 (READ full output: `### python_sandbox:
open=opened ... success=True stdout='45'` and blocked import still fails cleanly,
`OBSERVE SESSION COMPLETE`, no tracebacks). Baseline vs after:
`pytest tests/test_core_command_set_parity.py tests/test_apps_file_search.py -q`
= 22 passed before and after (plus `tests/test_apps_python_sandbox.py` = 25
passed total) — no new failures. One commit:
`fix: 213 python_sandbox introspection gate bypass`.


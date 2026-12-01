# [P1] Terminal allowlist blocks the test/build commands required by coding workflows

- Status: done
- Area: vision
- Found: 2026-11-25 by manual project audit
- App/core paths:
  - `apps/terminal/manifest.py:4-12` — only `cat`, `date`, `echo`, `ls`, `pwd`, `uname`, `whoami`
  - `apps/toolchain_probe/handler.py` — emits project test/lint/build commands
  - `apps/workflow/manifest.py:60-65` — accepts a `testCommand` for the terminal stage
  - `apps/test_selector/handler.py` — emits candidate test commands

## Problem

Coding apps can inspect code, propose edits, and draft test commands, but the terminal app rejects `pytest`, linters, compilers, and build tools. The advertised search -> read -> edit -> test loop cannot actually run its test stage.

## Why it matters (vision link)

`VISION.md:19-21` names coding loops as a target composition. A coding agent that cannot execute the project's tests can propose changes but cannot verify them.

## Suggested fix

Add a separate sandboxed development-command capability rather than weakening the general terminal allowlist:

1. per-agent allowed executables and working directory;
2. argument-list execution with `shell=False`;
3. container/namespace isolation where available, with a strict fallback policy;
4. confirmation for state-changing commands;
5. CPU/memory/wall-time/output caps;
6. observable command events and captured results.

Do not simply allow arbitrary shell strings. Verify a real `pytest`/build command inside a temp project while preserving the existing terminal denials.

Non-duplication: #002/#009/#069/#070 establish terminal security constraints; this issue owns the missing safe developer-tool path.

## Builder notes
Batch-B (8af15d5/7296401, merged 003aa26): fix + regression test; 91 targeted green, sim_observe green. Encrypted-DB live paths structurally covered (no SQLCipher driver on box).

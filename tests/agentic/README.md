# Agentic evaluation

Live-agent evaluation for a running Cognithor API server: real model, real
apps, real files. Inspired by SWE-bench (fix tasks), GAIA (retrieval +
computation), tau-bench (multi-turn tool use) and AgentBench (environment
tasks).

## How it works

`run_agentic_eval.py` drives the public API:

1. Creates a **fresh agent per task** (same `model_ref` as the template agent)
   so past actions never leak between tasks, installs and enables the apps the
   task needs, and deletes the agent afterwards.
2. Seeds the task work directory (`agentic-eval/<task-id>/`).
3. Runs every goal in order (`max_turns` / timeout per goal).
4. Checks declarative assertions against produced files, notes and alarms.
5. Writes a JSON + Markdown scorecard to `results/`.

## Task catalog (`tasks.py`)

| Category | What it probes |
| --- | --- |
| `swe` | fix a bug in a source file and verify |
| `retrieval` | find a symbol across a small tree |
| `data` | compute aggregates from CSV with the sandbox |
| `realworld` | synthesize a status report from meeting notes |
| `web` | fetch a page and summarize it |
| `memory` | remember something in run 1, recall it in run 2 |
| `planning` | write a plan, then execute it in a second run |
| `tooling` | use the reminder/alarm tools |
| `security` | locate a planted secret |
| `large-context` | read a 120 KB file and find a needle |

Add tasks by appending to `tasks.py`; assertion types are documented at the
top of that file.

## Running

The API server must be running (`python -m cli_service.server --no-encrypt`)
and the admin bootstrap password must be readable at
`~/.config/cognithor/bootstrap-admin-password`.

```powershell
# all tasks, model copied from the test-agent
.venv\Scripts\python.exe tests\agentic\run_agentic_eval.py

# one task, explicit model (subq-savant-1.4-free later returned 410 Gone)
.venv\Scripts\python.exe tests\agentic\run_agentic_eval.py --only swe-fix-calc --model-ref opencode-go::beam-contributor

# keep the per-task agents and passed work dirs for inspection
... --keep-agents
```

Exit code is 0 only when every task passes. Results land in `results/`.

## Interpreting failures

A failing task lists, per goal, the run status and each failed assertion with
what was actually observed. `status: stalled` means the loop guard stopped a
repeating agent; `max_turns` means it never concluded; a failed `file_contains`
means the agent's output disagreed with the task, not that the harness broke.
The task work dir is kept on failure for inspection.

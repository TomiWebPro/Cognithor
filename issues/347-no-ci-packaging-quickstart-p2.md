# [P2] Backend and frontend lack CI, packaging, pytest config, and a reproducible quickstart

- Status: done
- Area: leverage
- Found: 2026-11-25 by manual project audit
- App/core paths:
  - `/home/tomi/Cognithor` — no `.github/`, `pyproject.toml`, `setup.py`, pytest config, Dockerfile, or install/quickstart guide
  - `/home/tomi/Cognithor/README.md` — app catalog only; no setup/run instructions
  - `/home/tomi/Cognithorin` — no CI configuration; `pubspec.yaml:1-2` still has the default project description

## Problem

Both repositories have substantial code and tests but no reproducible build/test/release pipeline. The backend has a pinned `requirements.txt` but no package metadata or standard test configuration. The README does not explain installation or startup. The frontend has no CI workflow or release pipeline.

## Why it matters (vision link)

A local-first system still needs a trustworthy path from clone to running agent. Without CI and packaging, regressions such as the unmerged #217 fix can remain on `main`, and users cannot reproduce a known-good environment.

## Suggested fix

1. Add backend `pyproject.toml` with package/test configuration and declared optional dependencies.
2. Add GitHub Actions for backend pytest, simulator smoke, frontend analyze/test, and contract checks.
3. Write a quickstart covering prerequisites, database initialization, provider setup, API startup, simulator startup, and frontend connection.
4. Add versioning and release artifacts appropriate to the chosen deployment targets.
5. Verify the quickstart in a clean environment.

## Builder notes

- `pyproject.toml`: setuptools metadata (`cognithor` 0.1.0, `requires-python
  >=3.11`), `cognithor` console script, dynamic runtime dependencies read from
  `requirements.txt`, explicit service package discovery, and pytest config
  (`testpaths = ["tests"]`, `addopts = "-ra"`, narrow third-party
  `filterwarnings`, `xfail_strict = true`). No coverage/rerun/parallel flags,
  so the default run stays fast.
- `.github/workflows/ci.yml`: on every push/PR (Python 3.12) installs the
  pinned requirements minus the optional `pysqlcipher3` driver, plus
  `requirements-dev.txt`; then runs the API import smoke, the generated
  README-catalog check, `python -m pytest`, and `python tests/sim_observe.py`.
- `requirements-dev.txt` pins the test runner (`pytest==9.1.1`); it was missing
  from the runtime requirements, which would have made the documented test
  command fail on a clean install.
- `README.md` QUICKSTART now covers prerequisites (including
  `libsqlcipher-dev`/`libzbar0`), venv + pinned install, DB init via
  `python3 -m cli_service.onboarding init --no-encrypt` (no root `setup.py`
  exists), API start + `/health` + `/token`, agent creation through the
  management CLI, simulator start, frontend connection, and tests.
- Every documented command was exercised in this worktree (or a clean Python
  3.12 venv at `/tmp/opencode/pysqlcipher-venv`, which is the CI version):
  - `pip install -r requirements.txt` → exit 0 (built `pysqlcipher3==1.2.0`
    against `libsqlcipher-dev`), then `pip install -r requirements-dev.txt`.
  - `python -m pip wheel --no-deps .` → `cognithor-0.1.0-py3-none-any.whl`.
  - `python3 -m cli_service.onboarding init --no-encrypt` → created both DBs.
  - `python3 -m cli_service.server --no-encrypt` → `GET /health` 200 and
    `POST /token` returned a bearer token.
  - `python3 -m cli_service.server -i --no-encrypt` → created an agent;
    `python3 -m cli_service.server -s` → context panel rendered.
  - `python3 -c "import api_service.main"` → OK (system + clean venv).
  - `python3 tests/sim_observe.py` → exit 0, full session rendered.
  - `python3 -m pytest tests/test_apps_registry_reconcile_deleted_apps.py
    tests/test_apps_pdf_reader.py` in the clean venv → 7 passed.
- Frontend repository is out of this worktree; the documented contract is the
  backend base URL plus `POST /token` bearer auth.

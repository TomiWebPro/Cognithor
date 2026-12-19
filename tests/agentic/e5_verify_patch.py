#!/usr/bin/env python3
"""E5: local verification of a saved patch against an instance's test lists.

Applies a saved model patch + the instance ``test_patch`` to a fresh worktree
at ``base_commit``, runs the instance's tests (FAIL_TO_PASS + PASS_TO_PASS by
default; ``--tests f2p`` for FAIL_TO_PASS only), then repeats on the baseline
(``test_patch`` only) as a control. The **full** pytest stdout/stderr of every
arm is saved under ``raw/`` as JSON (plus a rendered ``.log``) - a summary
alone is not re-derivable evidence (QUEUE item 26: the N=3 control's
"2 failed -> 15 passed" could not be re-checked from saved artifacts).

The patch source is either a raw run JSON carrying a ``patch`` field (the
adapter's E5 files) or a plain ``.diff``/``.patch`` file (``save_patch``
output). The pytest interpreter must be one where the instance's project is
importable - for SWE-bench instances that is the venv built inside the
worktree, not the system Python:

    python3 tests/agentic/e5_verify_patch.py \
        --instance astropy__astropy-12907 \
        --patch-file ~/cognithor-research/raw/20261218-053734-...-control-r1.json \
        --python /tmp/opencode/astropy12907-venv/bin/python \
        --pytest-args '-o addopts="" -p no:astropy_header -W ignore::UserWarning'

No model runs and no server call: this is pure local pytest on a worktree.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shlex
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(REPO))

import e5_swebench_adapter as A  # noqa: E402

RAW = Path.home() / "cognithor-research/raw"


def load_patch(patch_file: Path) -> tuple[str, dict]:
    """Return (patch, source record). Accepts a raw run JSON or a diff file."""
    text = patch_file.read_text(encoding="utf-8")
    if patch_file.suffix in (".diff", ".patch"):
        return text, {"kind": "diff"}
    rec = json.loads(text)
    if not isinstance(rec, dict):
        raise ValueError(f"{patch_file} is not a run record or a diff")
    return rec.get("patch") or "", {
        "kind": "run-json",
        "model": rec.get("model"),
        "arm": rec.get("arm"),
        "instance_id": rec.get("instance_id"),
        "status": rec.get("status"),
    }


def tests_for(instance: dict, mode: str) -> list[str]:
    """Test node ids to run: F2P+P2P union (dedup, order kept) or F2P only."""
    f2p = list(instance.get("FAIL_TO_PASS") or [])
    if mode == "f2p":
        return f2p
    seen, out = set(), []
    for t in f2p + list(instance.get("PASS_TO_PASS") or []):
        if t not in seen:
            seen.add(t)
            out.append(t)
    return out


def run_command(cmd: list[str], cwd: Path, timeout: int = 2400) -> dict:
    """Run a command and keep its FULL stdout/stderr (no tail truncation)."""
    t0 = time.monotonic()
    try:
        p = subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True,
                           timeout=timeout)
        rc, out, err = p.returncode, p.stdout, p.stderr
    except subprocess.TimeoutExpired as e:
        rc = "timeout"
        out, err = e.stdout or "", e.stderr or ""
        if isinstance(out, bytes):
            out = out.decode(errors="replace")
        if isinstance(err, bytes):
            err = err.decode(errors="replace")
    return {"cmd": cmd, "rc": rc, "elapsed_s": round(time.monotonic() - t0, 2),
            "stdout": out, "stderr": err}


def run_pytest(workdir: Path, tests: list[str], python: str,
               pytest_args: list[str]) -> dict:
    cmd = [python, "-m", "pytest", "-q", "--no-header",
           "-p", "no:cacheprovider", *pytest_args, *tests]
    return run_command(cmd, workdir)


def _apply(workdir: Path, patch: str) -> dict:
    p = subprocess.run(["git", "apply", "--whitespace=nowarn", "-"],
                       input=patch, cwd=str(workdir), capture_output=True,
                       text=True)
    # Full stderr: a failed apply's reason is the evidence.
    return {"rc": p.returncode, "stdout": p.stdout, "stderr": p.stderr}


def _env(python: str) -> dict:
    out = {}
    for key, cmd in {
        "python": [python, "-c", "import sys; print(sys.version.split()[0])"],
        "pytest": [python, "-m", "pytest", "--version"],
    }.items():
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
        out[key] = (r.stdout or r.stderr).strip().splitlines()[0] if r.returncode == 0 else f"error rc={r.returncode}"
    return out


def _summary_line(run: dict) -> str:
    lines = [ln for ln in (run.get("stdout") or "").splitlines() if ln.strip()]
    return lines[-1] if lines else ""


def verify(instance: dict, patch: str, python: str, pytest_args: list[str],
           skip_baseline: bool, raw_dir: Path, stamp: str,
           patch_file: str, source: dict, mode: str,
           reuse_workdir: bool = False) -> Path:
    tests = tests_for(instance, mode)
    out = {
        "schema": "e5-verify-patch/v1",
        "timestamp": stamp,
        "instance_id": instance["instance_id"],
        "repo": instance.get("repo"),
        "base_commit": instance["base_commit"],
        "dataset": str(A.DATA),
        "patch_file": patch_file,
        "patch_source": source,
        "patch_chars": len(patch),
        "patch_sha1": hashlib.sha1(patch.encode()).hexdigest() if patch else "",
        "tests_mode": mode,
        "tests": tests,
        "python": python,
        "env": _env(python),
        "pytest_args": pytest_args,
        "runs": {},
    }
    workdir = A.INSTANCES / instance["instance_id"] / "repo"
    if not (reuse_workdir and workdir.exists()):
        workdir = A.make_workdir(instance)
    out["workdir"] = str(workdir)
    try:
        out["runs"]["model_patch_apply"] = _apply(workdir, patch)
        out["runs"]["test_patch_apply"] = _apply(workdir, instance["test_patch"])
        if out["runs"]["test_patch_apply"]["rc"] == 0:
            out["runs"]["patched"] = run_pytest(workdir, tests, python, pytest_args)
        if not skip_baseline:
            A._git("reset", "--hard", instance["base_commit"], cwd=workdir)
            # -fd (no -x): drop untracked sources but keep ignored build outputs
            # (in-place C extensions) so the instance env survives the reset.
            A._git("clean", "-fd", cwd=workdir)
            out["runs"]["test_patch_apply_baseline"] = _apply(workdir, instance["test_patch"])
            if out["runs"]["test_patch_apply_baseline"]["rc"] == 0:
                out["runs"]["baseline"] = run_pytest(workdir, tests, python, pytest_args)
    finally:
        A._git("reset", "--hard", instance["base_commit"], cwd=workdir)
        A._git("clean", "-fd", cwd=workdir)
        out["summary"] = {arm: _summary_line(r) for arm, r in out["runs"].items()
                          if isinstance(r, dict) and "stdout" in r}
        raw_dir.mkdir(parents=True, exist_ok=True)
        path = raw_dir / f"{stamp}-E5-verify-{A._short(instance['instance_id'])}.json"
        path.write_text(json.dumps(out, indent=1), encoding="utf-8")
        log = raw_dir / f"{stamp}-E5-verify-{A._short(instance['instance_id'])}.log"
        log.write_text(_render_log(out), encoding="utf-8")
        print(f"raw -> {path}\nlog -> {log}")
        for arm, line in out["summary"].items():
            print(f"{arm}: {line}")
    return path


def _render_log(out: dict) -> str:
    lines = [f"# E5 verify {out['instance_id']} @ {out['timestamp']}",
             f"# patch: {out['patch_file']} sha1={out['patch_sha1']} "
             f"({out['patch_chars']} chars)", f"# python: {out['env'].get('python')} "
             f"pytest {out['env'].get('pytest')}", f"# tests: {len(out['tests'])}", ""]
    for arm, r in out["runs"].items():
        if not isinstance(r, dict):
            continue
        lines.append(f"## {arm}")
        if "cmd" in r:
            lines.append("$ " + " ".join(r["cmd"]))
            lines.append(f"rc={r['rc']} elapsed={r.get('elapsed_s')}s")
            lines.append(r.get("stdout") or "")
            if r.get("stderr"):
                lines.append("-- stderr --")
                lines.append(r["stderr"])
        else:
            lines.append(f"rc={r['rc']}")
            if r.get("stdout"):
                lines.append(r["stdout"])
            if r.get("stderr"):
                lines.append(r["stderr"])
        lines.append("")
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--instance", required=True)
    ap.add_argument("--dataset", default=None)
    ap.add_argument("--patch-file", required=True,
                    help="raw run JSON with a 'patch' field, or a .diff/.patch file")
    ap.add_argument("--python", default=sys.executable,
                    help="interpreter the instance's project is importable in")
    ap.add_argument("--pytest-args", default="",
                    help="extra pytest args, e.g. -o addopts='' -p no:astropy_header")
    ap.add_argument("--tests", choices=["all", "f2p"], default="all",
                    help="all = FAIL_TO_PASS + PASS_TO_PASS (default), f2p = F2P only")
    ap.add_argument("--skip-baseline", action="store_true")
    ap.add_argument("--reuse-workdir", action="store_true",
                    help="reuse an existing instance worktree (e.g. one with "
                         "a built env) instead of recycling it")
    ap.add_argument("--out-dir", default=str(RAW))
    args = ap.parse_args()
    if args.dataset:
        A.DATA = Path(args.dataset).expanduser()
    inst = next((i for i in A.load_instances()
                 if i["instance_id"] == args.instance), None)
    if inst is None:
        print(f"instance {args.instance} not in {A.DATA}", file=sys.stderr)
        return 2
    patch_file = Path(args.patch_file).expanduser()
    patch, source = load_patch(patch_file)
    if not patch.strip():
        print(f"no patch in {patch_file} - nothing to verify", file=sys.stderr)
        return 2
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    verify(inst, patch, args.python, shlex.split(args.pytest_args),
           args.skip_baseline, Path(args.out_dir).expanduser(), stamp,
           str(patch_file), source, args.tests, args.reuse_workdir)
    return 0


if __name__ == "__main__":
    sys.exit(main())

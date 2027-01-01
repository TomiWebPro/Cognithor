"""E5: SWE-bench Verified adapter (first slice).

Runs the Cognithor agent on SWE-bench Verified instances in a local git
worktree checked out at the instance ``base_commit``, extracts the model
patch (``git diff`` including new files), saves a raw report under
``~/cognithor-research/raw/`` and appends one ``results.csv`` row per run.

The instance data comes from ``~/cognithor-research/swe/
swebench_verified_sample10.json`` (a sample of 10 verified instances with
``problem_statement``, ``base_commit``, ``image``, ``test_patch``,
``FAIL_TO_PASS``/``PASS_TO_PASS`` and the official ``eval_script``).

Docker-based evaluation of a saved patch is a separate step on purpose: the
agent runs are cheap to repeat, an image pull + official eval is not. See
``02-swebench.md`` for the eval recipe.

Usage (API server must be running; admin password in the bootstrap file):

    python3 tests/agentic/e5_swebench_adapter.py --limit 2
    python3 tests/agentic/e5_swebench_adapter.py --only astropy__astropy-12907
    python3 tests/agentic/e5_swebench_adapter.py --model-ref opencode-go::subq-savant-1.4-free \
        --max-turns 20 --timeout 600 --keep-agents --csv ~/cognithor-research/results.csv
"""
from __future__ import annotations

import argparse
import csv
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(REPO))

import run_agentic_eval as E  # noqa: E402

DATA = Path.home() / "cognithor-research/swe/swebench_verified_sample10.json"
RAW = Path.home() / "cognithor-research/raw"
CSV = Path.home() / "cognithor-research/results.csv"
WORK_ROOT = REPO / "agentic-eval/e5"          # gitignored scratch, inside the workspace
REPO_CACHE = WORK_ROOT / "repos"
INSTANCES = WORK_ROOT / "instances"

MODEL_REF = "opencode-go::subq-savant-1.4-free"
TEMPERATURE = 0.0
MAX_TURNS = 20
TIMEOUT_S = 600
MAX_TOKENS = 32768

# A SWE task needs to read, search, edit and (ideally) run the project.
APPS = [
    "read_from_file", "write_to_file", "edit_file", "list_directory",
    "file_search", "code_grep", "terminal", "git", "python_sandbox",
]

# The terminal runs the project's own commands (pytest etc.) inside the
# instance worktree. Unrestricted is the only mode that can run interpreters;
# the workdir confines the blast radius and the app reports sandbox:false.
TERMINAL_CONFIG = {
    "mode": "unrestricted",
    "allow_shell": True,
    "max_timeout_ms": 120000,
    "max_output_chars": 8000,
}

GOAL = (
    "SWE-bench task. The repository is checked out at {workdir}. "
    "Read the issue at {issue}. Fix the bug it describes by editing the "
    "repository's source code (do not modify test files). Use the terminal "
    "app (its working directory is the repository) to inspect and test. "
    "When done, reply with one line summarizing the change."
)
GOAL_INLINE = (
    "SWE-bench task. The repository is checked out at {workdir}. "
    "The issue to fix:\n\n{issue_text}\n\n"
    "Fix the bug by editing the repository's source code (do not modify "
    "test files). Use the terminal app (its working directory is the "
    "repository) to inspect and test. When done, reply with one line "
    "summarizing the change."
)


def _git(*args: str, cwd: Path | None = None, timeout: int = 900) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=str(cwd) if cwd else None,
                          capture_output=True, text=True, timeout=timeout)


def load_instances() -> list[dict]:
    return json.loads(DATA.read_text(encoding="utf-8"))


def ensure_repo(repo: str) -> Path:
    """Blob-filtered clone cache, shared by every instance of one repo."""
    dest = REPO_CACHE / repo.replace("/", "__")
    if not (dest / ".git").exists():
        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.exists():
            shutil.rmtree(dest)
        subprocess.run(
            ["git", "clone", "--filter=blob:none", "--no-checkout",
             f"https://github.com/{repo}", str(dest)],
            check=True, timeout=1800)
    return dest


def _has_commit(repo_dir: Path, sha: str) -> bool:
    return _git("cat-file", "-e", f"{sha}^{{commit}}", cwd=repo_dir).returncode == 0


def make_workdir(instance: dict) -> Path:
    """Fresh detached worktree at base_commit (old one removed first)."""
    repo_dir = ensure_repo(instance["repo"])
    sha = instance["base_commit"]
    if not _has_commit(repo_dir, sha):
        # A default-branch clone may miss the commit; widen the refs once.
        _git("fetch", "origin",
             "+refs/heads/*:refs/remotes/origin/*", "+refs/tags/*:refs/tags/*",
             cwd=repo_dir, timeout=1800)
    if not _has_commit(repo_dir, sha):
        raise RuntimeError(f"base commit {sha} not reachable in {repo_dir}")

    wd = INSTANCES / instance["instance_id"] / "repo"
    if wd.exists():
        _git("worktree", "remove", "--force", str(wd), cwd=repo_dir)
        shutil.rmtree(wd.parent, ignore_errors=True)
    _git("worktree", "prune", cwd=repo_dir)
    wd.parent.mkdir(parents=True, exist_ok=True)
    r = _git("worktree", "add", "--detach", str(wd), sha, cwd=repo_dir)
    if r.returncode != 0:
        raise RuntimeError(f"worktree add failed: {r.stderr[-800:]}")
    # A worktree's index can inherit stale state after force-removal.
    _git("reset", "--hard", sha, cwd=wd)
    return wd


def write_issue(instance: dict, path: Path) -> str:
    text = instance["problem_statement"]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return text


def extract_patch(workdir: Path) -> str:
    """Diff of everything the agent changed, new files included."""
    _git("add", "-A", "-N", cwd=workdir)
    return _git("diff", "--binary", "--no-color", cwd=workdir).stdout


def save_patch(patch: str, stamp: str, instance_id: str, label: str = "",
               raw_dir: Path | None = None) -> Path | None:
    """Persist a model patch under ``raw/`` the moment it is extracted.

    A worktree is recycled by the next run of the same instance, so a patch
    that only lives there (or only as a length in a summary) is lost. Every
    arm should call this before the next repeat. Returns the saved path, or
    ``None`` for an empty patch (nothing to preserve).
    """
    if not patch.strip():
        return None
    raw_dir = raw_dir or RAW
    raw_dir.mkdir(parents=True, exist_ok=True)
    suffix = f"-{label}" if label else ""
    path = raw_dir / f"{stamp}-E5-{_short(instance_id)}{suffix}-patch.diff"
    path.write_text(patch, encoding="utf-8")
    return path


def _install_apps(client: E.Client, agent_id: str, apps: list[str] | None = None) -> None:
    for app_id in (apps or APPS):
        r, body = client.call("POST", f"/agents/{agent_id}/apps", json={"app_id": app_id})
        if r.status_code >= 400:
            raise RuntimeError(f"install {app_id} failed: {r.status_code} {body}")
        r, body = client.call("PUT", f"/agents/{agent_id}/apps/{app_id}/enable")
        if r.status_code >= 400:
            raise RuntimeError(f"enable {app_id} failed: {r.status_code} {body}")
    if "terminal" in (apps or APPS):
        r, body = client.call("PUT", f"/agents/{agent_id}/apps/terminal/config",
                              json={"config": TERMINAL_CONFIG})
        if r.status_code >= 400:
            raise RuntimeError(f"terminal config failed: {r.status_code} {body}")


def _short(instance_id: str) -> str:
    return instance_id.split("__", 1)[-1]


def _raw_path(stamp: str, instance_id: str) -> Path:
    slug = MODEL_REF.replace("::", "-").replace(".", ".")
    return RAW / f"{stamp}-{slug}-E5-{_short(instance_id)}.json"


def _csv_row(instance: dict, run: dict, patch: str, elapsed: float) -> dict:
    usage = (run or {}).get("usage") or {}
    return {
        "model": MODEL_REF,
        "task": f"E5:{instance['instance_id']}",
        "arm": "cognithor",
        "temperature": TEMPERATURE,
        "pass": "false",  # no official verdict yet: see status
        "status": ("patch-extracted" if patch.strip() else "no-patch")
                  + f" run={run.get('status')}",
        "turns": run.get("turn_count"),
        "elapsed_s": round(elapsed, 1),
        "input_tokens": usage.get("input_tokens", 0),
        "output_tokens": usage.get("output_tokens", 0),
        "cost": usage.get("cost", 0.0),
    }


def run_instance(client: E.Client, instance: dict, keep_agents: bool,
                 apps: list[str] | None = None, issue_inline: bool = False) -> dict:
    instance_id = instance["instance_id"]
    print(f"== {instance_id} ({instance['repo']}) ...", flush=True)
    t0 = time.monotonic()
    workdir = make_workdir(instance)
    issue_path = workdir.parent / "ISSUE.md"
    issue = write_issue(instance, issue_path)

    stamp = time.strftime("%Y%m%d-%H%M%S")
    suffix = f"{stamp}-{int(time.time() * 1000) % 1000}"
    r, body = client.call("POST", "/agents", json={
        "name": f"e5-{_short(instance_id)}-{suffix}"[:120],
        "model_ref": MODEL_REF,
        "context_window": 1000000,
        "max_past_actions": 200,
    })
    if r.status_code >= 400:
        raise RuntimeError(f"create agent failed: {r.status_code} {body}")
    agent_id = body["agent_id"]
    result = {
        "instance_id": instance_id,
        "repo": instance["repo"],
        "base_commit": instance["base_commit"],
        "image": instance["image"],
        "model_ref": MODEL_REF,
        "agent_id": agent_id,
        "workdir": str(workdir),
        "issue_chars": len(issue),
        "temperature": TEMPERATURE,
        "max_turns": MAX_TURNS,
    }
    try:
        _install_apps(client, agent_id, apps)
        goal = (GOAL_INLINE if issue_inline else GOAL).format(
            workdir=workdir, issue=issue_path, issue_text=issue)
        payload = {
            "goal": goal,
            "max_turns": MAX_TURNS,
            "timeout_seconds": TIMEOUT_S,
            "max_tokens": MAX_TOKENS,
            "temperature": TEMPERATURE,
        }
        t_run = time.monotonic()
        r, run = client.call("POST", f"/agents/{agent_id}/runs", json=payload)
        elapsed = time.monotonic() - t_run
        if r.status_code >= 400:
            run = {"status": f"http-{r.status_code}", "error": str(run)[:500]}
        patch = extract_patch(workdir)
        # Save the patch as its own file before anything can recycle the
        # worktree (the raw JSON below is written after this, but a lost
        # worktree has lost patches before - a standalone diff is the durable
        # artifact the official eval consumes).
        patch_path = save_patch(patch, stamp, instance_id)
        result.update({
            "goal": goal,
            "run": {
                k: (run or {}).get(k) for k in (
                    "status", "turn_count", "usage", "hints", "stall_reason",
                    "repeat_streak", "target_repeat_streak",
                    "turns_without_commands", "error", "temperature")
            },
            "final_response": str((run or {}).get("final_response") or "")[:2000],
            "patch": patch,
            "patch_path": str(patch_path) if patch_path else "",
            "patch_chars": len(patch),
            "patch_files": patch.count("\ndiff --git ") + (1 if patch.startswith("diff --git ") else 0),
            "elapsed_s": round(elapsed, 1),
            "wall_s": round(time.monotonic() - t0, 1),
        })
        raw = _raw_path(stamp, instance_id)
        RAW.mkdir(parents=True, exist_ok=True)
        raw.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
        result["raw"] = str(raw)
        print(f"   run={run.get('status')} turns={run.get('turn_count')} "
              f"patch={len(patch)} chars/{result['patch_files']} files "
              f"{elapsed:.1f}s -> {raw.name}", flush=True)
    finally:
        if not keep_agents:
            client.call("DELETE", f"/agents/{agent_id}")
    return result


def main() -> int:
    global MODEL_REF, MAX_TURNS, TIMEOUT_S
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, default=None,
                        help="run at most N instances (from the sample order)")
    parser.add_argument("--only", help="comma-separated instance ids")
    parser.add_argument("--model-ref", default=MODEL_REF)
    parser.add_argument("--max-turns", type=int, default=MAX_TURNS)
    parser.add_argument("--timeout", type=int, default=TIMEOUT_S)
    parser.add_argument("--keep-agents", action="store_true")
    parser.add_argument("--issue-inline", action="store_true",
                        help="put the issue text in the goal instead of a pointer")
    parser.add_argument("--apps", default=None,
                        help="comma-separated app ids to install (default: the full SWE set)")
    parser.add_argument("--csv", default=str(CSV),
                        help="results CSV to append to ('' disables)")
    args = parser.parse_args()

    MODEL_REF, MAX_TURNS, TIMEOUT_S = args.model_ref, args.max_turns, args.timeout

    instances = load_instances()
    if args.only:
        wanted = {x.strip() for x in args.only.split(",") if x.strip()}
        instances = [i for i in instances if i["instance_id"] in wanted]
    if args.limit:
        instances = instances[: args.limit]

    client = E.Client()
    rows = []
    try:
        for instance in instances:
            apps = [a.strip() for a in args.apps.split(",") if a.strip()] if args.apps else None
            result = run_instance(client, instance, args.keep_agents, apps,
                                  args.issue_inline)
            rows.append(_csv_row(instance, result["run"], result["patch"],
                                 result["elapsed_s"]))
    finally:
        client.close()
        if args.csv and rows:
            csv_path = Path(args.csv).expanduser()
            new_file = not csv_path.exists()
            with csv_path.open("a", newline="", encoding="utf-8") as fh:
                writer = csv.DictWriter(fh, fieldnames=E.CSV_FIELDS, lineterminator="\n")
                if new_file:
                    writer.writeheader()
                writer.writerows(rows)
            print(f"\nCSV: {len(rows)} row(s) -> {csv_path}")
    patched = sum(1 for r in rows if r["status"].startswith("patch-extracted"))
    print(f"\nRuns: {len(rows)}  patches: {patched}  no-patch: {len(rows) - patched}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

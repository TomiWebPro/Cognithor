"""Agentic evaluation for a live Cognithor deployment.

Runs the declarative tasks in tasks.py against the real API:

  * a fresh agent per task (same model_ref as the template agent), so past
    actions never leak between tasks; the agent is deleted afterwards
  * the task's apps are installed + enabled on that agent
  * the task work directory is seeded, then every goal runs in order
  * after each run the assertions are checked against the files the agent
    produced (plus notes/alarms through the API)

Usage (API server must be running; admin password in the bootstrap file):

    .venv\\Scripts\\python.exe tests\\agentic\\run_agentic_eval.py
    ... --only swe-fix-calc,large-context-read
    ... --keep-agents --clean-workdirs
    ... --model-ref opencode-go::mimo-v2.6-flash

Exit code 0 when every task passes, 1 otherwise. The JSON + Markdown report
lands in tests/agentic/results/.

The API encrypts authenticated responses (AES-256-GCM, key =
HMAC(server_secret, jwt), AAD = METHOD:path). This script runs on the same
machine, so it reads the server secret from the local DB and decrypts.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sqlite3
import sys
import time
from pathlib import Path

import httpx

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(REPO))

from api_service.encryption import decrypt_payload, derive_key, request_aad  # noqa: E402
from tasks import TASKS  # noqa: E402

API_BASE = "http://127.0.0.1:4464"
CRED_FILE = Path.home() / ".config" / "cognithor" / "bootstrap-admin-password"
DB_FILE = REPO / "data" / "cognithor.db"


class Client:
    def __init__(self, base: str = API_BASE) -> None:
        self._base = base
        self._fields = dict(
            line.split("=", 1)
            for line in CRED_FILE.read_text(encoding="utf-8").splitlines()
            if "=" in line
        )
        db = sqlite3.connect(DB_FILE)
        self._secret = db.execute(
            "SELECT value FROM api_config WHERE key='encryption_key'"
        ).fetchone()[0]
        db.close()
        self.http = httpx.Client(base_url=base, timeout=1800)
        self._login()

    def _login(self) -> None:
        r = self.http.post(
            "/token",
            json={"username": "admin", "password": self._fields["password"]},
        )
        r.raise_for_status()
        self.jwt = r.json()["access_token"]
        self.http.headers["Authorization"] = f"Bearer {self.jwt}"
        self.key = derive_key(self.jwt, self._secret)

    def call(self, method: str, path: str, **kw):
        r = self.http.request(method, path, **kw)
        if r.status_code == 401:
            # The admin JWT expires; long evals must re-authenticate (and the
            # transport key changes with the new token).
            self._login()
            r = self.http.request(method, path, **kw)
        try:
            body = r.json()
        except Exception:
            return r, r.text
        if isinstance(body, dict) and "iv" in body and "data" in body:
            plain = decrypt_payload(body, self.key, request_aad(method, path.split("?")[0]))
            return r, (json.loads(plain) if plain else None)
        return r, body

    def close(self) -> None:
        self.http.close()


def _seed_workdir(task: dict, workdir: Path) -> None:
    if workdir.exists():
        # Fresh scenario every run: stale artifacts would fake a pass.
        import shutil
        shutil.rmtree(workdir)
    workdir.mkdir(parents=True, exist_ok=True)
    for rel, content in (task.get("seed") or {}).items():
        target = workdir / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        text = content() if callable(content) else content
        target.write_text(text, encoding="utf-8")


def _create_agent(client: Client, task: dict, model_ref: str, suffix: str,
                  max_past_actions: int = 128) -> str:
    name = f"eval-{task['id']}-{suffix}"[:120]
    r, body = client.call("POST", "/agents", json={
        "name": name,
        "model_ref": model_ref,
        "context_window": 1000000,
        "max_past_actions": max_past_actions,
    })
    if r.status_code >= 400:
        raise RuntimeError(f"create agent failed: {r.status_code} {body}")
    agent_id = body["agent_id"]
    for app_id in task.get("apps") or []:
        r, body = client.call("POST", f"/agents/{agent_id}/apps", json={"app_id": app_id})
        if r.status_code >= 400:
            raise RuntimeError(f"install {app_id} failed: {r.status_code} {body}")
        r, body = client.call("PUT", f"/agents/{agent_id}/apps/{app_id}/enable")
        if r.status_code >= 400:
            raise RuntimeError(f"enable {app_id} failed: {r.status_code} {body}")
    return agent_id


_TAB_HEADER = re.compile(r"^\[tab (\d+)\] (.*)$")


def _web_search_tab_body(context: str) -> str:
    """Body text of every web_search tab in a rendered agent context.

    Tabs render as ``[tab N] <interface text>`` blocks; a web_search tab's
    interface starts with its ``[web_search]`` title. Only that tab's own
    lines are returned, so a URL the model merely echoed in its answer or in
    a past-action row cannot satisfy a search-result check.
    """
    lines, inside = [], False
    for line in (context or "").splitlines():
        header = _TAB_HEADER.match(line)
        if header:
            inside = "[web_search]" in header.group(2)
            continue
        if inside:
            lines.append(line)
    return "\n".join(lines)


def _url_candidates(text: str) -> list[str]:
    return [u.rstrip(").,;'\"") for u in re.findall(r"https?://\S+", text)]


def _url_key(url: str) -> str:
    """Scheme-less normalized form: host+path, lowercase, no trailing slash."""
    return re.sub(r"^https?://", "", url.strip().lower()).rstrip("/")


def _check_assertion(client: Client, agent_id: str, workdir: Path, a: dict,
                     run_result: dict) -> tuple[bool, str]:
    kind = a["type"]

    def target() -> Path:
        p = Path(a["path"])
        return p if p.is_absolute() else workdir / p

    if kind == "file_exists":
        p = target()
        return p.exists(), f"{p.name} exists"
    if kind == "file_absent":
        p = target()
        return not p.exists(), f"{p.name} absent"
    if kind in ("file_contains", "file_not_contains", "file_regex", "min_bytes"):
        p = target()
        if not p.exists():
            return False, f"missing file {p}"
        if kind == "min_bytes":
            size = len(p.read_bytes())
            return size >= a["n"], f"size {size} >= {a['n']}"
        text = p.read_text(encoding="utf-8", errors="replace")
        if kind == "file_contains":
            ok = a["text"] in text
            return ok, f"contains {a['text']!r}" if ok else f"does not contain {a['text']!r}"
        if kind == "file_not_contains":
            ok = a["text"] not in text
            return ok, f"does not contain {a['text']!r}" if ok else f"still contains {a['text']!r}"
        m = re.search(a["pattern"], text)
        return bool(m), f"matches {a['pattern']!r}: {m.group(0)!r}" if m else f"no match for {a['pattern']!r}"
    if kind == "alarms_min":
        r, body = client.call("GET", f"/agents/{agent_id}/alarms")
        alarms = (body or {}).get("alarms") or [] if isinstance(body, dict) else []
        return len(alarms) >= a["n"], f"{len(alarms)} alarm(s) >= {a['n']}"
    if kind == "notes_contain":
        r, body = client.call("GET", f"/agents/{agent_id}/notes")
        notes = (body or {}).get("notes") or [] if isinstance(body, dict) else []
        blob = json.dumps(notes)
        ok = a["text"] in blob
        return ok, f"note contains {a['text']!r}" if ok else f"no note contains {a['text']!r}"
    if kind == "run_status_in":
        ok = run_result.get("status") in a["values"]
        return ok, f"run status {run_result.get('status')!r} in {a['values']}"
    if kind == "reply_contains":
        # The final answer must name a value (e.g. a tau split-read goal:
        # "reply must name one value") - a read that never reached the reply
        # cannot pass by accident.
        text = str((run_result or {}).get("final_response") or "")
        ok = a["text"] in text
        return ok, (f"reply contains {a['text']!r}" if ok
                    else f"reply does not contain {a['text']!r}")
    if kind == "web_search_result_url":
        # E18: the source URL the answer names must come from a web_search
        # result row, i.e. the tool actually ran and returned that link.
        # Exact match first; a normalized host+path match tolerates the model
        # dropping a query string or trailing slash.
        p = target()
        if not p.exists():
            return False, f"missing file {p}"
        urls = _url_candidates(p.read_text(encoding="utf-8", errors="replace"))
        if not urls:
            return False, "no URL in the answer file"
        _, body = client.call("GET", f"/agents/{agent_id}/context")
        context = (body or {}).get("context") or "" if isinstance(body, dict) else ""
        tab = _web_search_tab_body(context)
        if not tab.strip():
            return False, "no web_search tab in the agent context"
        for url in urls:
            if url in tab:
                return True, f"answer URL {url!r} found verbatim in web_search results"
        keys = {_url_key(u) for u in _url_candidates(tab)}
        for url in urls:
            if _url_key(url) in keys:
                return True, f"answer URL {url!r} matches a web_search result (normalized)"
        return False, (f"answer URL(s) {urls!r} not among the web_search result "
                       f"URL(s) {sorted(keys)!r}")
    return False, f"unknown assertion type {kind!r}"


def _run_payload(goal_spec: dict, goal: str) -> dict:
    """POST /agents/{id}/runs payload for one goal.

    ``--max-turns`` overrides every task's own ``max_turns`` (research arm
    knob: e.g. compare the T-2 wrap-up hint window at 12 vs 20); without it the
    task definition wins, defaulting to 20.
    """
    return {
        "goal": goal,
        "max_turns": (MAX_TURNS if MAX_TURNS is not None
                      else goal_spec.get("max_turns", 20)),
        "timeout_seconds": goal_spec.get("timeout_seconds", 600),
        "max_tokens": 32768,
    }


def run_task(client: Client, task: dict, model_ref: str, keep_agents: bool,
             clean_workdirs: bool) -> dict:
    workdir = REPO / task["workdir"]
    started = time.strftime("%Y%m%d-%H%M%S")
    suffix = f"{started}-{int(time.time() * 1000) % 1000}"
    _seed_workdir(task, workdir)
    agent_id = _create_agent(client, task, model_ref, suffix)
    result = {
        "id": task["id"], "category": task["category"],
        "agent_id": agent_id, "workdir": str(workdir),
        "goals": [], "passed": False,
    }
    try:
        all_ok = True
        for index, goal_spec in enumerate(task["goals"], start=1):
            goal = goal_spec["goal"].replace("{workdir}", str(workdir))
            t0 = time.monotonic()
            payload = _run_payload(goal_spec, goal)
            if TEMPERATURE is not None:
                payload["temperature"] = TEMPERATURE
            r, run = client.call("POST", f"/agents/{agent_id}/runs", json=payload)
            checks = []
            if r.status_code >= 400:
                run = {"status": f"http-{r.status_code}", "error": str(run)[:500]}
                all_ok = False
            else:
                for a in goal_spec.get("assertions") or []:
                    ok, detail = _check_assertion(client, agent_id, workdir, a, run)
                    checks.append({"assertion": a, "ok": ok, "detail": detail})
                    all_ok = all_ok and ok
            result["goals"].append({
                "index": index,
                "goal": goal,
                "status": (run or {}).get("status"),
                "turn_count": (run or {}).get("turn_count"),
                "elapsed_seconds": round(time.monotonic() - t0, 1),
                "final_response": str((run or {}).get("final_response") or "")[:2000],
                "usage": (run or {}).get("usage"),
                # Research E3: the runner's corrective-hint counters and the
                # guard that ended a stalled run, kept in the raw report.
                "hints": (run or {}).get("hints"),
                "stall_reason": (run or {}).get("stall_reason"),
                "repeat_streak": (run or {}).get("repeat_streak"),
                "target_repeat_streak": (run or {}).get("target_repeat_streak"),
                "turns_without_commands": (run or {}).get("turns_without_commands"),
                "temperature": TEMPERATURE,
                "error": (run or {}).get("error"),
                "checks": checks,
                # An HTTP error is a failed run even though it has no checks.
                "ok": (r.status_code < 400) and all(c["ok"] for c in checks),
            })
        result["passed"] = all_ok
    finally:
        if not keep_agents:
            client.call("DELETE", f"/agents/{agent_id}")
        if clean_workdirs and result["passed"]:
            import shutil
            shutil.rmtree(workdir, ignore_errors=True)
    return result


def _report_paths(out_dir: Path, stamp: str, slug: str) -> tuple[Path, Path]:
    """Return a free JSON/Markdown report pair for this run.

    Two runs can finish inside the same second (same timestamp and model
    slug).  Overwriting the earlier report loses evidence, so append the
    first free ``-<n>`` suffix instead; the JSON and Markdown of one run
    always share the same suffix.
    """
    n = 0
    while True:
        suffix = "" if n == 0 else f"-{n}"
        json_path = out_dir / f"{stamp}-{slug}{suffix}.json"
        md_path = out_dir / f"{stamp}-{slug}{suffix}.md"
        if not json_path.exists() and not md_path.exists():
            return json_path, md_path
        n += 1


def _write_reports(results: list[dict], model_ref: str) -> Path:
    out_dir = HERE / "results"
    out_dir.mkdir(exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    slug = re.sub(r"[^A-Za-z0-9]+", "-", model_ref)
    json_path, md_path = _report_paths(out_dir, stamp, slug)
    json_path.write_text(json.dumps({
        "model_ref": model_ref,
        "timestamp": stamp,
        "passed": sum(1 for r in results if r["passed"]),
        "total": len(results),
        "results": results,
    }, indent=2, ensure_ascii=False), encoding="utf-8")

    md = [f"# Agentic eval - {model_ref}", "", f"_{stamp}_", "",
          f"**Score: {sum(1 for r in results if r['passed'])}/{len(results)}**", "",
          "| Task | Category | Result | Run status | Turns | Notes |",
          "| --- | --- | --- | --- | --- | --- |"]
    for r in results:
        last = r["goals"][-1] if r["goals"] else {}
        failed = [
            f"goal {g['index']}: " + "; ".join(c["detail"] for c in g["checks"] if not c["ok"])
            for g in r["goals"] if not g["ok"]
        ]
        notes = " / ".join(failed)[:120].replace("|", "\\|")
        md.append(
            f"| {r['id']} | {r['category']} | {'PASS' if r['passed'] else 'FAIL'} "
            f"| {last.get('status')} | {sum((g.get('turn_count') or 0) for g in r['goals'])} | {notes} |"
        )
    md_path.write_text("\n".join(md) + "\n", encoding="utf-8")
    return md_path


TEMPERATURE = None
MAX_TURNS = None
ARM = "cognithor"

CSV_FIELDS = [
    "model", "task", "arm", "temperature", "pass", "status", "turns",
    "elapsed_s", "input_tokens", "output_tokens", "cost",
]


def _csv_arm_label() -> str:
    """The arm label for new CSV rows, with an optional batch tag.

    Repeat ids are reused across batches of the same probe, so two batches
    under one arm label are indistinguishable in results.csv. Setting
    ``COGNITHOR_CSV_ATTEMPT`` (e.g. ``e11a4``) tags every row written by this
    process as ``<arm>@<tag>`` while keeping the 11-column schema. Rows a
    rerun superseded keep their own label (``...@superseded``) so an exact
    arm filter reproduces the pooled N.
    """
    attempt = os.environ.get("COGNITHOR_CSV_ATTEMPT", "").strip()
    return f"{ARM}@{attempt}" if attempt else ARM


def _csv_task_cell(task: dict, goal: dict) -> str:
    """The task cell for one CSV row.

    Multi-goal tasks carry ``#<index>`` so the goal is identifiable. A goal
    with ``csv_tag`` (a superseded retry, see ``_retry_rows`` in the E4h
    probes) always carries both the index and the tag:
    ``<task>#<index>@<tag>`` - retries of the same goal must stay tellable
    apart from each other and from the final try.
    """
    tag = str(goal.get("csv_tag") or "").strip()
    if tag:
        return f"{task['id']}#{goal['index']}@{tag}"
    if len(task["goals"]) == 1:
        return task["id"]
    return f"{task['id']}#{goal['index']}"


def _append_csv(csv_path: Path, results: list[dict], model_ref: str) -> None:
    """One row per agent run (a goal), so multi-goal tasks contribute one row
    per goal with ``#<index>`` appended to the task id."""
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    new_file = not csv_path.exists()
    temperature = TEMPERATURE if TEMPERATURE is not None else 0.7
    arm_label = _csv_arm_label()
    with csv_path.open("a", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=CSV_FIELDS, lineterminator="\n")
        if new_file:
            writer.writeheader()
        for task in results:
            for goal in task["goals"]:
                usage = goal.get("usage") or {}
                writer.writerow({
                    "model": model_ref,
                    "task": _csv_task_cell(task, goal),
                    "arm": arm_label,
                    "temperature": temperature,
                    "pass": str(bool(goal.get("ok"))).lower(),
                    "status": goal.get("status"),
                    "turns": goal.get("turn_count"),
                    "elapsed_s": goal.get("elapsed_seconds"),
                    "input_tokens": usage.get("input_tokens", 0),
                    "output_tokens": usage.get("output_tokens", 0),
                    "cost": usage.get("cost", 0.0),
                })


def main() -> int:
    global TEMPERATURE, MAX_TURNS, ARM
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--temperature", type=float, default=None,
                        help="pin run temperature (default: server 0.7)")
    parser.add_argument("--max-turns", type=int, default=None,
                        help="override every task goal's max_turns")
    parser.add_argument("--arm", default="cognithor",
                        help="arm label written to the results CSV")
    parser.add_argument("--only", help="comma-separated task ids")
    parser.add_argument("--model-ref", help="provider::model override (default: template agent's)")
    parser.add_argument("--template-agent", default="test-agent",
                        help="agent whose model_ref is copied when --model-ref is absent")
    parser.add_argument("--keep-agents", action="store_true",
                        help="do not delete the per-task agents afterwards")
    parser.add_argument("--clean-workdirs", action="store_true",
                        help="delete a task's workdir when it passes")
    parser.add_argument("--csv", help="append one row per run to this results CSV")
    args = parser.parse_args()
    TEMPERATURE = args.temperature
    MAX_TURNS = args.max_turns
    ARM = args.arm

    client = Client()
    try:
        model_ref = args.model_ref
        if not model_ref:
            r, agents = client.call("GET", "/agents")
            template = next((a for a in agents if a["name"] == args.template_agent), None)
            if template is None:
                print(f"template agent {args.template_agent!r} not found; pass --model-ref")
                return 2
            model_ref = template["model_ref"]

        selected = TASKS
        if args.only:
            wanted = {t.strip() for t in args.only.split(",") if t.strip()}
            selected = [t for t in TASKS if t["id"] in wanted]

        results = []
        for task in selected:
            print(f"== {task['id']} ({task['category']}) ...", flush=True)
            res = run_task(client, task, model_ref, args.keep_agents,
                           args.clean_workdirs)
            results.append(res)
            print(f"   {'PASS' if res['passed'] else 'FAIL'} "
                  f"({', '.join(str(g.get('status')) for g in res['goals'])})",
                  flush=True)
        md_path = _write_reports(results, model_ref)
        if args.csv:
            _append_csv(Path(args.csv).expanduser(), results, model_ref)
        passed = sum(1 for r in results if r["passed"])
        print(f"\nScore: {passed}/{len(results)}  report: {md_path}")
        return 0 if passed == len(results) else 1
    finally:
        client.close()


if __name__ == "__main__":
    sys.exit(main())

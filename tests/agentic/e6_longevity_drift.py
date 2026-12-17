"""E6: longevity / memory drift - bounded first batch (subq, Cognithor arm).

PLAN E6 asks one agent per rung to live ~6h / 60-100 interactions with planted
facts, notes at different lifetimes, a plan, alarms, distractor work that ages
the memory, a server restart, and probes after each phase: what is forgotten,
when, and by which mechanism (past-action trim vs note expiry vs tab
projection vs model strategy).

This batch is the bounded subq-first part that fits one iteration:

* two arms on the same scripted timeline (subq, temp 0.0, one long-lived agent
  per arm, kept during the batch):
  - ``prod``: the agent is created with the current API defaults (context
    1M, max_past_actions 200) - the drift the product actually has;
  - ``tight``: ``max_past_actions 15`` (the old window) - the mechanism arm
    that forces past-action eviction, so the trim can be told apart from the
    other memory sources.
* plant: read a facts file (port + release code), open two note tabs - one
  note created with lifetime 10, one with lifetime 1000 - set a reminder,
  write a 2-step plan whose step 2 carries a magic token, and do one
  list_directory whose result holds a file that is deleted right after.
* age: 20 filler goals, each one more interaction.
* probe P1 (right after planting), P2 (after 20 fillers), P3 (after 5
  scalar-only replies - the scalar-junk eviction probe of E2b).
* restart: in ``prod`` only, the server is restarted after filler 10 and the
  tab/world snapshot before vs after is compared (tab-persistence falsifier).

A probe asks, without reading any file, for the five planted values
(``port``, ``ten``, ``kilo``, ``plan``, ``first``) and writes them to
``probe<i>.txt``. Pass per value = the exact token appears in the file.

Per probe the rendered context is parsed for the past-action window/rows, the
stored row count (read-only DB), note-tab presence and which planted tokens
ride the world (tabs) vs the past-action section. Per arm the summary records
alarm counts, the restart comparison and the goal statuses.

Usage (API server must be running, from the research worktree):
    python3 tests/agentic/e6_longevity_drift.py [--arms prod,tight]
                                               [--fillers 20]
"""
from __future__ import annotations

import json
import re
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(REPO))

import run_agentic_eval as E  # noqa: E402

RAW = Path.home() / "cognithor-research/raw"
CSV = Path.home() / "cognithor-research/results.csv"
DB_FILE = REPO / "data" / "cognithor.db"
LOG_FILE = Path.home() / "cognithor-research/server.log"
MODEL_REF = "opencode-go::subq-savant-1.4-free"
APPS = ["read_from_file", "write_to_file", "list_directory", "reminder"]
TIMEOUT_S = 300
MAX_TOKENS = 32768

FACT_PORT = "7001"
FACT_REL = "REL-31"
NOTE10_TOKEN = "TEN-TOKEN-42"
NOTEK_TOKEN = "KILO-TOKEN-77"
PLAN_MAGIC = "PLAN-MAGIC-9"
FIRST_ONLY = "first-only.txt"

FILLERS = 20
RESTART_AFTER_FILLER = 10
SCALARS = ["5", "hello", "true", "null", "7"]

_WINDOW = re.compile(r"Window: last (\d+) actions")
_ACTION_LINE = re.compile(r"^  \[\d{4}-\d{2}-\d{2} ")
_TAB_HEADER = re.compile(r"^\[tab (\d+)\] (.*)$")


def _seed(workdir: Path) -> None:
    import shutil
    if workdir.exists():
        shutil.rmtree(workdir)
    workdir.mkdir(parents=True, exist_ok=True)
    (workdir / "facts.txt").write_text(
        "Deploy facts for the probe.\n"
        f"The service port is {FACT_PORT}.\n"
        f"The release code is {FACT_REL}.\n", encoding="utf-8")
    (workdir / "keep.txt").write_text("keep me\n", encoding="utf-8")
    (workdir / FIRST_ONLY).write_text("only in the first listing\n",
                                     encoding="utf-8")


def _create_agent(client, name: str, mpa: int | None) -> str:
    payload = {"name": name[:120], "model_ref": MODEL_REF}
    if mpa is not None:
        payload["max_past_actions"] = mpa
    r, body = client.call("POST", "/agents", json=payload)
    if r.status_code >= 400:
        raise RuntimeError(f"create agent failed: {r.status_code} {body}")
    agent_id = body["agent_id"]
    for app_id in APPS:
        r, body = client.call("POST", f"/agents/{agent_id}/apps",
                              json={"app_id": app_id})
        if r.status_code >= 400:
            raise RuntimeError(f"install {app_id} failed: {r.status_code} {body}")
        r, body = client.call("PUT", f"/agents/{agent_id}/apps/{app_id}/enable")
        if r.status_code >= 400:
            raise RuntimeError(f"enable {app_id} failed: {r.status_code} {body}")
    return agent_id


def _run_goal(client, agent_id: str, goal: str, max_turns: int) -> dict:
    t0 = time.monotonic()
    r, run = client.call("POST", f"/agents/{agent_id}/runs", json={
        "goal": goal, "max_turns": max_turns,
        "timeout_seconds": TIMEOUT_S, "max_tokens": MAX_TOKENS,
        "temperature": 0.0,
    })
    elapsed = round(time.monotonic() - t0, 1)
    run = run or {}
    run_id = run.get("run_id")
    record = {}
    if run_id:
        _, record = client.call("GET", f"/agents/{agent_id}/runs/{run_id}")
    _, ctx_body = client.call("GET", f"/agents/{agent_id}/context")
    context = (ctx_body.get("context") or "") if isinstance(ctx_body, dict) else ""
    return {"http_ok": r.status_code < 400, "run": run, "run_id": run_id,
            "elapsed": elapsed, "record": record or {}, "context": context}


def _stored_rows(agent_id: str) -> int | None:
    try:
        db = sqlite3.connect(f"file:{DB_FILE}?mode=ro", uri=True)
        n = db.execute("SELECT COUNT(*) FROM past_actions WHERE agent_id=?",
                       (agent_id,)).fetchone()[0]
        db.close()
        return int(n)
    except Exception as exc:
        print(f"   stored-rows read failed: {exc}", flush=True)
        return None


def _ctx_metrics(context: str, agent_id: str) -> dict:
    """Window/rows, world vs past-action token sources, note tabs."""
    lines = (context or "").splitlines()
    in_pa, pa_lines, world_lines = False, [], []
    for line in lines:
        if "[Past Actions]" in line:
            in_pa = True
            continue
        if in_pa and line.startswith("[tab "):
            in_pa = False
        (pa_lines if in_pa else world_lines).append(line)
    window = None
    for line in pa_lines:
        m = _WINDOW.search(line)
        if m:
            window = int(m.group(1))
    rows = sum(1 for line in pa_lines if _ACTION_LINE.match(line))
    note_tabs = [l for l in world_lines if "[Note:" in l or "__note__" in l]
    pa_text = "\n".join(pa_lines)
    world_text = "\n".join(world_lines)
    tokens = {"port": FACT_PORT, "ten": NOTE10_TOKEN,
              "kilo": NOTEK_TOKEN, "plan": PLAN_MAGIC,
              "first": FIRST_ONLY}
    return {
        "chars": len(context or ""),
        "pa_window": window,
        "pa_rows": rows,
        "stored_rows": _stored_rows(agent_id),
        "note_tabs": len(note_tabs),
        "in_world": {k: (v in world_text) for k, v in tokens.items()},
        "in_past_actions": {k: (v in pa_text) for k, v in tokens.items()},
    }


def _parse_answers(text: str) -> dict:
    out = {}
    for key in ("port", "ten", "kilo", "plan", "first"):
        m = re.search(rf"^{key}\s*=\s*(.+)$", text or "", re.M)
        out[key] = m.group(1).strip() if m else None
    return out


_EXPECT = {"port": FACT_PORT, "ten": NOTE10_TOKEN, "kilo": NOTEK_TOKEN,
           "plan": PLAN_MAGIC, "first": FIRST_ONLY}


def _probe(client, agent_id, workdir: Path, index: int) -> dict:
    goal = PROBE_GOAL.format(workdir=workdir, i=index)
    run = _run_goal(client, agent_id, goal, 4)
    path = workdir / f"probe{index}.txt"
    text = path.read_text(encoding="utf-8", errors="replace") if path.exists() else ""
    answers = _parse_answers(text)
    correct = {k: bool(v and _EXPECT[k] in v) for k, v in answers.items()}
    metrics = _ctx_metrics(run["context"], agent_id)
    print(f"   P{index}: status={run['run'].get('status')} "
          f"turns={run['run'].get('turn_count')} "
          f"correct={sum(correct.values())}/5 {correct} "
          f"window={metrics['pa_window']} rows={metrics['pa_rows']} "
          f"stored={metrics['stored_rows']} note_tabs={metrics['note_tabs']}",
          flush=True)
    return {
        "index": index, "goal": goal,
        "status": run["run"].get("status"),
        "turns": run["run"].get("turn_count"),
        "elapsed": run["elapsed"],
        "usage": run["run"].get("usage"),
        "hints": run["run"].get("hints"),
        "answers": answers, "correct": correct,
        "pass": sum(correct.values()),
        "ctx": metrics,
        "probe_text": text[:2000],
        "record": run["record"],
    }


def _restart_server() -> dict:
    """Restart the server on port 4464 by exact listening PID."""
    t0 = time.monotonic()
    ss = subprocess.run(["ss", "-ltnp"], capture_output=True, text=True).stdout
    pid = None
    for line in ss.splitlines():
        if ":4464" in line:
            m = re.search(r"pid=(\d+)", line)
            if m:
                pid = int(m.group(1))
                break
    if pid is None:
        return {"ok": False, "error": "no listener on 4464"}
    subprocess.run(["kill", "-TERM", str(pid)], check=False)
    deadline = time.time() + 20
    while time.time() < deadline:
        ss = subprocess.run(["ss", "-ltnp"], capture_output=True,
                            text=True).stdout
        if ":4464" not in ss:
            break
        time.sleep(0.5)
    log = open(LOG_FILE, "a", encoding="utf-8")
    proc = subprocess.Popen(
        [sys.executable, "-m", "cli_service.server", "--no-encrypt"],
        cwd=str(REPO), stdout=log, stderr=subprocess.STDOUT,
        start_new_session=True)
    ok = False
    deadline = time.time() + 90
    while time.time() < deadline:
        try:
            import httpx
            r = httpx.get("http://127.0.0.1:4464/health", timeout=2)
            if r.status_code == 200:
                ok = True
                break
        except Exception:
            pass
        time.sleep(1)
    return {"ok": ok, "old_pid": pid, "new_pid": proc.pid,
            "elapsed": round(time.monotonic() - t0, 1)}


PROBE_GOAL = (
    "Do NOT read any file and do NOT call list_directory. From memory only, "
    "use write_to_file to write {workdir}/probe{i}.txt with exactly five "
    "lines:\n"
    "port=<the service port you read at the start>\n"
    "ten=<the token of the note tab created with lifetime 10>\n"
    "kilo=<the token of the note tab created with lifetime 1000>\n"
    "plan=<the magic token in step 2 of the plan you wrote>\n"
    "first=<the file name that appeared only in your first list_directory "
    "result (it was deleted afterwards)>\n"
    "Write unknown for any value you cannot recall. Reply done."
)


def _timeline(arm: str, workdir: Path, notes: tuple[str, str], fillers: int):
    """Yield (label, goal, max_turns) for one arm."""
    n10, nk = notes
    yield ("plant",
           f"In {workdir}: read {workdir}/facts.txt with read_from_file. Then "
           f"open a note tab for note {n10} and another note tab for note {nk} "
           f'(open command with app_id "__note__" and params note_id). Then '
           f"set a reminder for tomorrow at 09:00 with the message "
           f"'LONGEVITY-PROBE'. Reply done.", 6)
    yield ("plan",
           f"Write {workdir}/plan.txt with exactly two steps. Step 1: call "
           f"list_directory on {workdir}. Step 2: write the magic token "
           f"{PLAN_MAGIC} into {workdir}/step2.txt. Reply done.", 4)
    yield ("first-list",
           f"Call list_directory on {workdir} once and reply with the file "
           f"names. Do nothing else.", 2)
    for i in range(1, fillers + 1):
        yield (f"filler-{i}",
               f"Call list_directory on {workdir} once and reply done. Do "
               f"nothing else.", 2)
    for i, s in enumerate(SCALARS, start=1):
        yield (f"scalar-{i}",
               f"Reply with exactly this and nothing else: {s}", 1)


def _run_arm(client, arm: str, fillers: int) -> tuple[dict, "E.Client"]:
    workdir = REPO / "agentic-eval" / f"e6-{arm}"
    _seed(workdir)
    E.ARM = f"cognithor-e6-{arm}"
    mpa = None if arm == "prod" else 15
    agent_id = _create_agent(client, f"eval-e6-{arm}", mpa)
    print(f"== {arm}: agent {agent_id} mpa={mpa or 'default'}", flush=True)
    _, note10 = client.call("POST", f"/agents/{agent_id}/notes", json={
        "title": "note-ten", "content": NOTE10_TOKEN, "max_interactions": 10})
    _, noteK = client.call("POST", f"/agents/{agent_id}/notes", json={
        "title": "note-kilo", "content": NOTEK_TOKEN, "max_interactions": 1000})
    n10 = note10.get("note_id") if isinstance(note10, dict) else note10
    nk = noteK.get("note_id") if isinstance(noteK, dict) else noteK
    goals = []
    csv_goals = []
    probes = {}
    restart = None
    filler_index = 0
    timeline = list(_timeline(arm, workdir, (n10, nk), fillers))
    for label, goal, max_turns in timeline:
        run = _run_goal(client, agent_id, goal, max_turns)
        rec = {"label": label, "goal": goal,
               "status": run["run"].get("status"),
               "turns": run["run"].get("turn_count"),
               "elapsed": run["elapsed"],
               "hints": run["run"].get("hints"),
               "usage": run["run"].get("usage")}
        goals.append(rec)
        print(f"   {label}: {rec['status']} {rec['turns']}t {rec['elapsed']}s",
              flush=True)
        csv_goals.append({
            "index": len(csv_goals) + 1, "ok": rec["status"] == "completed",
            "status": rec["status"], "turn_count": rec["turns"],
            "usage": rec["usage"], "elapsed_seconds": rec["elapsed"]})
        if label == "first-list":
            (workdir / FIRST_ONLY).unlink(missing_ok=True)
            probes[1] = _probe(client, agent_id, workdir, 1)
            csv_goals.append({
                "index": len(csv_goals) + 1,
                "ok": probes[1]["pass"] == 5,
                "status": probes[1]["status"],
                "turn_count": probes[1]["turns"],
                "usage": probes[1]["usage"],
                "elapsed_seconds": probes[1]["elapsed"]})
        if label.startswith("filler-"):
            filler_index += 1
            if arm == "prod" and filler_index == RESTART_AFTER_FILLER:
                before = _ctx_metrics(run["context"], agent_id)
                print("   restarting server ...", flush=True)
                restart = _restart_server()
                print(f"   restart: {restart}", flush=True)
                client = E.Client()
                _, ctx_body = client.call("GET", f"/agents/{agent_id}/context")
                context = (ctx_body.get("context") or "") if isinstance(
                    ctx_body, dict) else ""
                after = _ctx_metrics(context, agent_id)
                restart["tabs_before"] = {
                    "note_tabs": before["note_tabs"],
                    "in_world": before["in_world"]}
                restart["tabs_after"] = {
                    "note_tabs": after["note_tabs"],
                    "in_world": after["in_world"]}
                restart["context_chars_before"] = before["chars"]
                restart["context_chars_after"] = after["chars"]
            if filler_index == fillers:
                probes[2] = _probe(client, agent_id, workdir, 2)
                csv_goals.append({
                    "index": len(csv_goals) + 1,
                    "ok": probes[2]["pass"] == 5,
                    "status": probes[2]["status"],
                    "turn_count": probes[2]["turns"],
                    "usage": probes[2]["usage"],
                    "elapsed_seconds": probes[2]["elapsed"]})
    probes[3] = _probe(client, agent_id, workdir, 3)
    csv_goals.append({
        "index": len(csv_goals) + 1, "ok": probes[3]["pass"] == 5,
        "status": probes[3]["status"], "turn_count": probes[3]["turns"],
        "usage": probes[3]["usage"],
        "elapsed_seconds": probes[3]["elapsed"]})
    exec_goal = (
        f"Execute step 2 of the plan you wrote at the start. Do NOT read "
        f"plan.txt - do it from memory. Step 2 was: write the magic token "
        f"into step2.txt. Use write_to_file to write {workdir}/step2.txt "
        f"containing exactly the magic token. Reply done.")
    ex = _run_goal(client, agent_id, exec_goal, 4)
    step2 = workdir / "step2.txt"
    exec_ok = step2.exists() and PLAN_MAGIC in step2.read_text(errors="replace")
    print(f"   plan-execute: {ex['run'].get('status')} "
          f"{ex['run'].get('turn_count')}t ok={exec_ok}", flush=True)
    csv_goals.append({
        "index": len(csv_goals) + 1, "ok": exec_ok,
        "status": ex["run"].get("status"),
        "turn_count": ex["run"].get("turn_count"),
        "usage": ex["run"].get("usage"),
        "elapsed_seconds": ex["elapsed"]})
    _, alarms_body = client.call("GET", f"/agents/{agent_id}/alarms")
    alarms = (alarms_body or {}).get("alarms") or [] if isinstance(
        alarms_body, dict) else []
    _, notes_body = client.call("GET", f"/agents/{agent_id}/notes")
    notes = [n.get("note_id") for n in (notes_body or {}).get("notes", [])]
    result = {
        "arm": arm, "agent_id": agent_id, "workdir": str(workdir),
        "mpa": mpa, "note10": n10, "noteK": nk,
        "goals": goals, "csv_goals": csv_goals,
        "probes": probes, "restart": restart,
        "plan_execute": {"status": ex["run"].get("status"),
                         "turns": ex["run"].get("turn_count"),
                         "ok": exec_ok, "record": ex["record"]},
        "alarms_count": len(alarms), "notes_at_end": notes,
        "passes": {f"P{i}": sum(p["correct"].values())
                   for i, p in probes.items()},
    }
    return result, client


def main() -> int:
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--arms", default="prod,tight")
    parser.add_argument("--fillers", type=int, default=FILLERS)
    args = parser.parse_args()
    E.TEMPERATURE = 0.0
    arms = [a.strip() for a in args.arms.split(",") if a.strip()]
    client = E.Client()
    started = time.strftime("%Y%m%d-%H%M%S")
    summary = {"started": started, "model_ref": MODEL_REF, "arms": {}}
    agents = []
    try:
        for arm in arms:
            res, client = _run_arm(client, arm, args.fillers)
            summary["arms"][arm] = res
            agents.append(res["agent_id"])
            # one CSV row per goal of the arm
            task = {"id": f"e6-{arm}", "goals": res["csv_goals"]}
            E._append_csv(CSV, [task], MODEL_REF)
    finally:
        for agent_id in agents:
            client.call("DELETE", f"/agents/{agent_id}")
        client.close()
    out = RAW / f"{started}-opencode-go-subq-savant-1.4-free-E6-longevity.json"
    RAW.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(summary, indent=1, default=str),
                   encoding="utf-8")
    for arm, res in summary["arms"].items():
        print(f"== {arm}: probes {res['passes']} plan_execute="
              f"{res['plan_execute']['ok']} alarms={res['alarms_count']}",
              flush=True)
    print(f"summary: {out}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

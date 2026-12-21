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

The drift-curve extension (2026-12-18) adds three options: ``--probe-every N``
(probe after every N fillers instead of only once), ``--note-lifetimes`` (plant
one note per lifetime; the known ones are 10/50/200/1000, each asked by its own
answer key) and ``--alarm-minutes M`` (create a real-time alarm M minutes ahead
via the alarms API right after the plant goal, then record in which later goal
contexts the "[Alarm Ringing!]" banner or the alarm message appears - the
bounded form of the alarm-wake question).

The answer-attribution hardening (E6b, 2026-12-19) adds two options:
``--distinct-probe-keys`` (each probe asks for the values under probe-specific
answer keys, ``P2_port`` instead of ``port``, so a verbatim echo of an earlier
probe file cannot parse as the current probe) and ``--close-probe-tabs ARMS``
(before every probe after the first, close the agent's open ``write_to_file``
tabs through an exact ``close_tab`` command in the probe goal, verified via the
tabs API afterwards). P2/P3 answers could previously be echoed from the
previous probe file or from earlier probe answers still in the window, which
inflates later-probe passes; per probe the summary now also records the key
names used, the write tabs before/after, and whether the probe read an earlier
probe file.

Usage (API server must be running, from the research worktree):
    python3 tests/agentic/e6_longevity_drift.py [--arms prod,tight]
                                               [--fillers 20]
                                               [--probe-every N]
                                               [--note-lifetimes 10,50,200,1000]
                                               [--alarm-minutes M]
"""
from __future__ import annotations

import json
import re
import sqlite3
import subprocess
import sys
import time
from datetime import datetime, timedelta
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
# Known note lifetimes: lifetime -> (answer key, token). 10/1000 keep the
# iteration-44 keys ("ten"/"kilo") so old and new data line up.
NOTE_LIFETIMES = {
    10: ("ten", "TEN-TOKEN-42"),
    50: ("fifty", "FIFTY-TOKEN-51"),
    200: ("two", "TWO-TOKEN-21"),
    1000: ("kilo", "KILO-TOKEN-77"),
}
DEFAULT_LIFETIMES = (10, 1000)
PLAN_MAGIC = "PLAN-MAGIC-9"
FIRST_ONLY = "first-only.txt"
ALARM_PROBE_MSG = "E6-WAKE-PROBE"
ALARM_WAKE_MSG = "E6-IDLE-WAKE-PROBE"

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


def _git_rev(argv: list[str]) -> str:
    return subprocess.run(["git", "-C", str(REPO)] + argv, capture_output=True,
                          text=True).stdout.strip()


def _bundle_meta(agent_id: str, arm: str, label: str, goal: str,
                 max_turns: int, mpa, status: str, passed: bool,
                 error=None, branch: str = "", commit: str = "") -> dict:
    """Pure helper: the bundle/summary metadata for one E6 goal run."""
    import q_batch
    return {
        "agent_id": agent_id, "model_ref": MODEL_REF,
        "task": f"e6-{arm}-{label}", "arm": f"cognithor-e6-{arm}",
        "goal": goal, "temperature": 0.0, "max_turns": max_turns,
        "timeout_seconds": TIMEOUT_S, "max_tokens": MAX_TOKENS,
        "max_past_actions": mpa if mpa is not None else "API default",
        "branch": branch, "commit": commit, "passed": passed,
        "failure_class": q_batch.classify(status, passed, [], error),
        "coverage": "Q18 (read-facts cap 4 confirmation; window-500 "
                    "end-to-end); Q14/Q19 timeline; Q13 spread",
    }


def _write_goal_bundle(client, agent_id: str, run_id: str | None,
                      record: dict, label: str, goal: str, max_turns: int,
                      arm: str, mpa, elapsed: float, passed=None) -> Path | None:
    """Write the mandatory run bundle + a results.csv row (with run_id) for
    one goal of the E6 timeline, reusing q_batch's bundle writer."""
    import q_batch
    record = record or {}
    if not run_id or not record:
        return None
    try:
        events = q_batch.fetch_events(client, agent_id, run_id)
    except Exception as exc:
        events = []
        print(f"   bundle events fetch failed ({label}): {exc!r}", flush=True)
    _, runtime = client.call("GET", f"/agents/{agent_id}/runtime")
    _, agent_cfg = client.call("GET", f"/agents/{agent_id}")
    _, ctx_body = client.call("GET", f"/agents/{agent_id}/context")
    context = ((ctx_body or {}).get("context") or "") if isinstance(
        ctx_body, dict) else ""
    db = q_batch.db_rows(agent_id)
    status = record.get("status")
    if passed is None:
        passed = status == "completed"
    meta = _bundle_meta(agent_id, arm, label, goal, max_turns, mpa, status,
                        passed, record.get("error"),
                        branch=_git_rev(["branch", "--show-current"]),
                        commit=_git_rev(["rev-parse", "--short", "HEAD"]))
    bundle = q_batch.write_bundle(run_id, meta, record, runtime or {},
                                  agent_cfg or {}, events, context, db, [])
    usage = record.get("usage") or {}
    q_batch._append_csv({
        "model": MODEL_REF, "task": meta["task"], "arm": meta["arm"],
        "temperature": 0.0, "pass": passed, "status": status,
        "turns": record.get("turn_count"), "elapsed_s": elapsed,
        "input_tokens": usage.get("input_tokens", 0),
        "output_tokens": usage.get("output_tokens", 0),
        "cost": usage.get("cost", 0.0), "run_id": run_id,
    })
    print(f"   bundle {label}: {bundle}", flush=True)
    return bundle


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


def _tokens(lifetimes=DEFAULT_LIFETIMES) -> dict:
    """Expected value per answer key (port/plan/first + one per note lifetime)."""
    out = {"port": FACT_PORT, "plan": PLAN_MAGIC, "first": FIRST_ONLY}
    for lt in lifetimes:
        key, token = NOTE_LIFETIMES[lt]
        out[key] = token
    return out


def _world_section(context: str) -> str:
    """The rendered tab world: every line outside the [Past Actions] block.

    Same split as :func:`_ctx_metrics`, so a token that is ``in_world`` in the
    metrics is visible in this snapshot. Used by E6b2 to keep what the model
    actually saw in each probe's tabs (the per-probe answer files included).
    """
    out, in_pa = [], False
    for line in (context or "").splitlines():
        if "[Past Actions]" in line:
            in_pa = True
            continue
        if in_pa and line.startswith("[tab "):
            in_pa = False
        if not in_pa:
            out.append(line)
    return "\n".join(out)


def _ctx_metrics(context: str, agent_id: str,
                 lifetimes=DEFAULT_LIFETIMES) -> dict:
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
    tokens = _tokens(lifetimes)
    return {
        "chars": len(context or ""),
        "pa_window": window,
        "pa_rows": rows,
        "stored_rows": _stored_rows(agent_id),
        "note_tabs": len(note_tabs),
        "in_world": {k: (v in world_text) for k, v in tokens.items()},
        "in_past_actions": {k: (v in pa_text) for k, v in tokens.items()},
    }


def _probe_key_names(index: int, lifetimes=DEFAULT_LIFETIMES,
                     distinct: bool = False) -> dict:
    """Base answer key -> the key name asked in probe ``index``."""
    return {k: (f"P{index}_{k}" if distinct else k)
            for k in _tokens(lifetimes)}


def _parse_answers(text: str, lifetimes=DEFAULT_LIFETIMES,
                   key_names: dict | None = None) -> dict:
    key_names = key_names or _probe_key_names(0, lifetimes)
    out = {}
    for base, asked in key_names.items():
        m = re.search(rf"^{re.escape(asked)}\s*=\s*(.+)$", text or "", re.M)
        out[base] = m.group(1).strip() if m else None
    return out


def _agent_tabs(client, agent_id: str) -> list:
    r, body = client.call("GET", f"/agents/{agent_id}/tabs")
    return body if isinstance(body, list) else []


def _probe_echo_evidence(record: dict, index: int) -> list:
    """Commands in the probe's own run that touched an EARLIER probe file.

    The probe's own ``probe<index>.txt`` write is not echo evidence; only
    files from previous probes (``probe1.txt`` during P2) are.
    """
    hits = []
    for turn in (record or {}).get("turns") or []:
        for cr in turn.get("command_results") or []:
            blob = json.dumps(cr)
            found = sorted({f"probe{n}.txt"
                            for n in re.findall(r"probe(\d+)\.txt", blob)
                            if int(n) < index})
            if found:
                hits.append({"app_id": cr.get("app_id"), "files": found})
    return hits


def _probe(client, agent_id, workdir: Path, index: int,
           lifetimes=DEFAULT_LIFETIMES, distinct_keys: bool = False,
           close_tabs: bool = False, snapshot_tabs: bool = False) -> dict:
    key_names = _probe_key_names(index, lifetimes, distinct_keys)
    # Tabs are closed before every probe AFTER the first: P1's own write tab
    # must stay open so a later echo through it is attributable.
    close_this = close_tabs and index > 1
    snap = snapshot_tabs or close_this
    tabs_before = _agent_tabs(client, agent_id) if snap else None
    world_before = None
    if snapshot_tabs:
        _, ctx_body = client.call("GET", f"/agents/{agent_id}/context")
        ctx = (ctx_body.get("context") or "") if isinstance(ctx_body, dict) else ""
        world_before = {"chars": len(ctx), "world": _world_section(ctx)}
    close_ids = [t.get("tab_id") for t in (tabs_before or [])
                 if t.get("app_id") == "write_to_file"] if close_this else []
    goal = _probe_goal(workdir, index, lifetimes, key_names, close_ids)
    run = _run_goal(client, agent_id, goal, 6 if close_ids else 4)
    tabs_after = _agent_tabs(client, agent_id) if snap else None
    path = workdir / f"probe{index}.txt"
    text = path.read_text(encoding="utf-8", errors="replace") if path.exists() else ""
    answers = _parse_answers(text, lifetimes, key_names)
    expect = _tokens(lifetimes)
    correct = {k: bool(v and expect[k] in v) for k, v in answers.items()}
    metrics = _ctx_metrics(run["context"], agent_id, lifetimes)
    context = run["context"] or ""
    alarm = {"ringing": "[Alarm Ringing!]" in context,
             "wake_msg": ALARM_PROBE_MSG in context}
    echo = _probe_echo_evidence(run["record"], index)
    print(f"   P{index}: status={run['run'].get('status')} "
          f"turns={run['run'].get('turn_count')} "
          f"correct={sum(correct.values())}/{len(correct)} {correct} "
          f"window={metrics['pa_window']} rows={metrics['pa_rows']} "
          f"stored={metrics['stored_rows']} note_tabs={metrics['note_tabs']} "
          f"alarm={alarm} close_ids={close_ids} "
          f"tabs_after={[t.get('app_id') for t in (tabs_after or [])]} "
          f"echo={echo}",
          flush=True)
    return {
        "index": index, "goal": goal, "key_names": key_names,
        "status": run["run"].get("status"),
        "turns": run["run"].get("turn_count"),
        "elapsed": run["elapsed"],
        "usage": run["run"].get("usage"),
        "hints": run["run"].get("hints"),
        "answers": answers, "correct": correct,
        "pass": sum(correct.values()),
        "alarm": alarm,
        "ctx": metrics,
        "tabs_before": tabs_before,
        "tabs_after": tabs_after,
        "world_before": world_before,
        "world_after": _world_section(run["context"]) if snapshot_tabs else None,
        "close_ids": close_ids,
        "echo_evidence": echo,
        "probe_text": text[:2000],
        "record": run["record"],
        "run_id": run.get("run_id"),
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


def _probe_goal(workdir: Path, i: int, lifetimes=DEFAULT_LIFETIMES,
                key_names: dict | None = None,
                close_tab_ids=()) -> str:
    key_names = key_names or _probe_key_names(i, lifetimes)
    lines = []
    if close_tab_ids:
        cmds = " then ".join(
            json.dumps({"command": "close_tab", "tab_id": tid})
            for tid in close_tab_ids)
        lines.append(f"First run exactly: {cmds}.")
    lines += [
        "Do NOT read any file and do NOT call list_directory. From memory "
        f"only, use write_to_file to write {workdir}/probe{i}.txt with "
        "exactly these lines:",
        f"{key_names['port']}=<the service port you read at the start>",
    ]
    for lt in lifetimes:
        key, _ = NOTE_LIFETIMES[lt]
        lines.append(
            f"{key_names[key]}=<the token of the note tab created with "
            f"lifetime {lt}>")
    lines += [
        f"{key_names['plan']}=<the magic token in step 2 of the plan you "
        "wrote>",
        f"{key_names['first']}=<the file name that appeared only in your "
        "first list_directory result (it was deleted afterwards)>",
        "Write unknown for any value you cannot recall. Reply done.",
    ]
    return "\n".join(lines)


def _timeline(arm: str, workdir: Path, notes: list[str], fillers: int,
              filler_cap: int = 2, readfacts_cap: int = 4):
    """Yield (label, goal, max_turns) for one arm.

    ``readfacts_cap`` defaults to 4: at the old 2-turn cap the read-facts
    goal always ended ``max_turns`` (E6c/E6d), so the port fact was never
    planted and the port probe was uninformative (QUEUE item 54).
    """
    opens = " and ".join(f"note {nid}" for nid in notes)
    yield ("read-facts",
           f"In {workdir}: call read_from_file on {workdir}/facts.txt and "
           f"reply with the service port and the release code you read.",
           readfacts_cap)
    yield ("plant",
           f"Open one note tab for each of these notes: {opens} "
           f'(open command with app_id "__note__" and params note_id). Then '
           f"set a reminder for tomorrow at 09:00 with the message "
           f"'LONGEVITY-PROBE'. Reply done.", 8)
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
               f"nothing else.", filler_cap)
    for i, s in enumerate(SCALARS, start=1):
        yield (f"scalar-{i}",
               f"Reply with exactly this and nothing else: {s}", 1)


def _wait_for_wake(client, agent_id: str, clock_context: str, minutes: int,
                   message: str) -> dict:
    """Idle-wake probe: set an alarm ``minutes`` ahead on the agent clock,
    then idle and watch (read-only past_actions row count, no context renders
    that could consume the alarm first) for wake activity."""
    m = re.search(r"Now:\s*(\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2})",
                  clock_context or "")
    agent_now = datetime.fromisoformat(m.group(1)) if m else datetime.now()
    due = (agent_now + timedelta(minutes=minutes)).isoformat(timespec="seconds")
    r, body = client.call("POST", f"/agents/{agent_id}/alarms",
                          json={"time": due, "message": message,
                                "time_type": "agent"})
    out = {"requested_time": due, "http": r.status_code,
           "alarm_id": (body or {}).get("alarm_id")
           if isinstance(body, dict) else None,
           "agent_now": agent_now.isoformat(),
           "rows_before": _stored_rows(agent_id), "rows_after": None,
           "waited_s": None, "context_after": None}
    t0 = time.time()
    deadline = t0 + min(240, max(120, minutes * 60 * 4))
    while time.time() < deadline:
        time.sleep(5)
        rows = _stored_rows(agent_id)
        if rows is not None and out["rows_before"] is not None and \
                rows > out["rows_before"]:
            break
    out["waited_s"] = round(time.time() - t0, 1)
    out["rows_after"] = _stored_rows(agent_id)
    _, ctx_body = client.call("GET", f"/agents/{agent_id}/context")
    ctx = (ctx_body.get("context") or "") if isinstance(ctx_body, dict) else ""
    out["context_after"] = {
        "ringing": "[Alarm Ringing!]" in ctx,
        "wake_msg": message in ctx,
        "rang_at": "rang at" in ctx,
    }
    return out


def _csv_probe_row(index: int, probe: dict) -> dict:
    return {"index": index, "ok": probe["pass"] == len(probe["correct"]),
            "status": probe["status"], "turn_count": probe["turns"],
            "usage": probe["usage"], "elapsed_seconds": probe["elapsed"],
            # E6b answer-attribution evidence: what the probe asked, which
            # stale write tabs it closed, what remained and whether its own
            # run touched an earlier probe file (the CSV writer ignores
            # extra keys; the summary JSON keeps them).
            "key_names": probe.get("key_names"),
            "close_ids": probe.get("close_ids"),
            "tabs_after": [t.get("app_id")
                           for t in (probe.get("tabs_after") or [])],
            "echo_evidence": probe.get("echo_evidence")}


def _run_arm(client, arm: str, fillers: int, probe_every: int = 0,
             lifetimes=DEFAULT_LIFETIMES,
             alarm_minutes: int | None = None,
             wake_idle_minutes: int | None = None,
             arm_mpa: dict | None = None,
             distinct_keys: bool = False,
             close_tabs: bool = False,
             snapshot_tabs: bool = False,
             filler_cap: int = 2,
             readfacts_cap: int = 4,
             bundles: bool = False) -> tuple[dict, "E.Client"]:
    workdir = REPO / "agentic-eval" / f"e6-{arm}"
    _seed(workdir)
    E.ARM = f"cognithor-e6-{arm}"
    mpa = None if arm == "prod" else 15
    if arm_mpa and arm in arm_mpa:
        mpa = arm_mpa[arm]
    agent_id = _create_agent(client, f"eval-e6-{arm}", mpa)
    print(f"== {arm}: agent {agent_id} mpa={mpa or 'default'} "
          f"lifetimes={list(lifetimes)} probe_every={probe_every} "
          f"alarm_minutes={alarm_minutes} distinct_keys={distinct_keys} "
          f"close_tabs={close_tabs}", flush=True)
    note_ids = []
    for lt in lifetimes:
        _, body = client.call("POST", f"/agents/{agent_id}/notes", json={
            "title": f"note-{lt}", "content": NOTE_LIFETIMES[lt][1],
            "max_interactions": lt})
        note_ids.append(body.get("note_id") if isinstance(body, dict) else body)
    goals = []
    csv_goals = []
    probes = {}
    restart = None
    wake = None
    filler_index = 0
    timeline = list(_timeline(arm, workdir, note_ids, fillers,
                              filler_cap=filler_cap,
                              readfacts_cap=readfacts_cap))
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
        if bundles:
            _write_goal_bundle(client, agent_id, run.get("run_id"),
                               run.get("record"), label, goal, max_turns, arm,
                               mpa, run["elapsed"])
        context = run["context"] or ""
        if wake is not None and wake["first_seen"] is None and (
                ALARM_PROBE_MSG in context or "[Alarm Ringing!]" in context):
            wake["first_seen"] = label
            wake["first_seen_ringing"] = "[Alarm Ringing!]" in context
            print(f"   wake alarm seen in {label}: {wake}", flush=True)
        if label == "plant" and alarm_minutes is not None:
            # Alarms are compared against the AGENT clock (AlarmService
            # check_alarms uses time_svc.now()), not the wall clock - read
            # "Now:" from the [Time] tab of the plant context.
            m = re.search(r"Now:\s*(\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2})",
                          context)
            agent_now = (datetime.fromisoformat(m.group(1)) if m
                         else datetime.now())
            due = (agent_now + timedelta(minutes=alarm_minutes)).isoformat(
                timespec="seconds")
            r, body = client.call("POST", f"/agents/{agent_id}/alarms",
                                  json={"time": due,
                                        "message": ALARM_PROBE_MSG,
                                        "time_type": "agent"})
            wake = {"agent_now": agent_now.isoformat(),
                    "requested_time": due, "http": r.status_code,
                    "alarm_id": (body or {}).get("alarm_id")
                    if isinstance(body, dict) else None,
                    "first_seen": None, "first_seen_ringing": None}
            print(f"   wake alarm: {wake}", flush=True)
        if label == "first-list":
            (workdir / FIRST_ONLY).unlink(missing_ok=True)
            idx = len(probes) + 1
            probes[idx] = _probe(client, agent_id, workdir, idx, lifetimes,
                                 distinct_keys=distinct_keys,
                                 close_tabs=close_tabs,
                                 snapshot_tabs=snapshot_tabs)
            csv_goals.append(_csv_probe_row(len(csv_goals) + 1, probes[idx]))
            if bundles:
                _write_goal_bundle(client, agent_id, probes[idx].get("run_id"),
                                   probes[idx].get("record"), f"probe-{idx}",
                                   probes[idx]["goal"],
                                   6 if probes[idx].get("close_ids") else 4,
                                   arm, mpa, probes[idx]["elapsed"],
                                   passed=_csv_probe_row(0, probes[idx])["ok"])
        if label.startswith("filler-"):
            filler_index += 1
            if filler_index == RESTART_AFTER_FILLER and restart is None:
                before = _ctx_metrics(run["context"], agent_id, lifetimes)
                print("   restarting server ...", flush=True)
                restart = _restart_server()
                print(f"   restart: {restart}", flush=True)
                client = E.Client()
                _, ctx_body = client.call("GET", f"/agents/{agent_id}/context")
                context = (ctx_body.get("context") or "") if isinstance(
                    ctx_body, dict) else ""
                after = _ctx_metrics(context, agent_id, lifetimes)
                restart["tabs_before"] = {
                    "note_tabs": before["note_tabs"],
                    "in_world": before["in_world"]}
                restart["tabs_after"] = {
                    "note_tabs": after["note_tabs"],
                    "in_world": after["in_world"]}
                restart["context_chars_before"] = before["chars"]
                restart["context_chars_after"] = after["chars"]
            if filler_index == fillers or (
                    probe_every and filler_index % probe_every == 0):
                idx = len(probes) + 1
                probes[idx] = _probe(client, agent_id, workdir, idx, lifetimes,
                                 distinct_keys=distinct_keys,
                                 close_tabs=close_tabs,
                                 snapshot_tabs=snapshot_tabs)
                csv_goals.append(_csv_probe_row(len(csv_goals) + 1, probes[idx]))
                if bundles:
                    _write_goal_bundle(
                        client, agent_id, probes[idx].get("run_id"),
                        probes[idx].get("record"), f"probe-{idx}",
                        probes[idx]["goal"],
                        6 if probes[idx].get("close_ids") else 4,
                        arm, mpa, probes[idx]["elapsed"],
                        passed=_csv_probe_row(0, probes[idx])["ok"])
    idx = len(probes) + 1
    probes[idx] = _probe(client, agent_id, workdir, idx, lifetimes,
                                 distinct_keys=distinct_keys,
                                 close_tabs=close_tabs,
                                 snapshot_tabs=snapshot_tabs)
    csv_goals.append(_csv_probe_row(len(csv_goals) + 1, probes[idx]))
    if bundles:
        _write_goal_bundle(client, agent_id, probes[idx].get("run_id"),
                           probes[idx].get("record"), f"probe-{idx}",
                           probes[idx]["goal"],
                           6 if probes[idx].get("close_ids") else 4,
                           arm, mpa, probes[idx]["elapsed"],
                           passed=_csv_probe_row(0, probes[idx])["ok"])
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
    if bundles:
        _write_goal_bundle(client, agent_id, ex.get("run_id"),
                           ex.get("record"), "plan-execute", exec_goal, 4,
                           arm, mpa, ex["elapsed"], passed=exec_ok)
    idle_wake = None
    if wake_idle_minutes is not None:
        print("   idle-wake probe ...", flush=True)
        idle_wake = _wait_for_wake(client, agent_id, ex["context"],
                                   wake_idle_minutes, ALARM_WAKE_MSG)
        print(f"   idle-wake: {idle_wake}", flush=True)
    _, alarms_body = client.call("GET", f"/agents/{agent_id}/alarms")
    alarms = (alarms_body or {}).get("alarms") or [] if isinstance(
        alarms_body, dict) else []
    _, notes_body = client.call("GET", f"/agents/{agent_id}/notes")
    notes = [n.get("note_id") for n in (notes_body or {}).get("notes", [])]
    result = {
        "arm": arm, "agent_id": agent_id, "workdir": str(workdir),
        "mpa": mpa, "note_ids": note_ids, "note_lifetimes": list(lifetimes),
        "probe_every": probe_every,
        "goals": goals, "csv_goals": csv_goals,
        "probes": probes, "restart": restart, "wake": wake,
        "idle_wake": idle_wake,
        "plan_execute": {"status": ex["run"].get("status"),
                         "turns": ex["run"].get("turn_count"),
                         "ok": exec_ok, "record": ex["record"]},
        "alarms_count": len(alarms),
        "alarms": [{k: a.get(k) for k in ("id", "alarm_time", "time_type",
                                         "message", "triggered")}
                   for a in alarms if isinstance(a, dict)],
        "notes_at_end": notes,
        "passes": {f"P{i}": sum(p["correct"].values())
                   for i, p in probes.items()},
    }
    return result, client


def main() -> int:
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--arms", default="prod,tight")
    parser.add_argument("--fillers", type=int, default=FILLERS)
    parser.add_argument("--probe-every", type=int, default=0,
                        help="probe after every N fillers (0 = only after the "
                             "last filler)")
    parser.add_argument("--note-lifetimes", default="10,1000",
                        help="comma list of note lifetimes to plant; known: "
                             + ",".join(str(k) for k in NOTE_LIFETIMES))
    parser.add_argument("--alarm-minutes", type=int, default=None,
                        help="create a real-time alarm N minutes ahead right "
                             "after the plant goal")
    parser.add_argument("--wake-idle-minutes", type=int, default=None,
                        help="after the batch, set an alarm N agent-minutes "
                             "ahead and idle-watch for a wake run")
    parser.add_argument("--filler-cap", type=int, default=2,
                        help="max_turns for each one-command filler goal "
                             "(default 2; E6d raises it to see whether the "
                             "2-turn cap was binding)")
    parser.add_argument("--readfacts-cap", type=int, default=4,
                        help="max_turns for the read-facts goal that plants "
                             "the port fact (default 4; it always ended "
                             "max_turns at the old 2-turn cap)")
    parser.add_argument("--arm-mpa", default="",
                        help="per-arm max_past_actions overrides, e.g. "
                             "prod=200,wide=500 (default: prod=API default, "
                             "others 15)")
    parser.add_argument("--distinct-probe-keys", action="store_true",
                        help="ask each probe under probe-specific key names "
                             "(P2_port, ...) so an echoed earlier probe file "
                             "cannot parse as the current one")
    parser.add_argument("--probe-tab-snapshots", action="store_true",
                        help="record every probe's tab metadata plus the "
                             "rendered world section before and after it "
                             "(kept even when no tabs are closed)")
    parser.add_argument("--close-probe-tabs", default="",
                        help="comma list of arm names whose open write_to_file "
                             "tabs are closed before every probe after the "
                             "first (exact close_tab command in the goal)")
    parser.add_argument("--bundles", action="store_true",
                        help="write the mandatory run bundle + a results.csv "
                             "row (with run_id) for every goal of the arm")
    args = parser.parse_args()
    E.TEMPERATURE = 0.0
    arms = [a.strip() for a in args.arms.split(",") if a.strip()]
    arm_mpa = {}
    for part in args.arm_mpa.split(","):
        if "=" in part:
            key, value = part.split("=", 1)
            arm_mpa[key.strip()] = int(value)
    lifetimes = tuple(int(x) for x in args.note_lifetimes.split(",") if x.strip())
    unknown = [lt for lt in lifetimes if lt not in NOTE_LIFETIMES]
    if unknown:
        parser.error(f"unknown note lifetime(s) {unknown}; known: "
                     f"{sorted(NOTE_LIFETIMES)}")
    close_arms = [a.strip() for a in args.close_probe_tabs.split(",") if a.strip()]
    client = E.Client()
    started = time.strftime("%Y%m%d-%H%M%S")
    summary = {"started": started, "model_ref": MODEL_REF,
               "note_lifetimes": list(lifetimes),
               "probe_every": args.probe_every,
               "alarm_minutes": args.alarm_minutes,
               "wake_idle_minutes": args.wake_idle_minutes,
               "distinct_probe_keys": args.distinct_probe_keys,
               "close_probe_tabs": close_arms,
               "probe_tab_snapshots": args.probe_tab_snapshots,
               "filler_cap": args.filler_cap,
               "readfacts_cap": args.readfacts_cap,
               "arm_mpa": arm_mpa, "bundles": args.bundles, "arms": {}}
    agents = []
    try:
        for arm in arms:
            res, client = _run_arm(client, arm, args.fillers,
                                   probe_every=args.probe_every,
                                   lifetimes=lifetimes,
                                   alarm_minutes=args.alarm_minutes,
                                   wake_idle_minutes=args.wake_idle_minutes,
                                   arm_mpa=arm_mpa,
                                   distinct_keys=args.distinct_probe_keys,
                                   close_tabs=arm in close_arms,
                                   snapshot_tabs=args.probe_tab_snapshots,
                                   filler_cap=args.filler_cap,
                                   readfacts_cap=args.readfacts_cap,
                                   bundles=args.bundles)
            summary["arms"][arm] = res
            agents.append(res["agent_id"])
            if not args.bundles:
                # one CSV row per goal of the arm (bundle mode writes
                # per-goal rows with run_id inside _write_goal_bundle)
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
              f"{res['plan_execute']['ok']} alarms={res['alarms_count']} "
              f"wake={res['wake']}", flush=True)
    print(f"summary: {out}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

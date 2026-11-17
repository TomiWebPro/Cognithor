#!/usr/bin/env python3
"""Scripted human-simulation session for direct agent observation.

Usage: python3 tests/sim_observe.py
Boots the full stack on temp DBs, replays exactly what a human would type
into `python main.py -s`, and prints everything the agent would see.
Exit code is 0 unless something raised — there are no assertions here.
Reading the output below IS the test (see agent.md Testing rules).
"""

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from app_check import check_manifest, dispatch, install_app, make_services, stop_services


def show(title, text, max_lines=12):
    print(f"\n### {title}")
    lines = str(text).splitlines()
    for line in lines[:max_lines]:
        print(f"  {line}")
    if len(lines) > max_lines:
        print(f"  ... ({len(lines) - max_lines} more lines)")


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="cognithor_observe_"))
    work = tmp / "work"
    work.mkdir()
    (work / "a.txt").write_text("alpha")
    (work / "b.md").write_text("beta")
    (work / "sub").mkdir()

    # local HTTP server for deterministic fetch_url observation (offline)
    import http.server
    import threading

    class _Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            body = b"hello from local fetch"
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, fmt, *args):  # quiet
            return

    httpd = http.server.HTTPServer(("127.0.0.1", 0), _Handler)
    port = httpd.server_address[1]
    t_http = threading.Thread(target=httpd.handle_request, daemon=True)
    t_http.start()
    local_url = f"http://127.0.0.1:{port}/hello"

    services, agent_id = make_services(tmp)
    try:
        for app_id in ("list_directory", "read_from_file", "write_to_file", "terminal", "file_watch", "edit_file", "fetch_url", "memory_search", "cron_job"):
            bad = check_manifest(app_id)
            print(f"manifest {app_id}: {'OK' if not bad else bad}")
            install_app(services, agent_id, app_id)

        # 1. what the human/agent sees at session start
        ctx = next(r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                   if r.get("type") == "context")
        show("session start — context window (per-tab heads)", ctx, 40)

        # 2. catalog
        apps = next(r["data"] for r in dispatch(services, agent_id, {"command": "apps"})
                    if r.get("command") == "apps")
        print(f"\n### catalog: {sorted(a['app_id'] for a in apps)}")

        # 3. open + execute list_directory
        opened = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "open", "app_id": "list_directory", "params": {"path": str(work)}})
            if r.get("command") == "open")
        print(f"\n### open list_directory -> {opened['status']} tab={opened['tab_id']}")
        executed = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "list_directory", "action": {"path": str(work)}})
            if r.get("command") == "execute")
        print(f"### execute -> success={executed['success']} "
              f"entries={[e['name'] for e in executed['entries']]}")

        # 4. write -> read roundtrip
        target = work / "out.txt"
        w = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "write_to_file",
             "action": {"filePath": str(target), "content": "written by agent"}})
            if r.get("command") == "execute")
        r = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "read_from_file",
             "action": {"filePath": str(target)}})
            if r.get("command") == "execute")
        print(f"### write->read roundtrip: wrote={w['success']} read_back={r.get('content')!r}")

        # 5. terminal
        t = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "terminal",
             "action": {"command": "echo hello", "timeout": 5000}})
            if r.get("command") == "execute")
        print(f"### terminal echo: exit={t['exit_code']} stdout={t['stdout'].strip()!r}")

        # 5b. file_watch: snapshot, mutate, detect changes
        fw1 = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "file_watch",
             "action": {"path": str(work)}})
            if r.get("command") == "execute")
        print(f"### file_watch baseline: success={fw1['success']} entries={fw1.get('entry_count')} compared={fw1.get('compared')}")
        (work / "c_new.txt").write_text("gamma")
        (work / "a.txt").write_text("alpha changed")
        fw2 = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "file_watch",
             "action": {"path": str(work), "previous_snapshot": fw1.get("snapshot")}})
            if r.get("command") == "execute")
        print(f"### file_watch diff: has_changes={fw2.get('has_changes')} changes={fw2.get('changes')}")

        # 5c. edit_file: targeted replacement in-place
        edit_target = work / "edit_me.txt"
        edit_target.write_text("one two two three")
        ef_open = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "open", "app_id": "edit_file"})
            if r.get("command") == "open")
        ef_exec = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "edit_file",
             "action": {"filePath": str(edit_target), "oldString": "two", "newString": "TWO", "replaceAll": True}})
            if r.get("command") == "execute")
        print(f"### edit_file: open={ef_open['status']} success={ef_exec.get('success')} "
              f"replacements={ef_exec.get('replacements')} content={edit_target.read_text()!r}")
        ef_ctx = next(r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                      if r.get("type") == "context")
        show("edit_file tab in context", "\n".join(
            line for line in ef_ctx.splitlines()
            if "edit_file" in line.lower() or "replacement" in line.lower() or "edit_me" in line.lower()
        ) or "(no edit_file lines found)", 12)

        # 5d. fetch_url: deterministic local HTTP fetch
        fu_open = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "open", "app_id": "fetch_url", "params": {"url": local_url}})
            if r.get("command") == "open")
        fu_exec = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "fetch_url",
             "action": {"url": local_url, "timeout_seconds": 5, "max_bytes": 1024}})
            if r.get("command") == "execute")
        print(f"### fetch_url: open={fu_open['status']} success={fu_exec.get('success')} "
              f"status={fu_exec.get('status')} ok={fu_exec.get('ok')} body={fu_exec.get('body')!r}")
        fu_ctx = next(r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                      if r.get("type") == "context")
        show("fetch_url tab in context", "\n".join(
            line for line in fu_ctx.splitlines()
            if "fetch_url" in line.lower() or "http://127.0.0.1" in line or "hello from local fetch" in line
        ) or "(no fetch_url lines found)", 20)

        # 5e. memory_search: seed a note + diary entry, then FTS across tiers
        dispatch(services, agent_id, {"command": "create_note", "title": "project plan",
                                      "content": "the launch checklist has a zebra milestone"})
        dispatch(services, agent_id, {"command": "write_diary", "content": "shipped zebra release today"})
        ms_open = next(r["data"] for r in dispatch(
            services, agent_id, {"command": "open", "app_id": "memory_search",
                                 "tab_label": "Zebra search"})
            if r.get("command") == "open")
        ms_exec = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "memory_search", "tab_label": "Zebra search",
             "action": {"query": "zebra"}})
            if r.get("command") == "execute")
        print(f"### memory_search: open={ms_open['status']} success={ms_exec.get('success')} "
              f"matches={ms_exec.get('match_count')} tiers={ms_exec.get('tiers')} "
              f"sample={[m['tier'] for m in ms_exec.get('matches', [])]}")
        ms_ctx = next(r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                      if r.get("type") == "context")
        show("memory_search tab in context", "\n".join(
            line for line in ms_ctx.splitlines()
            if "memory_search" in line.lower() or "zebra" in line.lower() or "matches:" in line.lower()
            or "notes]" in line or "diary]" in line
        ) or "(no memory_search lines found)", 20)

        # 5f. cron_job: create a 1s recurring job, let it fire, check + read context
        cj_open = next(r["data"] for r in dispatch(
            services, agent_id, {"command": "open", "app_id": "cron_job",
                                 "tab_label": "Jobs"})
            if r.get("command") == "open")
        cj_create = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "cron_job", "tab_label": "Jobs",
             "action": {"action": "create", "name": "heartbeat",
                        "message": "cron tick fired", "interval": "1s"}})
            if r.get("command") == "execute")
        import time as _time
        _time.sleep(1.2)  # agent clock advances in real time at ratio 1 by default
        cj_check = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "cron_job", "tab_label": "Jobs",
             "action": {"action": "check"}})
            if r.get("command") == "execute")
        print(f"### cron_job: open={cj_open['status']} created={cj_create.get('success')} "
              f"job={cj_create.get('job', {}).get('id')} fired={cj_check.get('fired_count')} "
              f"next_in={cj_check.get('next_run_in_seconds')} "
              f"wait_hint={cj_check.get('_wait_seconds')}")
        cj_ctx = next(r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                      if r.get("type") == "context")
        show("cron_job tab in context", "\n".join(
            line for line in cj_ctx.splitlines()
            if "cron_job" in line.lower() or "heartbeat" in line.lower()
            or "fired:" in line.lower() or "cron tick" in line.lower()
        ) or "(no cron_job lines found)", 20)
        # cancel the job so the observation leaves no recurring state behind
        dispatch(services, agent_id, {"command": "execute", "app_id": "cron_job",
                                      "action": {"action": "cancel",
                                                 "job_id": cj_create.get("job", {}).get("id", "")}})

        # 6. tabs + close
        tabs = next(r["data"] for r in dispatch(services, agent_id, {"command": "tabs"})
                    if r.get("command") == "tabs")
        print(f"### open tabs: {[(x['tab_id'], x['app_id']) for x in tabs]}")
        closed = next(r["data"] for r in dispatch(
            services, agent_id, {"command": "close", "tab_id": opened["tab_id"]})
            if r.get("command") == "close")
        print(f"### close tab -> {closed['status']}")

        # 7. human fallibility: garbage + unknown command must answer, not crash/silence
        g = dispatch(services, agent_id, "just thinking out loud")
        print(f"### garbage input -> {[k for k in g[0].keys()]}")
        u = dispatch(services, agent_id, {"command": "frobnicate"})
        print(f"### unknown command -> {u}")

        print("\nOBSERVE SESSION COMPLETE — read the above as the agent would.")
        return 0
    finally:
        try:
            httpd.server_close()
        except Exception:
            pass
        stop_services(services)


if __name__ == "__main__":
    sys.exit(main())

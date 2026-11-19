#!/usr/bin/env python3
"""Scripted human-simulation session for direct agent observation.

Usage: python3 tests/sim_observe.py
Boots the full stack on temp DBs, replays exactly what a human would type
into `python -m cli_service.server -s`, and prints everything the agent would see.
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

    # local git repo for deterministic git-app observation (offline)
    import subprocess as _subprocess

    def _git(*args):
        return _subprocess.run(
            ["git", "-C", str(work)] + list(args),
            capture_output=True, text=True,
        )

    _git("init", "-q")
    _git("config", "user.email", "observer@example.invalid")
    _git("config", "user.name", "Observer")
    (work / "tracked.txt").write_text("v1\n")
    _git("add", "tracked.txt")
    _git("commit", "-q", "-m", "initial")

    # local HTTP server for deterministic fetch_url observation (offline)
    import http.server
    import threading

    received_posts = []

    class _Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            body = b"hello from local fetch"
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):  # noqa: N802 - deterministic local webhook for notify
            length = int(self.headers.get("Content-Length", "0"))
            payload = self.rfile.read(length)
            received_posts.append(payload.decode("utf-8", errors="replace"))
            body = b'{"ok":true}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, fmt, *args):  # quiet
            return

    httpd = http.server.HTTPServer(("127.0.0.1", 0), _Handler)
    port = httpd.server_address[1]
    t_http = threading.Thread(target=httpd.serve_forever, daemon=True)
    t_http.start()
    local_url = f"http://127.0.0.1:{port}/hello"

    services, agent_id = make_services(tmp)
    try:
        for app_id in ("list_directory", "read_from_file", "write_to_file", "terminal", "file_watch", "edit_file", "patch_apply", "fetch_url", "git", "python_sandbox", "text_diff", "code_grep", "code_outline", "test_report", "lint_report", "diff_review", "call_site_audit", "api_diff", "test_coverage_map", "dep_guard", "change_impact", "scope_guard", "test_scaffold", "traceback_explain", "secret_scan", "commit_message", "source_notebook", "memory_search", "cron_job", "reminder", "notify", "stage_digest", "edit_plan", "dead_symbol_scan", "error_path_audit", "test_selector", "bug_repro", "assertion_audit", "patch_sketch", "flaky_detector", "change_scorecard", "regression_proof", "dup_code_scan", "sast_scan", "complexity_audit", "dependency_audit", "repo_map", "failure_cluster", "change_brief", "run_report", "goal_decompose", "agent_mail", "agent_chat", "task_board", "run_log", "run_budget"):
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

        # 3b. labeled-tab open -> execute -> read regression (issue #097).
        # App results that embed a self-referential _update_tabs payload used to
        # abort the turn in json.dumps; observe that the tab now updates cleanly.
        ld_label_open = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "open", "app_id": "list_directory", "tab_label": "Labeled",
             "params": {"path": str(work)}})
            if r.get("command") == "open")
        ld_label_exec = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "list_directory", "tab_label": "Labeled",
             "action": {"path": str(work)}})
            if r.get("command") == "execute")
        ld_label_ctx = next(r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                            if r.get("type") == "context")
        print(f"### list_directory labeled-tab execute: open={ld_label_open['status']} "
              f"success={ld_label_exec.get('success')} entries={len(ld_label_exec.get('entries', []))} "
              f"tab_in_context={'Labeled' in ld_label_ctx and 'list_directory' in ld_label_ctx}")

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

        # 5e2. issue #048: the persistent [Diary] tab must stay compact while
        # today's append-only entry grows. Append a large body, then READ the
        # [Diary] tab in context and confirm list_diary still holds full text.
        _i48_body = "\n".join(
            f"line {i:03d}: " + "x" * 60 for i in range(1, 70)
        )
        dispatch(services, agent_id, {"command": "write_diary", "content": _i48_body})
        _i48_ctx = next(r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                        if r.get("type") == "context")
        _i48_block = "\n".join(
            ln for ln in _i48_ctx.splitlines()
            if "[Diary]" in ln or "Entry:" in ln or "earlier entry truncated" in ln
            or "chars total" in ln or "line 0" in ln or "full content via" in ln
        )
        show("#048 [Diary] tab (compact tail + totals)",
             _i48_block or "(no [Diary] lines found)", 24)
        _i48_list = next(r["data"] for r in dispatch(services, agent_id, {"command": "list_diary"})
                         if r.get("command") == "list_diary")
        _i48_full = max((e.get("content", "") for e in _i48_list.get("entries", [])),
                        key=len, default="")
        print(f"### #048 list_diary retains full entry: chars={len(_i48_full)} "
              f"has_first_line={'line 001:' in _i48_full} has_last_line={'line 069:' in _i48_full} "
              f"diary_tab_lines={len(_i48_block.splitlines())}")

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
        # 5e. git: working-dir-scoped status/log, then a confirmed commit
        g_open = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "open", "app_id": "git", "tab_label": "Repo",
             "params": {"working_dir": str(work)}})
            if r.get("command") == "open")
        g_status = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "git", "tab_label": "Repo",
             "action": {"operation": "status", "working_dir": str(work)}})
            if r.get("command") == "execute")
        print(f"### git status: open={g_open['status']} success={g_status.get('success')} "
              f"exit={g_status.get('exit_code')} stdout={g_status.get('stdout','').strip()!r}")
        g_log = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "git",
             "action": {"operation": "log", "working_dir": str(work), "limit": 3}})
            if r.get("command") == "execute")
        print(f"### git log: success={g_log.get('success')} lines={g_log.get('stdout_lines')} "
              f"stdout={g_log.get('stdout','').strip()!r}")
        (work / "agent_note.txt").write_text("written by agent\n")
        g_commit = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "git", "tab_label": "Repo",
             "action": {"operation": "commit", "working_dir": str(work),
                        "paths": "agent_note.txt", "message": "add agent note", "confirm": True}})
            if r.get("command") == "execute")
        print(f"### git commit: success={g_commit.get('success')} exit={g_commit.get('exit_code')} "
              f"stdout={g_commit.get('stdout','').strip()!r}")
        g_ctx = next(r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                     if r.get("type") == "context")
        show("git tab in context", "\n".join(
            line for line in g_ctx.splitlines()
            if "[git]" in line or "Working dir" in line or "add agent note" in line.lower()
            or "Repo" in line
        ) or "(no git lines found)", 16)

        # 5f. python_sandbox: restricted exec with confirm gate + output cap
        ps_open = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "open", "app_id": "python_sandbox", "tab_label": "Calc",
             "params": {"code": "print(sum(range(10)))"}})
            if r.get("command") == "open")
        ps_denied = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "python_sandbox",
             "action": {"code": "print(1+1)"}})
            if r.get("command") == "execute")
        ps_exec = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "python_sandbox", "tab_label": "Calc",
             "action": {"code": "print(sum(range(10)))", "confirm": True}})
            if r.get("command") == "execute")
        ps_blocked = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "python_sandbox",
             "action": {"code": "import os; print(os.getcwd())", "confirm": True}})
            if r.get("command") == "execute")
        print(f"### python_sandbox: open={ps_open['status']} no_confirm={ps_denied.get('success')} "
              f"success={ps_exec.get('success')} stdout={ps_exec.get('stdout','').strip()!r} "
              f"timeout={ps_exec.get('timeout_ms')}")
        print(f"### python_sandbox blocked import: success={ps_blocked.get('success')} "
              f"stdout={ps_blocked.get('stdout','').strip()!r}")
        ps_ctx = next(r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                      if r.get("type") == "context")
        show("python_sandbox tab in context", "\n".join(
            line for line in ps_ctx.splitlines()
            if "[python_sandbox]" in line or "sum(range" in line or "Exit code" in line
            or "Calc" in line
        ) or "(no python_sandbox lines found)", 16)

        # 5g. text_diff: unified diff of two inline texts, unchanged case, file paths, path guard, truncation
        td_open = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "open", "app_id": "text_diff", "tab_label": "Verify",
             "params": {"a_label": "v1", "b_label": "v2"}})
            if r.get("command") == "open")
        td_exec = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "text_diff", "tab_label": "Verify",
             "action": {"a": "hello\nworld\n", "b": "hello\nthere\n", "a_label": "v1", "b_label": "v2"}})
            if r.get("command") == "execute")
        print(f"### text_diff inline: open={td_open['status']} success={td_exec.get('success')} "
              f"changed={td_exec.get('changed')} +{td_exec.get('lines_added')}/-{td_exec.get('lines_removed')} "
              f"hunks={td_exec.get('hunk_count')} diff={td_exec.get('diff','').strip()!r}")
        td_same = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "text_diff",
             "action": {"a": "same\n", "b": "same\n"}})
            if r.get("command") == "execute")
        print(f"### text_diff unchanged: success={td_same.get('success')} changed={td_same.get('changed')} "
              f"+{td_same.get('lines_added')}/-{td_same.get('lines_removed')}")
        (work / "old.txt").write_text("alpha\nbeta\n")
        (work / "new.txt").write_text("alpha\nBETA\n")
        td_files = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "text_diff",
             "action": {"a_path": str(work / "old.txt"), "b_path": str(work / "new.txt")}})
            if r.get("command") == "execute")
        print(f"### text_diff files: success={td_files.get('success')} changed={td_files.get('changed')} "
              f"+{td_files.get('lines_added')}/-{td_files.get('lines_removed')} diff={td_files.get('diff','').strip()!r}")
        td_outside = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "text_diff",
             "action": {"a_path": "/etc/passwd", "b": "x"}})
            if r.get("command") == "execute")
        print(f"### text_diff outside path: success={td_outside.get('success')} error={td_outside.get('error')!r}")
        td_big = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "text_diff",
             "action": {"a": "", "b": "x\n" * 500, "max_lines": 8}})
            if r.get("command") == "execute")
        print(f"### text_diff truncation: success={td_big.get('success')} truncated={td_big.get('truncated')} "
              f"diff_lines={td_big.get('diff_lines')}")
        td_ctx = next(r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                      if r.get("type") == "context")
        show("text_diff tab in context", "\n".join(
            line for line in td_ctx.splitlines()
            if "[text_diff]" in line or "-world" in line or "+there" in line
            or "Verify" in line or "Changed:" in line
        ) or "(no text_diff lines found)", 16)

        # 5g2. code_grep: bounded literal/regex content search, path guard, caps
        (work / "grep_a.py").write_text(
            "# TODO: fix this\n"
            "from core import AppHandler  # AppHandler marker\n"
            "def get_foo_interface():\n"
            "    return 'AppHandler'\n"
        )
        (work / "grep_b.txt").write_text("TODO only in a txt file\n")
        cg_open = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "open", "app_id": "code_grep", "tab_label": "Find",
             "params": {"query": "TODO"}})
            if r.get("command") == "open")
        cg_literal = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "code_grep", "tab_label": "Find",
             "action": {"query": "AppHandler", "file_glob": "*.py", "path": str(work)}})
            if r.get("command") == "execute")
        print(f"### code_grep literal: open={cg_open['status']} success={cg_literal.get('success')} "
              f"matches={cg_literal.get('match_count')} files={cg_literal.get('files_scanned')} "
              f"sample={[m['path'] + ':' + str(m['line']) for m in cg_literal.get('matches', [])][:3]}")
        cg_regex = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "code_grep",
             "action": {"query": "get_.*_interface", "regex": True, "path": str(work),
                        "file_glob": "*.py"}})
            if r.get("command") == "execute")
        print(f"### code_grep regex: success={cg_regex.get('success')} "
              f"matches={cg_regex.get('match_count')} "
              f"sample={[m['text'] for m in cg_regex.get('matches', [])][:2]}")
        cg_badre = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "code_grep",
             "action": {"query": "[", "regex": True, "path": str(work)}})
            if r.get("command") == "execute")
        print(f"### code_grep bad regex: success={cg_badre.get('success')} error={cg_badre.get('error')!r}")
        cg_outside = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "code_grep",
             "action": {"query": "root", "path": "/etc"}})
            if r.get("command") == "execute")
        print(f"### code_grep outside path: success={cg_outside.get('success')} error={cg_outside.get('error')!r}")
        cg_capped = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "code_grep",
             "action": {"query": "TODO", "path": str(work), "max_files": 1, "max_matches": 1}})
            if r.get("command") == "execute")
        print(f"### code_grep caps: success={cg_capped.get('success')} "
              f"truncated={cg_capped.get('truncated')} files={cg_capped.get('files_scanned')} "
              f"matches={cg_capped.get('match_count')}")
        cg_ctx = next(r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                      if r.get("type") == "context")
        show("code_grep tab in context", "\n".join(
            line for line in cg_ctx.splitlines()
            if "[code_grep]" in line or "AppHandler" in line or "Matches:" in line
            or "Find" in line
        ) or "(no code_grep lines found)", 16)

        # 5g3. code_outline: bounded read-only AST symbol outline + imports/reverse
        # index (path-guarded, stdlib-only, no execution), then READ context.
        _co_root = Path(__file__).resolve().parent.parent
        _co_py = str(_co_root / "apps" / "workflow" / "handler.py")
        _co_open = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "open", "app_id": "code_outline", "tab_label": "Map",
             "params": {"mode": "outline", "path": _co_py}})
            if r.get("command") == "open")
        _co_ctx0 = next(r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                        if r.get("type") == "context")
        show("code_outline tab (not executed)", "\n".join(
            line for line in _co_ctx0.splitlines()
            if "[code_outline]" in line or "Not executed yet" in line
        ) or "(no code_outline lines found)", 6)
        _co_outline = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "code_outline", "tab_label": "Map",
             "action": {"mode": "outline", "path": _co_py}})
            if r.get("command") == "execute")
        print(f"### code_outline outline: open={_co_open['status']} success={_co_outline.get('success')} "
              f"symbols={len(_co_outline.get('symbols', []))} truncated={_co_outline.get('truncated')} "
              f"sample={[s['name'] for s in _co_outline.get('symbols', [])][:3]}")
        _co_imports = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "code_outline",
             "action": {"mode": "imports", "path": _co_py}})
            if r.get("command") == "execute")
        print(f"### code_outline imports: success={_co_imports.get('success')} "
              f"imports={len(_co_imports.get('imports', []))} "
              f"sample={[i['module'] for i in _co_imports.get('imports', [])][:5]}")
        _co_importers = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "code_outline",
             "action": {"mode": "importers", "path": str(_co_root / "apps"),
                        "target": "AppHandler", "max_files": 40}})
            if r.get("command") == "execute")
        print(f"### code_outline importers: success={_co_importers.get('success')} "
              f"importers={len(_co_importers.get('importers', []))} "
              f"files={_co_importers.get('files_scanned')} "
              f"sample={[i['file'] for i in _co_importers.get('importers', [])][:3]}")
        _co_capped = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "code_outline",
             "action": {"mode": "outline", "path": _co_py, "max_symbols": 2}})
            if r.get("command") == "execute")
        print(f"### code_outline caps: success={_co_capped.get('success')} "
              f"symbols={len(_co_capped.get('symbols', []))} truncated={_co_capped.get('truncated')}")
        _co_outside = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "code_outline",
             "action": {"mode": "outline", "path": "/etc/passwd"}})
            if r.get("command") == "execute")
        print(f"### code_outline outside path: success={_co_outside.get('success')} "
              f"error={_co_outside.get('error')!r}")
        _co_ctx = next(r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                       if r.get("type") == "context")
        show("code_outline tab in context", "\n".join(
            line for line in _co_ctx.splitlines()
            if "[code_outline]" in line or "Map" in line or "Symbols:" in line
        ) or "(no code_outline lines found)", 16)

        # 5g4. test_report: read-only test-log parser -> counts + capped failing
        # rows + ok flag (explicit text or path-guarded file), then READ context.
        _tr_open = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "open", "app_id": "test_report", "tab_label": "Report",
             "params": {}})
            if r.get("command") == "open")
        _tr_ctx0 = next(r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                        if r.get("type") == "context")
        show("test_report tab (not executed)", "\n".join(
            line for line in _tr_ctx0.splitlines()
            if "[test_report]" in line or "Not executed yet" in line
        ) or "(no test_report lines found)", 6)
        _tr_log = (
            "=== short test summary info ===\n"
            "FAILED tests/test_x.py::test_a - AssertionError: 1 != 2\n"
            "    assert 1 == 2\n"
            "    details here\n"
            "2 passed, 1 failed in 0.3s\n"
        )
        _tr_fail = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "test_report", "tab_label": "Report",
             "action": {"text": _tr_log}})
            if r.get("command") == "execute")
        print(f"### test_report failing: open={_tr_open['status']} success={_tr_fail.get('success')} "
              f"passed={_tr_fail.get('passed')} failed={_tr_fail.get('failed')} "
              f"ok={_tr_fail.get('ok')} failures={len(_tr_fail.get('failures', []))} "
              f"summary={_tr_fail.get('summary')!r} "
              f"row0={_tr_fail.get('failures', [{}])[0] if _tr_fail.get('failures') else None}")
        _tr_green = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "test_report",
             "action": {"text": "3 passed in 0.1s"}})
            if r.get("command") == "execute")
        print(f"### test_report green: success={_tr_green.get('success')} "
              f"passed={_tr_green.get('passed')} failed={_tr_green.get('failed')} "
              f"ok={_tr_green.get('ok')}")
        _tr_logfile = work / "pytest.log"
        _tr_logfile.write_text(_tr_log)
        _tr_file = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "test_report",
             "action": {"path": str(_tr_logfile)}})
            if r.get("command") == "execute")
        print(f"### test_report file: success={_tr_file.get('success')} "
              f"failed={_tr_file.get('failed')} ok={_tr_file.get('ok')}")
        _tr_outside = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "test_report",
             "action": {"path": "/etc/passwd"}})
            if r.get("command") == "execute")
        print(f"### test_report outside path: success={_tr_outside.get('success')} "
              f"error={_tr_outside.get('error')!r}")
        _tr_none = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "test_report", "action": {}})
            if r.get("command") == "execute")
        print(f"### test_report no input: success={_tr_none.get('success')} "
              f"error={_tr_none.get('error')!r}")
        _tr_junk = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "test_report",
             "action": {"text": "nothing to see here"}})
            if r.get("command") == "execute")
        print(f"### test_report junk: success={_tr_junk.get('success')} "
              f"error={_tr_junk.get('error')!r}")
        _tr_cap = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "test_report",
             "action": {"text": ("FAILED a - x\nFAILED b - y\nFAILED c - z\n1 passed\n"),
                        "max_failures": 1}})
            if r.get("command") == "execute")
        print(f"### test_report caps: success={_tr_cap.get('success')} "
              f"failures={len(_tr_cap.get('failures', []))} truncated={_tr_cap.get('truncated')}")
        _tr_ctx = next(r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                       if r.get("type") == "context")
        show("test_report tab in context", "\n".join(
            line for line in _tr_ctx.splitlines()
            if "[test_report]" in line or "Report" in line or "passed=" in line
            or "test_a" in line
        ) or "(no test_report lines found)", 16)

        # 5g4b. lint_report: read-only linter log parser -> normalized findings,
        # severity counts, ok flag, focus hint (explicit text or path-guarded file).
        _lr_open = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "open", "app_id": "lint_report", "tab_label": "Lint",
             "params": {}})
            if r.get("command") == "open")
        _lr_ctx0 = next(r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                        if r.get("type") == "context")
        show("lint_report tab (not executed)", "\n".join(
            line for line in _lr_ctx0.splitlines()
            if "[lint_report]" in line or "Not executed yet" in line
        ) or "(no lint_report lines found)", 6)
        _lr_ruff = (
            "a.py:3:1: F401 unused import os\n"
            "a.py:9:5: E501 line too long\n"
            "b.py:2:1: W291 trailing whitespace"
        )
        _lr_fail = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "lint_report", "tab_label": "Lint",
             "action": {"text": _lr_ruff}})
            if r.get("command") == "execute")
        print(f"### lint_report ruff: open={_lr_open['status']} success={_lr_fail.get('success')} "
              f"ok={_lr_fail.get('ok')} total={_lr_fail.get('total')} "
              f"format={_lr_fail.get('format_used')} by_sev={_lr_fail.get('by_severity')} "
              f"files={_lr_fail.get('files')} row0={_lr_fail.get('findings', [{}])[0] if _lr_fail.get('findings') else None} "
              f"hint={_lr_fail.get('top_hint')!r}")
        _lr_mypy = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "lint_report",
             "action": {"text": "c.py:4: error: Incompatible types  [assignment]"}})
            if r.get("command") == "execute")
        print(f"### lint_report mypy: success={_lr_mypy.get('success')} "
              f"format={_lr_mypy.get('format_used')} row0={_lr_mypy.get('findings', [{}])[0] if _lr_mypy.get('findings') else None}")
        _lr_pylint = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "lint_report",
             "action": {"text": "d.py:7:12: WARNING: Unused argument (unused-argument)"}})
            if r.get("command") == "execute")
        print(f"### lint_report pylint: success={_lr_pylint.get('success')} "
              f"format={_lr_pylint.get('format_used')} "
              f"row0={_lr_pylint.get('findings', [{}])[0] if _lr_pylint.get('findings') else None}")
        _lr_logfile = work / "lint.log"
        _lr_logfile.write_text(_lr_ruff)
        _lr_file = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "lint_report",
             "action": {"path": str(_lr_logfile)}})
            if r.get("command") == "execute")
        print(f"### lint_report file: success={_lr_file.get('success')} "
              f"source={_lr_file.get('source')} total={_lr_file.get('total')} ok={_lr_file.get('ok')}")
        _lr_outside = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "lint_report",
             "action": {"path": "/etc/passwd"}})
            if r.get("command") == "execute")
        print(f"### lint_report outside path: success={_lr_outside.get('success')} "
              f"error={_lr_outside.get('error')!r}")
        _lr_failon = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "lint_report",
             "action": {"text": "b.py:2:1: W291 trailing whitespace", "fail_on": ["warning"]}})
            if r.get("command") == "execute")
        print(f"### lint_report fail_on=warning: ok={_lr_failon.get('ok')}")
        _lr_none = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "lint_report", "action": {}})
            if r.get("command") == "execute")
        print(f"### lint_report no input: success={_lr_none.get('success')} "
              f"error={_lr_none.get('error')!r}")
        _lr_junk = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "lint_report",
             "action": {"text": "garbage with no findings"}})
            if r.get("command") == "execute")
        print(f"### lint_report junk: success={_lr_junk.get('success')} "
              f"total={_lr_junk.get('total')} ok={_lr_junk.get('ok')}")
        _lr_cap = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "lint_report", "tab_label": "Lint",
             "action": {"text": _lr_ruff, "max_findings": 1}})
            if r.get("command") == "execute")
        print(f"### lint_report caps: success={_lr_cap.get('success')} "
              f"findings={len(_lr_cap.get('findings', []))} truncated={_lr_cap.get('truncated')}")
        _lr_ctx = next(r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                       if r.get("type") == "context")
        show("lint_report tab in context", "\n".join(
            line for line in _lr_ctx.splitlines()
            if "[lint_report]" in line or "Lint" in line or "findings=" in line
            or "a.py" in line
        ) or "(no lint_report lines found)", 16)
        dispatch(services, agent_id,
                 {"command": "execute", "app_id": "lint_report", "tab_label": "Lint",
                  "action": {"op": "clear"}})
        _lr_clear_ctx = next(r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                             if r.get("type") == "context")
        show("lint_report tab after clear", "\n".join(
            line for line in _lr_clear_ctx.splitlines()
            if "[lint_report]" in line or "cleared" in line or "no findings" in line
        ) or "(no lint_report lines found)", 16)

        # 5g4b. diff_review: read-only heuristic pre-commit diff reviewer ->
        # added-line findings + ready flag + focus hint, then READ context.
        _dr_open = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "open", "app_id": "diff_review", "tab_label": "Review",
             "params": {}})
            if r.get("command") == "open")
        _dr_ctx0 = next(r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                        if r.get("type") == "context")
        show("diff_review tab (not executed)", "\n".join(
            line for line in _dr_ctx0.splitlines()
            if "[diff_review]" in line or "Not executed yet" in line
        ) or "(no diff_review lines found)", 6)
        _dr_diff = (
            "diff --git a/src/app.py b/src/app.py\n"
            "--- a/src/app.py\n"
            "+++ b/src/app.py\n"
            "@@ -2,4 +2,9 @@ def run():\n"
            " def run():\n"
            "-    assert ready\n"
            "     return calc(a)\n"
            "+    print(\"dbg\")\n"
            "+    try:\n"
            "+        risky()\n"
            "+    except:\n"
            "+        pass\n"
            "+    # TODO: fix later\n"
            "+    os.system(\"echo hi\")\n"
        )
        _dr_review = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "diff_review", "tab_label": "Review",
             "action": {"text": _dr_diff}})
            if r.get("command") == "execute")
        print(f"### diff_review review: open={_dr_open['status']} success={_dr_review.get('success')} "
              f"ready={_dr_review.get('ready')} count={_dr_review.get('finding_count')} "
              f"by_sev={_dr_review.get('by_severity')} files={_dr_review.get('files')} "
              f"rules={[f['rule'] for f in _dr_review.get('findings', [])]} "
              f"hint={_dr_review.get('focus_hint')!r}")
        _dr_clean = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "diff_review",
             "action": {"text": (
                 "diff --git a/src/app.py b/src/app.py\n"
                 "--- a/src/app.py\n"
                 "+++ b/src/app.py\n"
                 "@@ -1,2 +1,3 @@ def add(a, b):\n"
                 " def add(a, b):\n"
                 "+    \"\"\"Add two numbers.\"\"\"\n"
                 "     return a + b\n"
             )}})
            if r.get("command") == "execute")
        print(f"### diff_review clean: success={_dr_clean.get('success')} "
              f"ready={_dr_clean.get('ready')} count={_dr_clean.get('finding_count')}")
        _dr_sig_text = (
            "diff --git a/src/app.py b/src/app.py\n"
            "--- a/src/app.py\n"
            "+++ b/src/app.py\n"
            "@@ -1,2 +1,2 @@\n"
            "-def calc(a):\n"
            "+def calc(a, mode):\n"
            "     return a\n"
        )
        _dr_sig = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "diff_review",
             "action": {"text": _dr_sig_text}})
            if r.get("command") == "execute")
        print(f"### diff_review signature(no test): ready={_dr_sig.get('ready')} "
              f"test_touched={_dr_sig.get('test_touched')} "
              f"rows={[(f['rule'], f['severity']) for f in _dr_sig.get('findings', [])]}")
        _dr_sig_test = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "diff_review",
             "action": {"text": _dr_sig_text + (
                 "diff --git a/tests/test_calc.py b/tests/test_calc.py\n"
                 "--- a/tests/test_calc.py\n"
                 "+++ b/tests/test_calc.py\n"
                 "@@ -0,0 +1,1 @@\n"
                 "+def test_calc():\n"
             )}})
            if r.get("command") == "execute")
        print(f"### diff_review signature(with test): ready={_dr_sig_test.get('ready')} "
              f"test_touched={_dr_sig_test.get('test_touched')} "
              f"rows={[(f['rule'], f['severity']) for f in _dr_sig_test.get('findings', [])]}")
        _dr_ignore = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "diff_review",
             "action": {"text": _dr_diff, "ignore_rules": ["todo", "debug"]}})
            if r.get("command") == "execute")
        print(f"### diff_review ignore_rules: count={_dr_ignore.get('finding_count')} "
              f"rules={[f['rule'] for f in _dr_ignore.get('findings', [])]}")
        _dr_failnone = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "diff_review",
             "action": {"text": _dr_diff, "fail_on": []}})
            if r.get("command") == "execute")
        print(f"### diff_review fail_on=[]: ready={_dr_failnone.get('ready')}")
        _dr_file = work / "review.diff"
        _dr_file.write_text(_dr_diff)
        _dr_path = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "diff_review",
             "action": {"path": str(_dr_file)}})
            if r.get("command") == "execute")
        print(f"### diff_review file: success={_dr_path.get('success')} "
              f"source={_dr_path.get('source')} count={_dr_path.get('finding_count')}")
        _dr_outside = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "diff_review",
             "action": {"path": "/etc/passwd"}})
            if r.get("command") == "execute")
        print(f"### diff_review outside path: success={_dr_outside.get('success')} "
              f"error={_dr_outside.get('error')!r}")
        _dr_junk = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "diff_review",
             "action": {"text": "just some prose, not a diff"}})
            if r.get("command") == "execute")
        print(f"### diff_review junk: success={_dr_junk.get('success')} "
              f"error={_dr_junk.get('error')!r}")
        _dr_cap = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "diff_review", "tab_label": "Review",
             "action": {"text": _dr_diff, "max_findings": 1}})
            if r.get("command") == "execute")
        print(f"### diff_review caps: success={_dr_cap.get('success')} "
              f"findings={len(_dr_cap.get('findings', []))} "
              f"truncated={_dr_cap.get('truncated')}")
        _dr_ctx = next(r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                       if r.get("type") == "context")
        show("diff_review tab in context", "\n".join(
            line for line in _dr_ctx.splitlines()
            if "[diff_review]" in line or "Review" in line or "Ready:" in line
            or "src/app.py" in line
        ) or "(no diff_review lines found)", 16)
        _dr_tabs = next(r["data"] for r in dispatch(services, agent_id, {"command": "tabs"})
                        if r.get("command") == "tabs")
        _dr_review_tabs = [t for t in _dr_tabs
                           if t.get("app_id") == "diff_review" and "Review" in str(t.get("tab_label"))]
        print(f"### diff_review single tab: review_tabs={len(_dr_review_tabs)}")
        dispatch(services, agent_id,
                 {"command": "execute", "app_id": "diff_review", "tab_label": "Review",
                  "action": {"op": "clear"}})
        _dr_clear_ctx = next(r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                             if r.get("type") == "context")
        show("diff_review tab after clear", "\n".join(
            line for line in _dr_clear_ctx.splitlines()
            if "[diff_review]" in line or "cleared" in line or "no findings" in line
        ) or "(no diff_review lines found)", 16)
        dispatch(services, agent_id,
                 {"command": "close", "tab_id": _dr_open.get("tab_id", "")})

        # 5g4c. call_site_audit: read-only AST call-site auditor -> classify each
        # call against a new signature, safe flag + focus hint, then READ context.
        _csa_mod = work / "mod.py"
        _csa_mod.write_text(
            "def process(a, b=1, *, c=2):\n"
            "    return a + b + c\n"
            "\n"
            "def run(args):\n"
            "    process(1, 2, c=3)   # ok\n"
            "    process(1, 2, 3)     # too_many_positional\n"
            "    process()            # missing_required\n"
            "    process(1, d=4)      # unknown_keyword\n"
            "    process(*args)       # unresolved\n"
            "    other.process(1)     # filtered by module\n"
        )
        _csa_open = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "open", "app_id": "call_site_audit", "tab_label": "Audit",
             "params": {"func": "process"}})
            if r.get("command") == "open")
        _csa_ctx0 = next(r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                         if r.get("type") == "context")
        show("call_site_audit tab (not executed)", "\n".join(
            line for line in _csa_ctx0.splitlines()
            if "[call_site_audit]" in line or "Not executed yet" in line
        ) or "(no call_site_audit lines found)", 6)
        _csa_action = {"func": "process", "required_pos": 1, "optional_pos": 1,
                       "keywords": ["b", "c"], "paths": "mod.py", "working_dir": str(work)}
        _csa_audit = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "call_site_audit", "tab_label": "Audit",
             "action": dict(_csa_action)})
            if r.get("command") == "execute")
        print(f"### call_site_audit audit: open={_csa_open['status']} success={_csa_audit.get('success')} "
              f"safe={_csa_audit.get('safe')} calls={_csa_audit.get('call_count')} "
              f"ok={_csa_audit.get('ok_count')} unsafe={_csa_audit.get('unsafe_count')} "
              f"statuses={[f['status'] for f in _csa_audit.get('findings', [])]} "
              f"files={_csa_audit.get('unsafe_files')} hint={_csa_audit.get('focus_hint')!r}")
        _csa_reqkw = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "call_site_audit", "tab_label": "Audit",
             "action": dict(_csa_action, required_keywords=["c"])})
            if r.get("command") == "execute")
        print(f"### call_site_audit required_keywords: success={_csa_reqkw.get('success')} "
              f"unsafe={_csa_reqkw.get('unsafe_count')} "
              f"rows={[(f['line'], f['status']) for f in _csa_reqkw.get('findings', [])]}")
        _csa_mod_only = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "call_site_audit", "tab_label": "Audit",
             "action": dict(_csa_action, module="mod")})
            if r.get("command") == "execute")
        print(f"### call_site_audit module=mod: calls={_csa_mod_only.get('call_count')} "
              f"(bare process() calls kept, other.process excluded)")
        _csa_outside = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "call_site_audit", "tab_label": "Audit",
             "action": dict(_csa_action, paths="/etc/passwd")})
            if r.get("command") == "execute")
        print(f"### call_site_audit outside path: success={_csa_outside.get('success')} "
              f"error={_csa_outside.get('error')!r}")
        _csa_nofunc = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "call_site_audit", "tab_label": "Audit",
             "action": {"func": ""}})
            if r.get("command") == "execute")
        print(f"### call_site_audit no func: success={_csa_nofunc.get('success')} "
              f"error={_csa_nofunc.get('error')!r}")
        _csa_cap = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "call_site_audit", "tab_label": "Audit",
             "action": dict(_csa_action, max_findings=1)})
            if r.get("command") == "execute")
        print(f"### call_site_audit caps: success={_csa_cap.get('success')} "
              f"findings={len(_csa_cap.get('findings', []))} truncated={_csa_cap.get('truncated')}")
        _csa_ctx = next(r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                        if r.get("type") == "context")
        show("call_site_audit tab in context", "\n".join(
            line for line in _csa_ctx.splitlines()
            if "[call_site_audit]" in line or "Audit" in line or "Calls:" in line
            or "mod.py" in line
        ) or "(no call_site_audit lines found)", 16)
        _csa_tabs = next(r["data"] for r in dispatch(services, agent_id, {"command": "tabs"})
                         if r.get("command") == "tabs")
        print(f"### call_site_audit single tab: audit_tabs={len([t for t in _csa_tabs if t.get('app_id') == 'call_site_audit'])}")

        # 5g4c-3. api_diff: read-only public-API surface snapshot + breaking-change
        # guard -> capped findings + safe flag + call_site_audit hints, then READ context.
        _ad_dir = work / "api_surface"
        _ad_dir.mkdir()
        _ad_mod = _ad_dir / "surface.py"
        _ad_mod.write_text(
            "def alpha(a, b=1, *, c=2):\n    return a\n"
            "\n"
            "def beta(x):\n    return x\n"
            "\n"
            "def gamma():\n    return 0\n"
            "\n"
            "CONST = 42\n"
            "__all__ = ['alpha', 'beta', 'gamma']\n"
        )
        _ad_open = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "open", "app_id": "api_diff", "tab_label": "Surface", "params": {}})
            if r.get("command") == "open")
        _ad_ctx0 = next(r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                        if r.get("type") == "context")
        show("api_diff tab (not executed)", "\n".join(
            line for line in _ad_ctx0.splitlines()
            if "[api_diff]" in line or "Not executed yet" in line
        ) or "(no api_diff lines found)", 6)

        def _ad_exec(action):
            return next(r["data"] for r in dispatch(
                services, agent_id,
                {"command": "execute", "app_id": "api_diff", "tab_label": "Surface",
                 "action": action})
                if r.get("command") == "execute")

        _ad_snap = _ad_exec({"op": "snapshot", "path": str(_ad_dir)})
        print(f"### api_diff snapshot: open={_ad_open['status']} success={_ad_snap.get('success')} "
              f"symbols={_ad_snap.get('symbol_count')} "
              f"surface_json={_ad_snap.get('surface_json', '')[:60]!r}")
        _ad_base = _ad_snap.get("surface_json", "")

        # no-change diff: baseline comes from the tab state, not surface_state.
        _ad_clean = _ad_exec({"op": "diff", "path": str(_ad_dir)})
        print(f"### api_diff clean diff (from tab): success={_ad_clean.get('success')} "
              f"safe={_ad_clean.get('safe')} breaking={_ad_clean.get('breaking_count')} "
              f"added={_ad_clean.get('added_count')} prev={_ad_clean.get('previous_count')}")

        # mutate: add a required param, rename one away, delete one, drop exports.
        _ad_mod.write_text(
            "def alpha(a, required, b=1, *, c=2):\n    return a\n"
            "\n"
            "def beta_renamed(x):\n    return x\n"
            "\n"
            "CONST = 42\n"
            "__all__ = ['alpha', 'beta_renamed']\n"
        )
        _ad_break = _ad_exec({"op": "diff", "path": str(_ad_dir), "surface_state": _ad_base})
        print(f"### api_diff breaking diff: success={_ad_break.get('success')} "
              f"safe={_ad_break.get('safe')} breaking={_ad_break.get('breaking_count')} "
              f"changes={[(f['change'], f['name']) for f in _ad_break.get('findings', [])]} "
              f"hints={_ad_break.get('call_site_hints', [])[:1]} "
              f"focus={_ad_break.get('focus_hint')!r}")
        _ad_again = _ad_exec({"op": "diff", "path": str(_ad_dir)})  # diff re-baselines
        print(f"### api_diff re-diff: success={_ad_again.get('success')} "
              f"safe={_ad_again.get('safe')} breaking={_ad_again.get('breaking_count')} "
              f"added={_ad_again.get('added_count')}")

        # export_removed: name dropped from __all__ but symbol still defined.
        _ad_mod.write_text(
            "def alpha(a, b=1, *, c=2):\n    return a\n"
            "\n"
            "def beta(x):\n    return x\n"
            "\n"
            "__all__ = ['alpha']\n"
        )
        _ad_exp = _ad_exec({"op": "diff", "path": str(_ad_dir), "surface_state": _ad_base})
        print(f"### api_diff export_removed: success={_ad_exp.get('success')} "
              f"breaking={_ad_exp.get('breaking_count')} "
              f"rows={[(f['change'], f['name']) for f in _ad_exp.get('findings', [])]}")

        _ad_outside = _ad_exec({"op": "snapshot", "path": "/etc/passwd"})
        print(f"### api_diff outside path: success={_ad_outside.get('success')} "
              f"error={_ad_outside.get('error')!r}")
        _ad_badmod = _ad_dir / "broken.py"
        _ad_badmod.write_text("def broken(:\n    pass\n")
        _ad_syntax = _ad_exec({"op": "snapshot", "path": str(_ad_badmod)})
        print(f"### api_diff syntax error: success={_ad_syntax.get('success')} "
              f"error={_ad_syntax.get('error')!r}")
        _ad_badmod.unlink()
        _ad_clear = _ad_exec({"op": "clear"})
        _ad_nobase = _ad_exec({"op": "diff", "path": str(_ad_dir)})
        print(f"### api_diff clear/no-baseline: clear={_ad_clear.get('success')} "
              f"diff_success={_ad_nobase.get('success')} error={_ad_nobase.get('error')!r}")
        _ad_cap = _ad_exec({"op": "snapshot", "path": str(_ad_dir), "max_symbols": 1})
        print(f"### api_diff caps: success={_ad_cap.get('success')} "
              f"symbols={_ad_cap.get('symbol_count')} truncated={_ad_cap.get('truncated')}")
        _ad_ctx = next(r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                       if r.get("type") == "context")
        show("api_diff tab in context", "\n".join(
            line for line in _ad_ctx.splitlines()
            if "HARNESS" not in line and "YOU:" not in line
            and ("[api_diff]" in line or "Base:" in line or "Breaking:" in line
                 or "Focus:" in line or "  Op:" in line or "changed:" in line)
        ) or "(no api_diff lines found)", 16)
        _ad_tabs = next(r["data"] for r in dispatch(services, agent_id, {"command": "tabs"})
                        if r.get("command") == "tabs")
        print(f"### api_diff single tab: surface_tabs={len([t for t in _ad_tabs if t.get('app_id') == 'api_diff'])}")
        dispatch(services, agent_id, {"command": "close", "tab_id": _ad_open.get("tab_id", "")})

        # 5g4c-2b. test_coverage_map: read-only AST coverage mapper -> join public
        # symbols to test references, READ context, then exercise the hand-off.
        _cm_root = work / "cov_map"
        _cm_src = _cm_root / "src"
        _cm_tests = _cm_root / "tests"
        _cm_import_tests = _cm_root / "import_tests"
        _cm_empty = _cm_root / "empty"
        _cm_syntax = _cm_root / "syntax"
        for _d in (_cm_src, _cm_tests, _cm_import_tests, _cm_empty, _cm_syntax):
            _d.mkdir(parents=True, exist_ok=True)
        _cm_mod = _cm_src / "mod.py"
        _cm_mod.write_text(
            "def alpha(a, b=1):\n    return a + b\n"
            "\n"
            "def beta(x):\n    return x * 2\n"
            "\n"
            "def gamma():\n    return 3\n"
            "\n"
            "def delta(q, *, r=1):\n    return q\n"
            "\n"
            "def _helper():\n    return 0\n"
            "\n"
            "class Widget:\n    def render(self, x):\n        return x\n"
        )
        (_cm_tests / "test_mod.py").write_text(
            "from mod import alpha, beta\n"
            "\n"
            "def test_alpha():\n    assert alpha(1, 2) == 3\n"
            "\n"
            "def test_beta():\n    assert beta(2) == 4\n"
            "\n"
            "def test_orphan():\n    assert 1 == 1\n"
        )
        (_cm_import_tests / "test_import_only.py").write_text(
            "from mod import gamma\n"
            "\n"
            "def test_gamma_import_only():\n    pass\n"
        )
        (_cm_syntax / "good.py").write_text("def fine():\n    return 1\n")
        (_cm_syntax / "broken.py").write_text("def broken(:\n    pass\n")

        _cm_open = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "open", "app_id": "test_coverage_map", "tab_label": "Coverage", "params": {}})
            if r.get("command") == "open")
        _cm_ctx0 = next(r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                        if r.get("type") == "context")
        show("test_coverage_map tab (not executed)", "\n".join(
            line for line in _cm_ctx0.splitlines()
            if "[test_coverage_map]" in line or "Not executed yet" in line
        ) or "(no test_coverage_map lines found)", 6)

        def _cm_exec(action):
            return next(r["data"] for r in dispatch(
                services, agent_id,
                {"command": "execute", "app_id": "test_coverage_map", "tab_label": "Coverage",
                 "action": action})
                if r.get("command") == "execute")

        _cm_base = {"source_paths": str(_cm_src), "test_paths": str(_cm_tests)}
        _cm_map = _cm_exec(dict(_cm_base))
        print(f"### test_coverage_map map: open={_cm_open['status']} success={_cm_map.get('success')} "
              f"src={_cm_map.get('source_files')} tests={_cm_map.get('test_files')} "
              f"symbols={_cm_map.get('symbol_count')} covered={_cm_map.get('covered_count')} "
              f"untested={_cm_map.get('untested_count')} pct={_cm_map.get('coverage_pct')}")
        print(f"### test_coverage_map untested={[r['qualname'] for r in _cm_map.get('untested', [])]} "
              f"covered={[(r['qualname'], r['referenced_by']) for r in _cm_map.get('covered', [])]} "
              f"orphans={[(r['file'], r['test']) for r in _cm_map.get('orphan_tests', [])]}")
        print(f"### test_coverage_map scaffold_params={_cm_map.get('scaffold_params')}")

        # import-only reference: covered when min_import_refs=1, untested when 0
        _cm_imp1 = _cm_exec({"source_paths": str(_cm_src), "test_paths": str(_cm_import_tests),
                             "min_import_refs": 1})
        _cm_imp0 = _cm_exec({"source_paths": str(_cm_src), "test_paths": str(_cm_import_tests),
                             "min_import_refs": 0})
        print(f"### test_coverage_map import-only: refs1 covered={_cm_imp1.get('covered_count')} "
              f"gamma_in_untested1={'gamma' in [r['symbol'] for r in _cm_imp1.get('untested', [])]} | "
              f"refs0 covered={_cm_imp0.get('covered_count')} "
              f"gamma_in_untested0={'gamma' in [r['symbol'] for r in _cm_imp0.get('untested', [])]}")

        _cm_priv = _cm_exec(dict(_cm_base, include_private=True))
        print(f"### test_coverage_map include_private: symbols={_cm_priv.get('symbol_count')} "
              f"helper_present={any(r['symbol'] == '_helper' for r in _cm_priv.get('untested', []) + _cm_priv.get('covered', []))}")
        _cm_syntax_res = _cm_exec({"source_paths": str(_cm_syntax), "test_paths": str(_cm_empty)})
        print(f"### test_coverage_map syntax+no-tests: success={_cm_syntax_res.get('success')} "
              f"pct={_cm_syntax_res.get('coverage_pct')} issues={_cm_syntax_res.get('issues')}")
        _cm_outside = _cm_exec({"source_paths": "/etc/passwd", "test_paths": str(_cm_tests)})
        print(f"### test_coverage_map outside path: success={_cm_outside.get('success')} "
              f"error={_cm_outside.get('error')!r}")
        _cm_cap = _cm_exec(dict(_cm_base, max_symbols=2, max_rows=1))
        print(f"### test_coverage_map caps: success={_cm_cap.get('success')} "
              f"symbols={_cm_cap.get('symbol_count')} untested_rows={len(_cm_cap.get('untested', []))} "
              f"truncated={_cm_cap.get('truncated')}")

        _cm_ctx = next(r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                       if r.get("type") == "context")
        show("test_coverage_map tab in context", "\n".join(
            line for line in _cm_ctx.splitlines()
            if "HARNESS" not in line and "YOU:" not in line
            and ("[test_coverage_map]" in line or "Symbols:" in line or "untested:" in line
                 or "covered:" in line or "orphan:" in line or "Scaffold:" in line)
        ) or "(no test_coverage_map lines found)", 16)
        _cm_tabs = next(r["data"] for r in dispatch(services, agent_id, {"command": "tabs"})
                        if r.get("command") == "tabs")
        print(f"### test_coverage_map single tab: coverage_tabs={len([t for t in _cm_tabs if t.get('app_id') == 'test_coverage_map'])}")
        dispatch(services, agent_id, {"command": "close", "tab_id": _cm_open.get("tab_id", "")})

        # 5g4c-2c. dep_guard: read-only AST import-policy + cycle guard ->
        # capped violations/cycles + read_from_file focus hint, then READ context.
        _dg_root = work / "dep_guard_fixtures"
        _dg_clean = _dg_root / "clean"
        _dg_bad = _dg_root / "bad"
        _dg_cycle = _dg_root / "cycle"
        _dg_syntax = _dg_root / "syntax"
        for _d in (_dg_clean / "apps" / "foo",
                   _dg_bad / "apps" / "foo", _dg_bad / "core",
                   _dg_cycle / "apps" / "cyc",
                   _dg_syntax / "apps" / "rel"):
            _d.mkdir(parents=True, exist_ok=True)
        (_dg_clean / "apps" / "foo" / "handler.py").write_text(
            "import os\n"
            "import json\n"
            "from core.app.app_manager import AppHandler\n"
            "from apps._lib import interface\n"
        )
        (_dg_bad / "apps" / "foo" / "handler.py").write_text(
            "import apps.bar             # app_to_app\n"
            "import core.agent.runner    # apps_core_internal\n"
        )
        (_dg_bad / "core" / "svc.py").write_text(
            "from apps.foo import handler  # core_to_apps\n"
        )
        (_dg_cycle / "apps" / "cyc" / "a.py").write_text("import apps.cyc.b\n")
        (_dg_cycle / "apps" / "cyc" / "b.py").write_text("import apps.cyc.a\n")
        (_dg_syntax / "broken.py").write_text("def broken(:\n    pass\n")
        (_dg_syntax / "apps" / "rel" / "handler.py").write_text("from . import sibling\n")

        _dg_open = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "open", "app_id": "dep_guard", "tab_label": "Guard", "params": {}})
            if r.get("command") == "open")
        _dg_ctx0 = next(r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                        if r.get("type") == "context")
        show("dep_guard tab (not executed)", "\n".join(
            line for line in _dg_ctx0.splitlines()
            if "[dep_guard]" in line or "Not executed yet" in line
        ) or "(no dep_guard lines found)", 6)

        def _dg_exec(action):
            return next(r["data"] for r in dispatch(
                services, agent_id,
                {"command": "execute", "app_id": "dep_guard", "tab_label": "Guard",
                 "action": action})
                if r.get("command") == "execute")

        _dg_clean_res = _dg_exec({"paths": str(_dg_clean), "working_dir": str(_dg_clean)})
        print(f"### dep_guard clean: open={_dg_open['status']} success={_dg_clean_res.get('success')} "
              f"files={_dg_clean_res.get('files_parsed')} imports={_dg_clean_res.get('import_count')} "
              f"violations={_dg_clean_res.get('violation_count')} cycles={_dg_clean_res.get('cycle_count')} "
              f"clean={_dg_clean_res.get('clean')} focus={_dg_clean_res.get('focus_hint')}")
        _dg_bad_res = _dg_exec({"paths": str(_dg_bad), "working_dir": str(_dg_bad)})
        print(f"### dep_guard violations: success={_dg_bad_res.get('success')} "
              f"files={_dg_bad_res.get('files_parsed')} count={_dg_bad_res.get('violation_count')} "
              f"clean={_dg_bad_res.get('clean')} "
              f"rules={[v['rule'] for v in _dg_bad_res.get('violations', [])]} "
              f"focus={_dg_bad_res.get('focus_hint')}")
        _dg_cycle_res = _dg_exec({"paths": str(_dg_cycle), "working_dir": str(_dg_cycle)})
        print(f"### dep_guard cycles: success={_dg_cycle_res.get('success')} "
              f"cycles={_dg_cycle_res.get('cycle_count')} "
              f"rows={[c['reason'] for c in _dg_cycle_res.get('cycles', [])]} "
              f"focus={_dg_cycle_res.get('focus_hint')}")
        _dg_syntax_res = _dg_exec({"paths": str(_dg_syntax), "working_dir": str(_dg_syntax)})
        print(f"### dep_guard issues: success={_dg_syntax_res.get('success')} "
              f"files={_dg_syntax_res.get('files_parsed')} issues={_dg_syntax_res.get('issues')}")
        _dg_std = _dg_exec({"paths": str(_dg_clean), "working_dir": str(_dg_clean),
                            "include_stdlib": True})
        print(f"### dep_guard include_stdlib: imports={_dg_std.get('import_count')} "
              f"violations={_dg_std.get('violation_count')} clean={_dg_std.get('clean')}")
        _dg_outside = _dg_exec({"paths": "/etc/passwd"})
        print(f"### dep_guard outside path: success={_dg_outside.get('success')} "
              f"error={_dg_outside.get('error')!r}")
        _dg_cap = _dg_exec({"paths": str(_dg_bad), "working_dir": str(_dg_bad),
                            "max_files": 1, "max_violations": 1})
        print(f"### dep_guard caps: success={_dg_cap.get('success')} "
              f"files={_dg_cap.get('files_parsed')} "
              f"violations={len(_dg_cap.get('violations', []))} "
              f"truncated={_dg_cap.get('truncated')}")
        _dg_ctx = next(r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                       if r.get("type") == "context")
        show("dep_guard tab in context", "\n".join(
            line for line in _dg_ctx.splitlines()
            if "HARNESS" not in line and "YOU:" not in line
            and ("[dep_guard]" in line or "Files:" in line
                 or "violation:" in line or "cycle:" in line
                 or "issue:" in line or "Focus:" in line)
        ) or "(no dep_guard lines found)", 20)
        _dg_tabs = next(r["data"] for r in dispatch(services, agent_id, {"command": "tabs"})
                        if r.get("command") == "tabs")
        print(f"### dep_guard single tab: guard_tabs={len([t for t in _dg_tabs if t.get('app_id') == 'dep_guard'])}")
        dispatch(services, agent_id, {"command": "close", "tab_id": _dg_open.get("tab_id", "")})

        # 5g4c-2d. change_impact: read-only pre-edit blast-radius briefing ->
        # AST definition + current signature + capped refs/importers/tests + a
        # ready-to-paste call_site_audit sketch, then READ context.
        _ci_root = work / "change_impact_fixtures"
        (_ci_root / "apps").mkdir(parents=True, exist_ok=True)
        (_ci_root / "tests").mkdir(parents=True, exist_ok=True)
        (_ci_root / "apps" / "order.py").write_text(
            "def process_order(a, b=1, *, verbose=False):\n"
            "    return a + b\n\n"
            "def lonely_helper(x):\n"
            "    return x\n"
        )
        (_ci_root / "apps" / "use.py").write_text(
            "from apps.order import process_order\n"
            "def caller(x):\n"
            "    return process_order(x, 2, verbose=True)\n"
            "def caller2(y):\n"
            "    return process_order(y)\n"
        )
        (_ci_root / "tests" / "test_order.py").write_text(
            "from apps.order import process_order\n"
            "def test_it():\n"
            "    assert process_order(1) == 2\n"
        )
        (_ci_root / "apps" / "broken.py").write_text("def broken(:\n    pass\n")

        _ci_open = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "open", "app_id": "change_impact", "tab_label": "Impact", "params": {}})
            if r.get("command") == "open")
        _ci_ctx0 = next(r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                        if r.get("type") == "context")
        show("change_impact tab (not executed)", "\n".join(
            line for line in _ci_ctx0.splitlines()
            if "[change_impact]" in line or "Not executed yet" in line
        ) or "(no change_impact lines found)", 6)

        def _ci_exec(action):
            return next(r["data"] for r in dispatch(
                services, agent_id,
                {"command": "execute", "app_id": "change_impact", "tab_label": "Impact",
                 "action": action})
                if r.get("command") == "execute")

        _ci_brief = _ci_exec({"target": "process_order", "paths": "apps,tests",
                              "working_dir": str(_ci_root)})
        print(f"### change_impact briefing: open={_ci_open['status']} "
              f"success={_ci_brief.get('success')} files={_ci_brief.get('files_parsed')} "
              f"definition={_ci_brief.get('definition')} ref_count={_ci_brief.get('ref_count')} "
              f"importers={_ci_brief.get('importer_count')} tests={_ci_brief.get('test_count')} "
              f"risk={_ci_brief.get('risk')} ({_ci_brief.get('risk_reason')})")
        print(f"### change_impact hand-off: audit_params={_ci_brief.get('audit_params')} "
              f"focus_hint={_ci_brief.get('focus_hint')} issues={_ci_brief.get('issues')}")
        _ci_low = _ci_exec({"target": "lonely_helper", "paths": "apps",
                            "working_dir": str(_ci_root)})
        print(f"### change_impact no-callers: risk={_ci_low.get('risk')} "
              f"refs={_ci_low.get('ref_count')} reason={_ci_low.get('risk_reason')}")
        _ci_notests = _ci_exec({"target": "process_order", "paths": "apps,tests",
                                "working_dir": str(_ci_root), "include_tests": False})
        print(f"### change_impact include_tests=false: tests={_ci_notests.get('test_count')} "
              f"refs={_ci_notests.get('ref_count')}")
        _ci_module = _ci_exec({"kind": "module", "target": "apps.order", "paths": "apps,tests",
                               "working_dir": str(_ci_root)})
        print(f"### change_impact module: success={_ci_module.get('success')} "
              f"definition={_ci_module.get('definition')} importers={_ci_module.get('importer_count')} "
              f"risk={_ci_module.get('risk')}")
        _ci_missing = _ci_exec({"target": "does_not_exist", "paths": "apps",
                                "working_dir": str(_ci_root)})
        print(f"### change_impact unknown target: success={_ci_missing.get('success')} "
              f"definition={_ci_missing.get('definition')} audit={_ci_missing.get('audit_params')} "
              f"focus={_ci_missing.get('focus_hint')} risk={_ci_missing.get('risk')}")
        _ci_empty = _ci_exec({"target": "", "working_dir": str(_ci_root)})
        print(f"### change_impact empty target: success={_ci_empty.get('success')} "
              f"error={_ci_empty.get('error')!r}")
        _ci_outside = _ci_exec({"target": "x", "paths": "/etc/passwd"})
        print(f"### change_impact outside path: success={_ci_outside.get('success')} "
              f"error={_ci_outside.get('error')!r}")
        _ci_cap = _ci_exec({"target": "process_order", "paths": "apps/use.py",
                            "working_dir": str(_ci_root),
                            "max_files": 1, "max_refs": 1, "max_chars": 40})
        print(f"### change_impact caps: success={_ci_cap.get('success')} "
              f"files={_ci_cap.get('files_parsed')} refs={len(_ci_cap.get('refs', []))} "
              f"truncated={_ci_cap.get('truncated')}")
        _ci_ctx = next(r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                       if r.get("type") == "context")
        show("change_impact tab in context", "\n".join(
            line for line in _ci_ctx.splitlines()
            if "HARNESS" not in line and "YOU:" not in line
            and ("[change_impact]" in line or "Risk:" in line
                 or "Definition:" in line or "call]" in line
                 or "import:" in line or "test:" in line
                 or "Audit:" in line or "Focus:" in line)
        ) or "(no change_impact lines found)", 24)
        _ci_tabs = next(r["data"] for r in dispatch(services, agent_id, {"command": "tabs"})
                        if r.get("command") == "tabs")
        print(f"### change_impact single tab: impact_tabs={len([t for t in _ci_tabs if t.get('app_id') == 'change_impact'])}")
        dispatch(services, agent_id, {"command": "close", "tab_id": _ci_open.get("tab_id", "")})

        # 5g4c-3. edit_plan: deterministic pre-edit change-plan assembler ->
        # ordered step list from a change_impact briefing, resumable via
        # complete/reorder/add/get, then READ context (open -> execute -> READ).
        _ep_open = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "open", "app_id": "edit_plan", "tab_label": "Plan", "params": {}})
            if r.get("command") == "open")
        _ep_ctx0 = next(r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                        if r.get("type") == "context")
        show("edit_plan tab (not executed)", "\n".join(
            line for line in _ep_ctx0.splitlines()
            if "[edit_plan]" in line or "Not executed yet" in line
        ) or "(no edit_plan lines found)", 6)

        def _ep_exec(action):
            return next(r["data"] for r in dispatch(
                services, agent_id,
                {"command": "execute", "app_id": "edit_plan", "tab_label": "Plan",
                 "action": action})
                if r.get("command") == "execute")

        _ep_impact = {
            "definition": {"file": "apps/order.py", "line": 12},
            "refs": [{"file": "apps/api.py", "line": 30}, {"file": "apps/cli.py", "line": 8}],
            "importers": [{"file": "apps/sched.py", "line": 2}],
            "tests": [{"file": "tests/test_order.py", "line": 5}],
            "risk": "high",
            "focus_hint": {"filePath": "apps/order.py", "file": "apps/order.py", "line": 12},
        }
        _ep_plan = _ep_exec({"op": "build", "target": "process_order",
                             "impact_json": __import__("json").dumps(_ep_impact),
                             "changed_paths": __import__("json").dumps(["apps/order.py"])})
        print(f"### edit_plan build: open={_ep_open['status']} success={_ep_plan.get('success')} "
              f"steps={_ep_plan.get('step_count')} remaining={_ep_plan.get('remaining')} "
              f"truncated={_ep_plan.get('truncated')} next={(_ep_plan.get('next') or {}).get('id')}")
        print(f"### edit_plan order: {[s['id'] for s in _ep_plan.get('steps', [])]}")
        print(f"### edit_plan handoff: next_params={(_ep_plan.get('next') or {}).get('params')} "
              f"edit_params={_ep_plan['steps'][1]['params'] if len(_ep_plan.get('steps', [])) > 1 else None} "
              f"verify={_ep_plan.get('verify_params')} overview={_ep_plan.get('overview')}")

        _ep_done = _ep_exec({"op": "complete", "id": "read_def"})
        print(f"### edit_plan complete: success={_ep_done.get('success')} "
              f"done={_ep_done.get('done_count')} next={(_ep_done.get('next') or {}).get('id')}")
        _ep_reorder = _ep_exec({"op": "reorder", "steps_json": __import__("json").dumps(["edit_def", "read_def", "call_1"])})
        print(f"### edit_plan reorder: success={_ep_reorder.get('success')} "
              f"ids={[s['id'] for s in _ep_reorder.get('steps', [])][:4]}")
        _ep_add = _ep_exec({"op": "add", "steps_json": __import__("json").dumps([
            {"id": "manual_1", "kind": "custom", "action": "Manually review", "why": "human step"}])})
        print(f"### edit_plan add: success={_ep_add.get('success')} steps={_ep_add.get('step_count')} "
              f"last={_ep_add['steps'][-1]['id'] if _ep_add.get('steps') else None}")
        _ep_get = _ep_exec({"op": "get", "id": "call_1"})
        print(f"### edit_plan get: success={_ep_get.get('success')} "
              f"rows={[s['id'] for s in _ep_get.get('steps', [])]} count={_ep_get.get('step_count')}")
        _ep_ctx = next(r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                       if r.get("type") == "context")
        show("edit_plan tab in context", "\n".join(
            line for line in _ep_ctx.splitlines()
            if "HARNESS" not in line and "YOU:" not in line
            and ("[edit_plan]" in line or "Steps:" in line or "[x]" in line
                 or "[ ]" in line or "Next:" in line)
        ) or "(no edit_plan lines found)", 16)
        _ep_tabs = next(r["data"] for r in dispatch(services, agent_id, {"command": "tabs"})
                        if r.get("command") == "tabs")
        print(f"### edit_plan single tab: plan_tabs={len([t for t in _ep_tabs if t.get('app_id') == 'edit_plan'])}")

        _ep_safe = _ep_exec({"op": "build", "target": "process_order",
                             "impact_json": __import__("json").dumps(_ep_impact),
                             "call_sites_json": __import__("json").dumps(
                                 {"calls": [{"file": "apps/api.py", "status": "ok"}]})})
        print(f"### edit_plan safe caller: "
              f"why={[s['why'] for s in _ep_safe.get('steps', []) if s['id'] == 'call_1']}")
        for _ep_bad in ({"op": "bogus"},
                        {"op": "build", "target": "x", "impact_json": "not json"},
                        {"op": "complete", "id": "nope"}):
            _ep_br = _ep_exec(_ep_bad)
            print(f"### edit_plan error {_ep_bad.get('op')}: success={_ep_br.get('success')} "
                  f"error={_ep_br.get('error')!r}")
        _ep_hint = _ep_exec({"op": "build", "target": "process_order"})
        print(f"### edit_plan no briefing: success={_ep_hint.get('success')} "
              f"steps={_ep_hint.get('step_count')} hint={_ep_hint.get('hint')}")
        _ep_cap = _ep_exec({"op": "build", "target": "process_order",
                            "impact_json": __import__("json").dumps(_ep_impact), "max_steps": 2})
        print(f"### edit_plan cap: success={_ep_cap.get('success')} steps={_ep_cap.get('step_count')} "
              f"truncated={_ep_cap.get('truncated')} ids={[s['id'] for s in _ep_cap.get('steps', [])]}")
        _ep_clear = _ep_exec({"op": "clear"})
        print(f"### edit_plan clear: success={_ep_clear.get('success')} steps={_ep_clear.get('step_count')}")
        dispatch(services, agent_id, {"command": "close", "tab_id": _ep_open.get("tab_id", "")})

        # 5g4c-4. dead_symbol_scan: read-only AST dead-symbol detector ->
        # whole-tree reference index + rooted kept list + risk/hand-off, then READ context.
        _dss = work / "dead_symbol_fixtures"
        (_dss / "pkg").mkdir(parents=True, exist_ok=True)
        (_dss / "scan_a.py").write_text(
            "def used(x):\n"
            "    return x\n\n"
            "def unused(x):\n"
            "    return x + 1\n\n"
            "def _helper(x):\n"
            "    return x - 1\n\n"
            "def main():\n"
            "    w = Widget()\n"
            "    return w.run() + used(1)\n\n"
            "class Widget:\n"
            "    def run(self):\n"
            "        return 1\n\n"
            "def test_thing():\n"
            "    return True\n"
        )
        (_dss / "scan_b.py").write_text(
            "from scan_a import used\n"
            "result = used(3)\n"
        )
        (_dss / "pkg" / "__init__.py").write_text(
            "def exported():\n"
            "    return 42\n"
        )
        (_dss / "str_only.py").write_text("name = '_helper'\n")
        (_dss / "allmod.py").write_text(
            "__all__ = ['unused']\n"
            "def unused():\n"
            "    return 1\n"
        )
        (_dss / "broken.py").write_text("def broken(:\n    pass\n")
        (_dss / "binary.py").write_bytes(b"\x00\x01binary")

        _dss_open = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "open", "app_id": "dead_symbol_scan", "tab_label": "Scan", "params": {}})
            if r.get("command") == "open")
        _dss_ctx0 = next(r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                         if r.get("type") == "context")
        show("dead_symbol_scan tab (not executed)", "\n".join(
            line for line in _dss_ctx0.splitlines()
            if "[dead_symbol_scan]" in line or "Not executed yet" in line
        ) or "(no dead_symbol_scan lines found)", 6)

        def _dss_exec(action):
            return next(r["data"] for r in dispatch(
                services, agent_id,
                {"command": "execute", "app_id": "dead_symbol_scan", "tab_label": "Scan",
                 "action": action})
                if r.get("command") == "execute")

        _dss_scan = _dss_exec({"paths": '["scan_a.py","scan_b.py","pkg/__init__.py"]',
                               "working_dir": str(_dss)})
        print(f"### dead_symbol_scan scan: open={_dss_open['status']} "
              f"success={_dss_scan.get('success')} files={_dss_scan.get('files_scanned')} "
              f"defs={_dss_scan.get('definitions')} dead={_dss_scan.get('symbol_count')} "
              f"public={_dss_scan.get('public_count')} safe={_dss_scan.get('safe_delete')}")
        print(f"### dead_symbol_scan dead rows: "
              f"{[(r['name'], r['risk'], r['refs']) for r in _dss_scan.get('dead', [])]}")
        print(f"### dead_symbol_scan kept: {_dss_scan.get('kept')} "
              f"focus={_dss_scan.get('focus_params')} impact={_dss_scan.get('impact_params')}")

        _dss_str_on = _dss_exec({"paths": '["str_only.py","scan_a.py"]',
                                 "string_refs": True, "working_dir": str(_dss)})
        _dss_str_off = _dss_exec({"paths": '["str_only.py","scan_a.py"]',
                                  "string_refs": False, "working_dir": str(_dss)})
        print(f"### dead_symbol_scan string_refs: on dead="
              f"{[r['name'] for r in _dss_str_on.get('dead', [])]} "
              f"off dead={[r['name'] for r in _dss_str_off.get('dead', [])]}")

        _dss_all = _dss_exec({"paths": '["allmod.py"]', "working_dir": str(_dss)})
        print(f"### dead_symbol_scan __all__: dead="
              f"{[r['name'] for r in _dss_all.get('dead', [])]} kept={_dss_all.get('kept')}")
        _dss_entry = _dss_exec({"paths": '["scan_a.py"]',
                                "entry_names": "main,execute,generate_interface,setup,teardown,unused",
                                "working_dir": str(_dss)})
        print(f"### dead_symbol_scan extra entry: unused in dead="
              f"{'unused' in [r['name'] for r in _dss_entry.get('dead', [])]} "
              f"kept={_dss_entry.get('kept')}")

        _dss_outside = _dss_exec({"paths": '["/etc/passwd"]', "working_dir": str(_dss)})
        print(f"### dead_symbol_scan outside path: success={_dss_outside.get('success')} "
              f"error={_dss_outside.get('error')!r}")
        _dss_bad = _dss_exec({"paths": "not json", "working_dir": str(_dss)})
        print(f"### dead_symbol_scan bad JSON: success={_dss_bad.get('success')} "
              f"error={_dss_bad.get('error')!r}")
        _dss_skip = _dss_exec({"paths": '["broken.py","binary.py"]', "working_dir": str(_dss)})
        print(f"### dead_symbol_scan skipped: success={_dss_skip.get('success')} "
              f"skipped={_dss_skip.get('skipped')}")

        _dss_cap = _dss_exec({"paths": '["scan_a.py","scan_b.py","pkg/__init__.py"]',
                              "working_dir": str(_dss),
                              "max_files": 1, "max_symbols": 1, "max_chars": 20})
        print(f"### dead_symbol_scan caps: success={_dss_cap.get('success')} "
              f"files={_dss_cap.get('files_scanned')} dead={len(_dss_cap.get('dead', []))} "
              f"truncated={_dss_cap.get('truncated')}")
        _dss_list = _dss_exec({"op": "list", "working_dir": str(_dss)})
        print(f"### dead_symbol_scan list: success={_dss_list.get('success')} "
              f"dead={_dss_list.get('symbol_count')} public={_dss_list.get('public_count')}")
        _dss_ctx = next(r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                        if r.get("type") == "context")
        show("dead_symbol_scan tab in context", "\n".join(
            line for line in _dss_ctx.splitlines()
            if "HARNESS" not in line and "YOU:" not in line
            and ("[dead_symbol_scan]" in line or "Dead:" in line
                 or " Next:" in line or "kept:" in line or "high " in line)
        ) or "(no dead_symbol_scan lines found)", 16)
        _dss_tabs = next(r["data"] for r in dispatch(services, agent_id, {"command": "tabs"})
                         if r.get("command") == "tabs")
        print(f"### dead_symbol_scan single tab: scan_tabs="
              f"{len([t for t in _dss_tabs if t.get('app_id') == 'dead_symbol_scan'])}")
        _dss_clear = _dss_exec({"op": "clear", "working_dir": str(_dss)})
        print(f"### dead_symbol_scan clear: success={_dss_clear.get('success')} "
              f"dead={_dss_clear.get('symbol_count')}")
        dispatch(services, agent_id, {"command": "close", "tab_id": _dss_open.get("tab_id", "")})

        # 5g4c-5. error_path_audit: read-only AST error-path coverage auditor ->
        # raise/except/finally vs pytest/unittest raises tests, READ context, hand-off.
        _epa = work / "error_path_fixtures"
        (_epa / "src").mkdir(parents=True, exist_ok=True)
        for _d in ("tests_happy", "tests_py", "tests_u", "syntax", "empty"):
            (_epa / _d).mkdir(parents=True, exist_ok=True)
        (_epa / "src" / "mod.py").write_text(
            "def f(x):\n"
            "    if x < 0:\n"
            "        raise ValueError('bad')\n"
            "    return x\n\n"
            "def g(x):\n"
            "    try:\n"
            "        return x\n"
            "    except OSError:\n"
            "        return 0\n"
            "    finally:\n"
            "        pass\n\n"
            "def h(x):\n"
            "    raise RuntimeError('boom')\n"
        )
        (_epa / "tests_happy" / "test_mod.py").write_text(
            "from mod import f\n\n"
            "def test_f():\n    assert f(1) == 1\n"
        )
        (_epa / "tests_py" / "test_mod.py").write_text(
            "import pytest\nfrom mod import f\n\n"
            "def test_f_raises():\n    with pytest.raises(ValueError):\n        f(-1)\n"
        )
        (_epa / "tests_u" / "test_mod.py").write_text(
            "import unittest\nfrom mod import f\n\n"
            "def test_f_raises_u():\n    assertRaises(ValueError, f, -1)\n"
        )
        (_epa / "syntax" / "good.py").write_text("def fine():\n    return 1\n")
        (_epa / "syntax" / "broken.py").write_text("def broken(:\n    pass\n")

        _epa_open = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "open", "app_id": "error_path_audit", "tab_label": "Audit", "params": {}})
            if r.get("command") == "open")
        _epa_ctx0 = next(r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                         if r.get("type") == "context")
        show("error_path_audit tab (not executed)", "\n".join(
            line for line in _epa_ctx0.splitlines()
            if "[error_path_audit]" in line or "Not executed yet" in line
        ) or "(no error_path_audit lines found)", 6)

        def _epa_exec(action):
            return next(r["data"] for r in dispatch(
                services, agent_id,
                {"command": "execute", "app_id": "error_path_audit", "tab_label": "Audit",
                 "action": action})
                if r.get("command") == "execute")

        _epa_base = {"source_paths": str(_epa / "src"), "working_dir": str(_epa)}
        _epa_happy = _epa_exec(dict(_epa_base, test_paths=str(_epa / "tests_happy")))
        print(f"### error_path_audit happy-only: open={_epa_open['status']} "
              f"success={_epa_happy.get('success')} src={_epa_happy.get('source_files')} "
              f"tests={_epa_happy.get('test_files')} symbols={_epa_happy.get('symbol_count')} "
              f"errpaths={_epa_happy.get('error_path_count')} covered={_epa_happy.get('covered_count')} "
              f"untested={_epa_happy.get('untested_count')} pct={_epa_happy.get('coverage_pct')}")
        print(f"### error_path_audit happy rows: "
              f"{[(r['symbol'], r['covered'], r['error_kinds']) for r in _epa_happy.get('rows', [])]}")
        print(f"### error_path_audit scaffold={_epa_happy.get('scaffold_params')}")

        _epa_py = _epa_exec(dict(_epa_base, test_paths=str(_epa / "tests_py"), framework="pytest"))
        print(f"### error_path_audit pytest-raises: covered={_epa_py.get('covered_count')} "
              f"untested={_epa_py.get('untested_count')} pct={_epa_py.get('coverage_pct')} "
              f"rows={[(r['symbol'], r['covered'], r['evidence']) for r in _epa_py.get('rows', [])]}")

        _epa_u_on = _epa_exec(dict(_epa_base, test_paths=str(_epa / "tests_u"), framework="unittest"))
        _epa_u_off = _epa_exec(dict(_epa_base, test_paths=str(_epa / "tests_u"), framework="pytest"))
        print(f"### error_path_audit framework filter: unittest covered={_epa_u_on.get('covered_count')} "
              f"| pytest covered={_epa_u_off.get('covered_count')} "
              f"f_status_u={[r['covered'] for r in _epa_u_on.get('rows', []) if r['symbol'] == 'f']}")

        _epa_outside = _epa_exec(dict(_epa_base, source_paths="/etc/passwd",
                                      test_paths=str(_epa / "tests_py")))
        print(f"### error_path_audit outside path: success={_epa_outside.get('success')} "
              f"error={_epa_outside.get('error')!r}")
        _epa_syntax = _epa_exec({"source_paths": str(_epa / "syntax"),
                                 "test_paths": str(_epa / "empty"), "working_dir": str(_epa)})
        print(f"### error_path_audit syntax+no-tests: success={_epa_syntax.get('success')} "
              f"issues={_epa_syntax.get('issues')}")
        _epa_cap = _epa_exec(dict(_epa_base, test_paths=str(_epa / "tests_py"),
                                  max_symbols=1, max_rows=1, max_chars=20))
        print(f"### error_path_audit caps: success={_epa_cap.get('success')} "
              f"rows={len(_epa_cap.get('rows', []))} truncated={_epa_cap.get('truncated')}")
        _epa_clear = _epa_exec(dict(_epa_base, op="clear"))
        print(f"### error_path_audit clear: success={_epa_clear.get('success')} "
              f"op={_epa_clear.get('op')} symbols={_epa_clear.get('symbol_count')}")
        _epa_final = _epa_exec(dict(_epa_base, test_paths=str(_epa / "tests_py"), framework="pytest"))

        _epa_ctx = next(r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                        if r.get("type") == "context")
        show("error_path_audit tab in context", "\n".join(
            line for line in _epa_ctx.splitlines()
            if "HARNESS" not in line and "YOU:" not in line
            and ("[error_path_audit]" in line or "Symbols:" in line
                 or " [covered]" in line or " [untested]" in line or " Next:" in line)
        ) or "(no error_path_audit lines found)", 16)
        _epa_tabs = next(r["data"] for r in dispatch(services, agent_id, {"command": "tabs"})
                         if r.get("command") == "tabs")
        print(f"### error_path_audit single tab: audit_tabs="
              f"{len([t for t in _epa_tabs if t.get('app_id') == 'error_path_audit'])}")
        dispatch(services, agent_id, {"command": "close", "tab_id": _epa_open.get("tab_id", "")})

        # 5g4c-6. test_selector: read-only change-to-test mapper -> map changed
        # paths to candidate tests, READ context, hand-off command, guard rails.
        _tsel = work / "test_selector_fixtures"
        _tsel.mkdir(parents=True, exist_ok=True)
        (_tsel / "tests").mkdir(parents=True, exist_ok=True)
        (_tsel / "calc.py").write_text("def add(a, b):\n    return a + b\n")
        (_tsel / "test_calc.py").write_text(
            "from calc import add\n\n"
            "def test_add():\n    assert add(1, 2) == 3\n"
        )
        (_tsel / "tests" / "test_indirect.py").write_text(
            "from calc.helpers import something\n\n"
            "def test_indirect():\n    assert something()\n"
        )

        _tsel_open = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "open", "app_id": "test_selector", "tab_label": "Selector", "params": {}})
            if r.get("command") == "open")
        _tsel_ctx0 = next(r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                          if r.get("type") == "context")
        show("test_selector tab (not executed)", "\n".join(
            line for line in _tsel_ctx0.splitlines()
            if "[test_selector]" in line or 'Not executed yet. Execute with {"paths"' in line
        ) or "(no test_selector lines found)", 6)

        def _tsel_exec(action):
            return next(r["data"] for r in dispatch(
                services, agent_id,
                {"command": "execute", "app_id": "test_selector", "tab_label": "Selector",
                 "action": action})
                if r.get("command") == "execute")

        _tsel_base = {"working_dir": str(_tsel)}
        _tsel_map = _tsel_exec(dict(_tsel_base, paths=["calc.py"]))
        print(f"### test_selector map: open={_tsel_open['status']} "
              f"success={_tsel_map.get('success')} sources={_tsel_map.get('source_count')} "
              f"tests={_tsel_map.get('test_count')} unmapped={_tsel_map.get('unmapped_sources')}")
        print(f"### test_selector rows: "
              f"{[(r['path'], r['reasons'], r['sources']) for r in _tsel_map.get('tests', [])]}")
        print(f"### test_selector command={_tsel_map.get('command_hint')!r}")

        _tsel_missing = _tsel_exec(dict(_tsel_base, paths=["missing_module.py"]))
        print(f"### test_selector missing source: success={_tsel_missing.get('success')} "
              f"tests={_tsel_missing.get('test_count')} "
              f"unmapped={_tsel_missing.get('unmapped_sources')}")

        _tsel_outside = _tsel_exec(dict(_tsel_base, paths=["/etc/passwd"]))
        print(f"### test_selector outside path: success={_tsel_outside.get('success')} "
              f"error={_tsel_outside.get('error')!r}")

        _tsel_no_hints = _tsel_exec(dict(_tsel_base, paths=["calc.py"], import_hints=False))
        print(f"### test_selector import_hints=false: paths={_tsel_no_hints.get('test_paths')}")

        _tsel_cap = _tsel_exec(dict(_tsel_base, paths=["calc.py"], max_files=1))
        print(f"### test_selector max_files=1: success={_tsel_cap.get('success')} "
              f"truncated={_tsel_cap.get('truncated')}")

        _tsel_empty = _tsel_exec(dict(_tsel_base, paths=[]))
        print(f"### test_selector empty paths: success={_tsel_empty.get('success')} "
              f"error={_tsel_empty.get('error')!r}")

        _tsel_scan = _tsel_exec(dict(_tsel_base, op="scan"))
        print(f"### test_selector scan: success={_tsel_scan.get('success')} "
              f"tests={_tsel_scan.get('test_count')} paths={_tsel_scan.get('test_paths')}")

        _tsel_clear = _tsel_exec(dict(_tsel_base, op="clear"))
        print(f"### test_selector clear: success={_tsel_clear.get('success')} "
              f"op={_tsel_clear.get('op')} tests={_tsel_clear.get('test_count')}")

        _tsel_final = _tsel_exec(dict(_tsel_base, paths=["calc.py"]))

        _tsel_ctx = next(r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                         if r.get("type") == "context")
        show("test_selector tab in context", "\n".join(
            line for line in _tsel_ctx.splitlines()
            if "HARNESS" not in line and "YOU:" not in line
            and ("[test_selector]" in line or ".py <- " in line
                 or "Run: python -m pytest" in line or "unmapped:" in line)
        ) or "(no test_selector lines found)", 16)
        _tsel_tabs = next(r["data"] for r in dispatch(services, agent_id, {"command": "tabs"})
                          if r.get("command") == "tabs")
        print(f"### test_selector single tab: selector_tabs="
              f"{len([t for t in _tsel_tabs if t.get('app_id') == 'test_selector'])}")
        dispatch(services, agent_id, {"command": "close", "tab_id": _tsel_open.get("tab_id", "")})

        # 5g4c-2. test_scaffold: read-only deterministic test-skeleton generator
        # -> inert pytest/unittest code with TODO placeholders + write_params, then READ context.
        _tsc_code_json = (
            '[{"name":"normalize","signature":"def normalize(s)","params":["s"],'
            '"kind":"function","file":"mod.py","line":1},'
            '{"name":"add","signature":"def add(a, b=2)","kind":"function",'
            '"file":"mod.py","line":5}]'
        )

        def _tsc_exec(action):
            return next(r["data"] for r in dispatch(
                services, agent_id,
                {"command": "execute", "app_id": "test_scaffold", "tab_label": "Scaffold",
                 "action": action})
                if r.get("command") == "execute")

        _tsc_open = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "open", "app_id": "test_scaffold", "tab_label": "Scaffold", "params": {}})
            if r.get("command") == "open")
        _tsc_ctx0 = next(r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                         if r.get("type") == "context")
        show("test_scaffold tab (not executed)", "\n".join(
            line for line in _tsc_ctx0.splitlines()
            if "[test_scaffold]" in line or "Not executed yet" in line
        ) or "(no test_scaffold lines found)", 6)

        _tsc_scaffold = _tsc_exec({"code_json": _tsc_code_json, "framework": "pytest"})
        _tsc_funcs = [ln.strip() for ln in _tsc_scaffold.get("test_code", "").splitlines()
                      if ln.strip().startswith("def test_")]
        print(f"### test_scaffold scaffold: open={_tsc_open['status']} success={_tsc_scaffold.get('success')} "
              f"symbols={_tsc_scaffold.get('symbol_count')} cases={_tsc_scaffold.get('case_count')} "
              f"funcs={_tsc_funcs} truncated={_tsc_scaffold.get('truncated')}")
        print(f"### test_scaffold placeholders: todo={'TODO: expected' in _tsc_scaffold.get('test_code','')} "
              f"none={'None' in _tsc_scaffold.get('test_code','')} "
              f"boundary={'[]' in _tsc_scaffold.get('test_code','')} "
              f"raises={'pytest.raises' in _tsc_scaffold.get('test_code','')} "
              f"coverage={_tsc_scaffold.get('coverage_hint')!r} "
              f"write={_tsc_scaffold.get('write_params','')[:80]!r}")

        _tsc_uni = _tsc_exec({"code_json": _tsc_code_json, "framework": "unittest"})
        _tsc_class = [ln.strip() for ln in _tsc_uni.get("test_code", "").splitlines()
                      if ln.strip().startswith("class ")]
        print(f"### test_scaffold unittest: success={_tsc_uni.get('success')} classes={_tsc_class} "
              f"assertRaises={'assertRaises' in _tsc_uni.get('test_code','')} "
              f"assertEqual={'assertEqual' in _tsc_uni.get('test_code','')}")

        _tsc_happy = _tsc_exec({"code_json": _tsc_code_json, "cases": ["happy"]})
        print(f"### test_scaffold happy-only: success={_tsc_happy.get('success')} "
              f"cases={[c['case'] for c in _tsc_happy.get('cases', [])]} "
              f"coverage={_tsc_happy.get('coverage_hint')!r}")

        _tsc_single = _tsc_exec({"symbol": "f", "signature": "def f(a, b=2)"})
        print(f"### test_scaffold single symbol: success={_tsc_single.get('success')} "
              f"symbols={_tsc_single.get('symbol_count')} cases={_tsc_single.get('case_count')} "
              f"first={_tsc_single.get('cases', [{}])[0].get('code', '').splitlines()[:3]}")

        for _tsc_label, _tsc_action in (
            ("bad_json", {"code_json": "not json"}),
            ("bad_object", {"code_json": '{"name":"f"}'}),
            ("missing_name", {"code_json": '[{"signature":"def f()"}]'}),
            ("bad_framework", {"code_json": _tsc_code_json, "framework": "nose"}),
            ("bad_case", {"code_json": _tsc_code_json, "cases": ["fuzz"]}),
            ("no_input", {}),
        ):
            _tsc_bad = _tsc_exec(_tsc_action)
            print(f"### test_scaffold {_tsc_label}: success={_tsc_bad.get('success')} "
                  f"error={_tsc_bad.get('error')!r}")

        _tsc_cap_sym = _tsc_exec({"code_json": _tsc_code_json, "max_symbols": 1})
        _tsc_cap_case = _tsc_exec({"code_json": _tsc_code_json, "max_cases": 1})
        _tsc_cap_chars = _tsc_exec({"code_json": _tsc_code_json, "max_chars": 80})
        print(f"### test_scaffold caps: sym(symbols={_tsc_cap_sym.get('symbol_count')},trunc={_tsc_cap_sym.get('truncated')}) "
              f"case(cases={_tsc_cap_case.get('case_count')},trunc={_tsc_cap_case.get('truncated')}) "
              f"chars(maxcode={max((len(c.get('code','')) for c in _tsc_cap_chars.get('cases', [])), default=0)},"
              f"trunc={_tsc_cap_chars.get('truncated')})")

        _tsc_ctx = next(r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                        if r.get("type") == "context")
        show("test_scaffold tab in context", "\n".join(
            line for line in _tsc_ctx.splitlines()
            if (("[test_scaffold]" in line or "Scaffold" in line)
                and "HARNESS" not in line and "YOU:" not in line)
            or "Coverage:" in line or "Write:" in line or "Symbols:" in line
            or (line.strip()[:2] in ("1.", "2.", "3.", "4.") and "/" in line)
        ) or "(no test_scaffold lines found)", 20)
        _tsc_tabs = next(r["data"] for r in dispatch(services, agent_id, {"command": "tabs"})
                         if r.get("command") == "tabs")
        print(f"### test_scaffold single tab: scaffold_tabs={len([t for t in _tsc_tabs if t.get('app_id') == 'test_scaffold'])}")
        _tsc_clear = _tsc_exec({"op": "clear"})
        print(f"### test_scaffold clear: success={_tsc_clear.get('success')} "
              f"cases={_tsc_clear.get('case_count')} code={_tsc_clear.get('test_code')!r}")

        # 5g4d. scope_guard: read-only named-scope change gate -> classify each
        # diff path in/out of scope with a clean flag + focus hint, then READ context.
        _sg_diff_in = (
            "diff --git a/apps/git/handler.py b/apps/git/handler.py\n"
            "--- a/apps/git/handler.py\n"
            "+++ b/apps/git/handler.py\n"
            "@@ -1,2 +1,3 @@\n"
            " def run():\n"
            "+    return 1\n"
            "diff --git a/tests/test_git.py b/tests/test_git.py\n"
            "--- a/tests/test_git.py\n"
            "+++ b/tests/test_git.py\n"
            "@@ -0,0 +1,1 @@\n"
            "+def test_git():\n"
        )
        _sg_open = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "open", "app_id": "scope_guard", "tab_label": "Scope",
             "params": {}})
            if r.get("command") == "open")
        _sg_ctx0 = next(r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                        if r.get("type") == "context")
        show("scope_guard tab (not executed)", "\n".join(
            line for line in _sg_ctx0.splitlines()
            if "[scope_guard]" in line or "Not executed yet" in line
        ) or "(no scope_guard lines found)", 6)
        _sg_define = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "scope_guard", "tab_label": "Scope",
             "action": {"op": "define", "scope_id": "fix",
                        "allow_globs": ["apps/**", "tests/**"]}})
            if r.get("command") == "execute")
        print(f"### scope_guard define: open={_sg_open['status']} success={_sg_define.get('success')} "
              f"scope={_sg_define.get('scope_id')} allow={_sg_define.get('allow_globs')} "
              f"deny={_sg_define.get('deny_globs')}")
        _sg_clean = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "scope_guard", "tab_label": "Scope",
             "action": {"op": "check", "scope_id": "fix", "text": _sg_diff_in}})
            if r.get("command") == "execute")
        print(f"### scope_guard clean check: success={_sg_clean.get('success')} "
              f"clean={_sg_clean.get('clean')} files={_sg_clean.get('changed_count')} "
              f"in={_sg_clean.get('in_scope_count')} out={_sg_clean.get('out_scope_count')} "
              f"rules={[f['rule'] for f in _sg_clean.get('findings', [])]}")
        _sg_dirty_diff = _sg_diff_in + (
            "diff --git a/out/scratch.txt b/out/scratch.txt\n"
            "--- a/out/scratch.txt\n"
            "+++ b/out/scratch.txt\n"
            "@@ -0,0 +1,1 @@\n"
            "+scratch\n"
            "diff --git a/build/cache.pyc b/build/cache.pyc\n"
            "--- a/build/cache.pyc\n"
            "+++ b/build/cache.pyc\n"
            "@@ -0,0 +1,1 @@\n"
            "+BYTECODE\n"
        )
        _sg_dirty = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "scope_guard", "tab_label": "Scope",
             "action": {"op": "check", "scope_id": "fix", "text": _sg_dirty_diff}})
            if r.get("command") == "execute")
        print(f"### scope_guard out-of-scope: success={_sg_dirty.get('success')} "
              f"clean={_sg_dirty.get('clean')} out={_sg_dirty.get('out_scope_count')} "
              f"out_paths={_sg_dirty.get('out_paths')} "
              f"rows={[(f['path'], f['rule']) for f in _sg_dirty.get('findings', [])]} "
              f"hint={_sg_dirty.get('focus_hint')!r}")
        _sg_trav = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "scope_guard", "tab_label": "Scope",
             "action": {"op": "check", "scope_id": "fix", "text": (
                 "diff --git a/../../etc/passwd b/../../etc/passwd\n"
                 "+++ b/../../etc/passwd\n"
                 "@@ -0,0 +1,1 @@\n"
                 "+x\n"
                 "--- a/tmp/x\n"
                 "+++ b//tmp/x\n"
                 "@@ -0,0 +1,1 @@\n"
                 "+y\n")}})
            if r.get("command") == "execute")
        print(f"### scope_guard traversal: success={_sg_trav.get('success')} "
              f"clean={_sg_trav.get('clean')} "
              f"rows={[(f['path'], f['rule']) for f in _sg_trav.get('findings', [])]}")
        _sg_loose_def = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "scope_guard", "tab_label": "Scope",
             "action": {"op": "define", "scope_id": "loose",
                        "allow_globs": [], "deny_globs": []}})
            if r.get("command") == "execute")
        _sg_loose = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "scope_guard", "tab_label": "Scope",
             "action": {"op": "check", "scope_id": "loose", "text": _sg_diff_in}})
            if r.get("command") == "execute")
        print(f"### scope_guard no-globs scope: define={_sg_loose_def.get('success')} "
              f"clean={_sg_loose.get('clean')} "
              f"rules={[f['rule'] for f in _sg_loose.get('findings', [])]}")
        _sg_file = work / "change.diff"
        _sg_file.write_text(_sg_dirty_diff)
        _sg_path = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "scope_guard", "tab_label": "Scope",
             "action": {"op": "check", "scope_id": "fix", "path": str(_sg_file)}})
            if r.get("command") == "execute")
        print(f"### scope_guard file: success={_sg_path.get('success')} "
              f"source={_sg_path.get('source')} out={_sg_path.get('out_scope_count')}")
        _sg_outside = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "scope_guard", "tab_label": "Scope",
             "action": {"op": "check", "scope_id": "fix", "path": "/etc/passwd"}})
            if r.get("command") == "execute")
        print(f"### scope_guard outside path: success={_sg_outside.get('success')} "
              f"error={_sg_outside.get('error')!r}")
        _sg_junk = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "scope_guard", "tab_label": "Scope",
             "action": {"op": "check", "text": "just some prose"}})
            if r.get("command") == "execute")
        print(f"### scope_guard junk: success={_sg_junk.get('success')} "
              f"error={_sg_junk.get('error')!r}")
        _sg_list = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "scope_guard", "tab_label": "Scope",
             "action": {"op": "list"}})
            if r.get("command") == "execute")
        print(f"### scope_guard list: scopes={[s['scope_id'] for s in _sg_list.get('scopes', [])]}")
        _sg_cap = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "scope_guard", "tab_label": "Scope",
             "action": {"op": "check", "scope_id": "fix", "text": _sg_dirty_diff, "max_findings": 1}})
            if r.get("command") == "execute")
        print(f"### scope_guard caps: success={_sg_cap.get('success')} "
              f"findings={len(_sg_cap.get('findings', []))} truncated={_sg_cap.get('truncated')}")
        _sg_ctx = next(r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                       if r.get("type") == "context")
        show("scope_guard tab in context", "\n".join(
            line for line in _sg_ctx.splitlines()
            if "[scope_guard]" in line or "Scope" in line or "Clean:" in line
            or "out/" in line
        ) or "(no scope_guard lines found)", 16)
        _sg_tabs = next(r["data"] for r in dispatch(services, agent_id, {"command": "tabs"})
                        if r.get("command") == "tabs")
        print(f"### scope_guard single tab: scope_tabs={len([t for t in _sg_tabs if t.get('app_id') == 'scope_guard'])}")
        dispatch(services, agent_id,
                 {"command": "execute", "app_id": "scope_guard", "tab_label": "Scope",
                  "action": {"op": "clear", "scope_id": "fix"}})
        _sg_clear = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "scope_guard", "tab_label": "Scope",
             "action": {"op": "list"}})
            if r.get("command") == "execute")
        print(f"### scope_guard after clear: scopes={[s['scope_id'] for s in _sg_clear.get('scopes', [])]}")

        # 5g5. traceback_explain: read-only traceback parser -> exception + ordered
        # frames with path-guarded source + focus + read_params, then READ context.
        _tb_py = work / "crash.py"
        _tb_py.write_text(
            "def inner():\n"
            "    raise ValueError('bad input')\n"
            "\n"
            "\n"
            "def outer():\n"
            "    inner()\n"
            "\n"
            "\n"
            "outer()\n"
        )
        _tb_proc = _subprocess.run(["python3", str(_tb_py)], capture_output=True, text=True)
        _tb_text = _tb_proc.stderr.strip()
        _tb_open = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "open", "app_id": "traceback_explain", "tab_label": "Explain",
             "params": {}})
            if r.get("command") == "open")
        _tb_ctx0 = next(r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                        if r.get("type") == "context")
        show("traceback_explain tab (not executed)", "\n".join(
            line for line in _tb_ctx0.splitlines()
            if "[traceback_explain]" in line or "Not executed yet" in line
        ) or "(no traceback_explain lines found)", 6)
        _tb_parsed = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "traceback_explain", "tab_label": "Explain",
             "action": {"text": _tb_text}})
            if r.get("command") == "execute")
        print(f"### traceback_explain parse: open={_tb_open['status']} "
              f"success={_tb_parsed.get('success')} type={_tb_parsed.get('exception_type')!r} "
              f"msg={_tb_parsed.get('exception_message')!r} frames={_tb_parsed.get('frame_count')} "
              f"focus={(_tb_parsed.get('focus') or {}).get('file', '').split('/')[-1]}:"
              f"{(_tb_parsed.get('focus') or {}).get('line')} "
              f"read_params={_tb_parsed.get('read_params')}")
        _tb_focus1 = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "traceback_explain",
             "action": {"text": _tb_text, "focus_index": 1}})
            if r.get("command") == "execute")
        print(f"### traceback_explain focus_index=1: success={_tb_focus1.get('success')} "
              f"focus_line={(_tb_focus1.get('focus') or {}).get('line')} "
              f"func={(_tb_focus1.get('focus') or {}).get('func')!r}")
        _tb_log = work / "fail.log"
        _tb_log.write_text(_tb_text)
        _tb_file = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "traceback_explain",
             "action": {"path": str(_tb_log)}})
            if r.get("command") == "execute")
        print(f"### traceback_explain file: success={_tb_file.get('success')} "
              f"type={_tb_file.get('exception_type')!r} frames={_tb_file.get('frame_count')}")
        _tb_outside = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "traceback_explain",
             "action": {"path": "/etc/passwd"}})
            if r.get("command") == "execute")
        print(f"### traceback_explain outside path: success={_tb_outside.get('success')} "
              f"error={_tb_outside.get('error')!r}")
        _tb_junk = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "traceback_explain",
             "action": {"text": "no traceback here"}})
            if r.get("command") == "execute")
        print(f"### traceback_explain junk: success={_tb_junk.get('success')} "
              f"error={_tb_junk.get('error')!r}")
        _tb_cap = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "traceback_explain",
             "action": {"text": _tb_text, "max_frames": 2}})
            if r.get("command") == "execute")
        print(f"### traceback_explain caps: success={_tb_cap.get('success')} "
              f"frames={_tb_cap.get('frame_count')} truncated={_tb_cap.get('truncated')}")
        _tb_unreadable = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "traceback_explain",
             "action": {"text": ('Traceback (most recent call last):\n'
                                 '  File "/etc/passwd", line 1, in boom\n'
                                 'ValueError: bad')}})
            if r.get("command") == "execute")
        print(f"### traceback_explain unreadable frame: success={_tb_unreadable.get('success')} "
              f"skipped={[f.get('skipped') for f in _tb_unreadable.get('frames', [])]}")
        _tb_ctx = next(r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                       if r.get("type") == "context")
        show("traceback_explain tab in context", "\n".join(
            line for line in _tb_ctx.splitlines()
            if "[traceback_explain]" in line or "Explain" in line or "Frames:" in line
            or "ValueError" in line or "crash.py" in line
        ) or "(no traceback_explain lines found)", 16)

        # 5g5b. bug_repro: read-only reproduction-sketch builder -> AST focus, stub
        # inference, inert repro snippet + ready-to-paste hand-off params; READ context.
        import json as _br_json
        _br_src = (
            "def inner(value):\n"
            "    return int(value)\n"
        )
        _br_tb = _br_json.dumps({
            "exception_type": "ValueError", "message": "bad input 'x'",
            "frames": [
                {"file": "crash.py", "line": 1, "func": "outer"},
                {"file": "crash.py", "line": 4, "func": "inner"},
            ],
            "focus_index": -1,
        })
        _br_open = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "open", "app_id": "bug_repro", "tab_label": "Repro",
             "params": {}})
            if r.get("command") == "open")
        _br_ctx0 = next(r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                        if r.get("type") == "context")
        show("bug_repro tab (not executed)", "\n".join(
            line for line in _br_ctx0.splitlines()
            if "[bug_repro]" in line or "Not executed yet" in line
        ) or "(no bug_repro lines found)", 6)
        _br_val = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "bug_repro", "tab_label": "Repro",
             "action": {"traceback_json": _br_tb, "source": _br_src}})
            if r.get("command") == "execute")
        print(f"### bug_repro ValueError: open={_br_open['status']} "
              f"success={_br_val.get('success')} type={_br_val.get('exception_type')!r} "
              f"focus={_br_val.get('focus')!r} ready={_br_val.get('ready')} "
              f"stubs={_br_val.get('stubs')} needs={len(_br_val.get('needs', []))} "
              f"truncated={_br_val.get('truncated')}")
        print(f"### bug_repro repro code:\n{_br_val.get('code')}")
        _br_ctx_val = next(r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                           if r.get("type") == "context")
        show("bug_repro tab in context (after build)", "\n".join(
            line for line in _br_ctx_val.splitlines()
            if "[bug_repro]" in line or "Exception:" in line or "Failing:" in line
            or "Ready:" in line or "Repro:" in line
        ) or "(no bug_repro lines found)", 12)
        # Hand-off proof: run the emitted sketch through python_sandbox and READ
        # that it reproduces the same ValueError (sandbox_params carries confirm).
        _br_handoff = _br_json.loads(_br_val["sandbox_params"])
        _br_replay = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "python_sandbox", "action": _br_handoff})
            if r.get("command") == "execute")
        print(f"### bug_repro -> python_sandbox hand-off: success={_br_replay.get('success')} "
              f"exit={_br_replay.get('exit_code')} "
              f"stdout={_br_replay.get('stdout', '').strip().splitlines()[-1:]}")
        _br_src_idx = (
            "def get(items):\n"
            "    return items[3]\n"
        )
        _br_tb_idx = _br_json.dumps({
            "exception_type": "IndexError", "message": "list index out of range",
            "frames": [{"file": "c.py", "line": 2, "func": "get"}],
        })
        _br_idx = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "bug_repro",
             "action": {"traceback_json": _br_tb_idx, "source": _br_src_idx}})
            if r.get("command") == "execute")
        print(f"### bug_repro IndexError: success={_br_idx.get('success')} "
              f"stubs={_br_idx.get('stubs')} ready={_br_idx.get('ready')} "
              f"shrink={_br_idx.get('shrink_hints')}")
        _br_src_need = (
            "def mystery(unknown_arg):\n"
            "    return int(unknown_arg)\n"
        )
        _br_tb_need = _br_json.dumps({
            "exception_type": "ValueError", "message": "invalid",
            "frames": [{"file": "c.py", "line": 2, "func": "mystery"}],
        })
        _br_need = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "bug_repro",
             "action": {"traceback_json": _br_tb_need, "source": _br_src_need}})
            if r.get("command") == "execute")
        print(f"### bug_repro needs: success={_br_need.get('success')} "
              f"ready={_br_need.get('ready')} needs={_br_need.get('needs')} "
              f"sandbox_params={_br_need.get('sandbox_params')!r}")
        _br_file = work / "bug_repro_src.py"
        _br_file.write_text(
            "# helper module\n\n\n"
            "def inner(value):\n    return int(value)\n\n\n"
            + "".join(f"filler_{i} = {i}\n" for i in range(20))
        )
        _br_path = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "bug_repro",
             "action": {"traceback_json": _br_tb, "path": str(_br_file)}})
            if r.get("command") == "execute")
        print(f"### bug_repro path read: success={_br_path.get('success')} "
              f"focus={_br_path.get('focus')!r} ready={_br_path.get('ready')}")
        _br_outside = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "bug_repro",
             "action": {"traceback_json": _br_tb, "path": "/etc/passwd"}})
            if r.get("command") == "execute")
        print(f"### bug_repro outside path: success={_br_outside.get('success')} "
              f"error={_br_outside.get('error')!r}")
        _br_focus0 = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "bug_repro",
             "action": {"traceback_json": _br_tb, "source": _br_src, "focus_index": 0}})
            if r.get("command") == "execute")
        print(f"### bug_repro focus_index=0: success={_br_focus0.get('success')} "
              f"focus={_br_focus0.get('focus')!r}")
        _br_pytest = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "bug_repro",
             "action": {"traceback_json": _br_tb, "source": _br_src, "style": "pytest"}})
            if r.get("command") == "execute")
        print(f"### bug_repro pytest: success={_br_pytest.get('success')} "
              f"raises={'pytest.raises' in _br_pytest.get('code', '')} "
              f"scaffold_params={_br_pytest.get('scaffold_params')}")
        for _br_label, _br_action in (
            ("bad json", {"traceback_json": "not json"}),
            ("no line", {"exception_type": "ValueError"}),
            ("bad style", {"traceback_json": _br_tb, "source": _br_src, "style": "nope"}),
            ("syntax error", {"traceback_json": _br_tb, "source": "def broken(:\n"}),
        ):
            _br_bad = next(r["data"] for r in dispatch(
                services, agent_id,
                {"command": "execute", "app_id": "bug_repro", "action": _br_action})
                if r.get("command") == "execute")
            print(f"### bug_repro {_br_label}: success={_br_bad.get('success')} "
                  f"error={_br_bad.get('error')!r}")
        _br_cap = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "bug_repro",
             "action": {"traceback_json": _br_tb, "path": str(_br_file), "max_source_lines": 3}})
            if r.get("command") == "execute")
        print(f"### bug_repro caps: success={_br_cap.get('success')} "
              f"truncated={_br_cap.get('truncated')}")
        _br_clear = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "bug_repro", "tab_label": "Repro",
             "action": {"op": "clear"}})
            if r.get("command") == "execute")
        print(f"### bug_repro clear: success={_br_clear.get('success')} op={_br_clear.get('op')}")
        _br_ctx = next(r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                       if r.get("type") == "context")
        show("bug_repro tab in context", "\n".join(
            line for line in _br_ctx.splitlines()
            if "[bug_repro]" in line or "Repro" in line or "Exception:" in line
            or "Failing:" in line or "Ready:" in line
        ) or "(no bug_repro lines found)", 12)
        _br_tabs = next(r["data"] for r in dispatch(services, agent_id, {"command": "tabs"})
                        if r.get("command") == "tabs")
        print(f"### bug_repro single tab: repro_tabs="
              f"{len([t for t in _br_tabs if t.get('app_id') == 'bug_repro'])}")

        # 5g5c. assertion_audit: read-only AST test-quality gate -> classify test_*
        # functions by assertion strength (no_assert/placeholder/trivial/broad_raises/
        # ok), never execute the parsed source; READ context.
        import json as _aa_json
        _aa_open = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "open", "app_id": "assertion_audit", "tab_label": "Audit",
             "params": {}})
            if r.get("command") == "open")
        _aa_ctx0 = next(r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                        if r.get("type") == "context")
        show("assertion_audit tab (not executed)", "\n".join(
            line for line in _aa_ctx0.splitlines()
            if "[assertion_audit]" in line or "Not executed yet" in line
        ) or "(no assertion_audit lines found)", 6)
        _aa_ok = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "assertion_audit", "tab_label": "Audit",
             "action": {"source": "def add(a, b):\n    return a + b\n\ndef test_add():\n    assert add(1, 2) == 3\n"}})
            if r.get("command") == "execute")
        print(f"### assertion_audit ok: open={_aa_open['status']} "
              f"success={_aa_ok.get('success')} tests={_aa_ok.get('tests_scanned')} "
              f"trustworthy={_aa_ok.get('trustworthy')} ok={_aa_ok.get('ok_count')} "
              f"rows={[(r['test'], r['verdict'], r['assertions']) for r in _aa_ok.get('rows', [])]} "
              f"hints={(bool(_aa_ok.get('read_params')), bool(_aa_ok.get('scaffold_params')))}")
        _aa_ctx_ok = next(r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                          if r.get("type") == "context")
        show("assertion_audit tab in context (ok)", "\n".join(
            line for line in _aa_ctx_ok.splitlines()
            if "[assertion_audit]" in line or "Trustworthy:" in line
            or "✓" in line or "✗" in line
        ) or "(no assertion_audit lines found)", 10)
        _aa_noassert = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "assertion_audit",
             "action": {"source": "def test_blank():\n    pass\n\ndef test_call():\n    add(1, 2)\n"}})
            if r.get("command") == "execute")
        print(f"### assertion_audit no_assert: success={_aa_noassert.get('success')} "
              f"tests={_aa_noassert.get('tests_scanned')} trustworthy={_aa_noassert.get('trustworthy')} "
              f"no_assert={_aa_noassert.get('no_assert_count')} "
              f"rows={[(r['test'], r['verdict']) for r in _aa_noassert.get('rows', [])]} "
              f"read_params={_aa_noassert.get('read_params')!r}")
        _aa_trivial = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "assertion_audit",
             "action": {"source": (
                 "def test_true():\n    assert True\n"
                 "def test_self():\n    x = 1\n    assert x == x\n"
                 "def test_lit():\n    assert 1\n")}})
            if r.get("command") == "execute")
        print(f"### assertion_audit trivial: success={_aa_trivial.get('success')} "
              f"trivial={_aa_trivial.get('trivial_count')} "
              f"rows={[(r['test'], r['verdict'], r['reason']) for r in _aa_trivial.get('rows', [])]}")
        _aa_ph = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "assertion_audit",
             "action": {"source": (
                 "def test_add_happy():\n    # TODO: arrange inputs for add\n"
                 "    result = add(1, 2)\n    assert result == TODO  # TODO: expected\n")}})
            if r.get("command") == "execute")
        print(f"### assertion_audit placeholder: success={_aa_ph.get('success')} "
              f"placeholders={_aa_ph.get('placeholder_count')} "
              f"rows={[(r['test'], r['verdict'], r['issues']) for r in _aa_ph.get('rows', [])]} "
              f"scaffold_params={_aa_ph.get('scaffold_params')}")
        _aa_raises = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "assertion_audit",
             "action": {"source": (
                 "import pytest\n"
                 "def test_broad():\n    with pytest.raises(Exception):\n        int('x')\n"
                 "def test_concrete():\n    with pytest.raises(ValueError):\n        int('x')\n")}})
            if r.get("command") == "execute")
        print(f"### assertion_audit raises: success={_aa_raises.get('success')} "
              f"broad={_aa_raises.get('broad_raises_count')} ok={_aa_raises.get('ok_count')} "
              f"rows={[(r['test'], r['verdict']) for r in _aa_raises.get('rows', [])]}")
        _aa_unittest = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "assertion_audit",
             "action": {"source": (
                 "import unittest\nclass T(unittest.TestCase):\n"
                 "    def test_in_class(self):\n        self.assertEqual(1, 1)\n")}})
            if r.get("command") == "execute")
        _aa_no_unittest = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "assertion_audit",
             "action": {"source": (
                 "import unittest\nclass T(unittest.TestCase):\n"
                 "    def test_in_class(self):\n        self.assertEqual(1, 1)\n"),
                 "include_unittest": False}})
            if r.get("command") == "execute")
        print(f"### assertion_audit unittest: on_tests={_aa_unittest.get('tests_scanned')} "
              f"off_tests={_aa_no_unittest.get('tests_scanned')}")
        _aa_file = work / "assertion_audit_tests.py"
        _aa_file.write_text("def test_from_file():\n    assert True\n")
        _aa_path = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "assertion_audit",
             "action": {"path": str(_aa_file)}})
            if r.get("command") == "execute")
        print(f"### assertion_audit path: success={_aa_path.get('success')} "
              f"tests={_aa_path.get('tests_scanned')} read_params={_aa_path.get('read_params')!r}")
        _aa_outside = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "assertion_audit",
             "action": {"path": "/etc/passwd"}})
            if r.get("command") == "execute")
        print(f"### assertion_audit outside path: success={_aa_outside.get('success')} "
              f"error={_aa_outside.get('error')!r}")
        _aa_multi = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "assertion_audit",
             "action": {"tests_json": _aa_json.dumps([
                 {"path": "tests/test_a.py", "source": "def test_a():\n    assert add(1, 2) == 3\n"},
                 {"source": "def test_b():\n    pass\n"},
             ])}})
            if r.get("command") == "execute")
        print(f"### assertion_audit tests_json: success={_aa_multi.get('success')} "
              f"tests={_aa_multi.get('tests_scanned')} "
              f"rows={[(r['file'], r['test'], r['verdict']) for r in _aa_multi.get('rows', [])]} "
              f"read_params={_aa_multi.get('read_params')!r}")
        for _aa_label, _aa_action in (
            ("no input", {}),
            ("bad json", {"tests_json": "not json"}),
            ("syntax error", {"source": "def broken(:\n"}),
            ("bad op", {"op": "nope"}),
        ):
            _aa_bad = next(r["data"] for r in dispatch(
                services, agent_id,
                {"command": "execute", "app_id": "assertion_audit", "action": _aa_action})
                if r.get("command") == "execute")
            print(f"### assertion_audit {_aa_label}: success={_aa_bad.get('success')} "
                  f"error={_aa_bad.get('error')!r}")
        _aa_cap = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "assertion_audit",
             "action": {"source": "\n".join(f"def test_{i}():\n    pass" for i in range(6)),
                        "max_rows": 1}})
            if r.get("command") == "execute")
        print(f"### assertion_audit caps: success={_aa_cap.get('success')} "
              f"tests={_aa_cap.get('tests_scanned')} rows={len(_aa_cap.get('rows', []))} "
              f"truncated={_aa_cap.get('truncated')}")
        _aa_clear = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "assertion_audit", "tab_label": "Audit",
             "action": {"op": "clear"}})
            if r.get("command") == "execute")
        print(f"### assertion_audit clear: success={_aa_clear.get('success')} "
              f"op={_aa_clear.get('op')}")
        _aa_ctx = next(r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                       if r.get("type") == "context")
        show("assertion_audit tab in context", "\n".join(
            line for line in _aa_ctx.splitlines()
            if "[assertion_audit]" in line or "Tests:" in line
            or "✓" in line or "✗" in line or "Next:" in line
        ) or "(no assertion_audit lines found)", 13)
        _aa_tabs = next(r["data"] for r in dispatch(services, agent_id, {"command": "tabs"})
                        if r.get("command") == "tabs")
        print(f"### assertion_audit single tab: audit_tabs="
              f"{len([t for t in _aa_tabs if t.get('app_id') == 'assertion_audit'])}")

        # 5g5d. patch_sketch: read-only fix-sketch builder -> inert unified diff
        # TODO sketch, behavior-change concerns + test_scaffold/patch_apply hand-offs.
        import json as _ps_json
        _ps_src = (
            "def pick(items):\n"
            "    if not items:\n"
            "        return None\n"
            "    return items[3]\n"
        )
        _ps_diag = {
            "exception_type": "IndexError", "focus": "patch_sketch_demo.py:4",
            "function": "pick", "failing_line": "    return items[3]",
        }
        # A real file so the pasted patch_params can be dry-run by patch_apply.
        (work / "patch_sketch_demo.py").write_text(_ps_src)
        _ps_open = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "open", "app_id": "patch_sketch", "tab_label": "Sketch",
             "params": {}})
            if r.get("command") == "open")
        _ps_ctx0 = next(r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                        if r.get("type") == "context")
        show("patch_sketch tab (not executed)", "\n".join(
            line for line in _ps_ctx0.splitlines()
            if "[patch_sketch]" in line or "Not executed yet" in line
        ) or "(no patch_sketch lines found)", 6)
        _ps_todo = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "patch_sketch", "tab_label": "Sketch",
             "action": {"diagnosis_json": _ps_diag, "source": _ps_src,
                        "target_file": "patch_sketch_demo.py"}})
            if r.get("command") == "execute")
        print(f"### patch_sketch TODO: open={_ps_open['status']} "
              f"success={_ps_todo.get('success')} focus={_ps_todo.get('focus')!r} "
              f"ready={_ps_todo.get('ready')} concerns="
              f"{[c.get('kind') for c in _ps_todo.get('concerns', [])]} "
              f"truncated={_ps_todo.get('truncated')}")
        print(f"### patch_sketch sketch (inert):\n{_ps_todo.get('sketch')}")
        _ps_ctx1 = next(r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                        if r.get("type") == "context")
        show("patch_sketch tab in context (TODO)", "\n".join(
            line for line in _ps_ctx1.splitlines()
            if "[patch_sketch]" in line or "Focus:" in line or "Ready:" in line
            or "Failing:" in line or "Sketch:" in line or "Concerns:" in line
            or "Hand-offs:" in line or "TODO: replacement" in line
        ) or "(no patch_sketch lines found)", 16)
        _ps_ready = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "patch_sketch", "tab_label": "Sketch",
             "action": {"diagnosis_json": _ps_diag, "source": _ps_src,
                        "target_file": "patch_sketch_demo.py",
                        "replacement": "    return items[-1] if items else None"}})
            if r.get("command") == "execute")
        print(f"### patch_sketch concrete: success={_ps_ready.get('success')} "
              f"ready={_ps_ready.get('ready')} "
              f"has_todo={'TODO' in _ps_ready.get('sketch', '')} "
              f"signatures_checked={'signature_change' in [c.get('kind') for c in _ps_ready.get('concerns', [])]}")
        print(f"### patch_sketch patch_params (concrete):\n{_ps_ready.get('patch_params')}")
        # Hand-off 1: paste test_params into test_scaffold -> a raises skeleton.
        _ps_test_params = _ps_json.loads(_ps_ready["test_params"])
        _ps_test = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "test_scaffold", "action": _ps_test_params})
            if r.get("command") == "execute")
        print(f"### patch_sketch -> test_scaffold: success={_ps_test.get('success')} "
              f"cases={_ps_test.get('case_count')} "
              f"symbols={_ps_test.get('symbol_count')}")
        # Hand-off 2: paste patch_params (dry-run) into patch_apply -> would-apply.
        _ps_patch_params = _ps_json.loads(_ps_ready["patch_params"])
        _ps_patch_params["working_dir"] = str(work)
        _ps_apply = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "patch_apply", "action": _ps_patch_params})
            if r.get("command") == "execute")
        print(f"### patch_sketch -> patch_apply: success={_ps_apply.get('success')} "
              f"would_apply={_ps_apply.get('would_apply')} "
              f"hunks_applied={_ps_apply.get('hunks_applied')}")
        # Style=pytest adds an inert regression hint.
        _ps_pytest = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "patch_sketch",
             "action": {"diagnosis_json": _ps_diag, "source": _ps_src,
                        "style": "pytest"}})
            if r.get("command") == "execute")
        print(f"### patch_sketch pytest style: success={_ps_pytest.get('success')} "
              f"has_hint={'pytest.raises(IndexError)' in _ps_pytest.get('sketch', '')}")
        # No diagnosis -> honest empty sketch + bug_repro hint (never fabricated).
        _ps_nodiag = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "patch_sketch",
             "action": {"source": "x = 1\n"}})
            if r.get("command") == "execute")
        print(f"### patch_sketch no diagnosis: success={_ps_nodiag.get('success')} "
              f"ready={_ps_nodiag.get('ready')} sketch={_ps_nodiag.get('sketch')!r} "
              f"repro_params={_ps_nodiag.get('repro_params')}")
        # Error paths.
        for _ps_label, _ps_action in (
            ("bad json", {"diagnosis_json": "not json"}),
            ("outside path", {"diagnosis_json": _ps_diag, "path": "/etc/passwd"}),
            ("bad focus line", {"diagnosis_json": _ps_diag, "source": _ps_src, "focus_line": 999}),
            ("syntax error", {"diagnosis_json": _ps_diag, "source": "def broken(:\n", "focus_line": 1}),
        ):
            _ps_bad = next(r["data"] for r in dispatch(
                services, agent_id,
                {"command": "execute", "app_id": "patch_sketch", "action": _ps_action})
                if r.get("command") == "execute")
            print(f"### patch_sketch {_ps_label}: success={_ps_bad.get('success')} "
                  f"error={_ps_bad.get('error')!r}")
        _ps_clear = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "patch_sketch", "tab_label": "Sketch",
             "action": {"op": "clear"}})
            if r.get("command") == "execute")
        print(f"### patch_sketch clear: success={_ps_clear.get('success')} "
              f"op={_ps_clear.get('op')} sketch={_ps_clear.get('sketch')!r}")
        _ps_ctx = next(r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                       if r.get("type") == "context")
        show("patch_sketch tab in context", "\n".join(
            line for line in _ps_ctx.splitlines()
            if "[patch_sketch]" in line or "Sketch" in line or "Ready:" in line
            or "no sketch" in line
        ) or "(no patch_sketch lines found)", 12)
        _ps_tabs = next(r["data"] for r in dispatch(services, agent_id, {"command": "tabs"})
                        if r.get("command") == "tabs")
        print(f"### patch_sketch single tab: sketch_tabs="
              f"{len([t for t in _ps_tabs if t.get('app_id') == 'patch_sketch'])}")

        # 5g5e. flaky_detector: read-only offline cross-run test-stability
        # classifier -> classify tests across runs (flaky / deterministic_fail /
        # new_fail / intermittent_error / stable_pass / single_run), trustworthy
        # flag + ready-to-paste next actions, never execute; READ context.
        import json as _fd_json
        _fd_obs = lambda *pairs: [{"name": n, "status": s} for n, s in pairs]
        _fd_fail_b = {"name": "test_b", "reason": "ValueError: expected 3 got 2",
                      "snippet": "    assert add(1, 2) == 3"}
        _fd_runs = [
            {"label": "r1", "ok": False,
             "observations": _fd_obs(("test_a", "pass"), ("test_b", "fail"),
                                     ("test_c", "pass"), ("test_d", "pass")),
             "failures": [_fd_fail_b]},
            {"label": "r2", "ok": False,
             "observations": _fd_obs(("test_a", "fail"), ("test_b", "fail"),
                                     ("test_c", "pass"), ("test_d", "pass")),
             "failures": [_fd_fail_b]},
            {"label": "r3", "ok": False,
             "observations": _fd_obs(("test_a", "pass"), ("test_b", "fail"),
                                     ("test_c", "fail"), ("test_d", "pass")),
             "failures": [_fd_fail_b,
                          {"name": "test_c", "reason": "KeyError: missing key",
                           "snippet": "    return cfg[key]"}]},
        ]
        _fd_open = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "open", "app_id": "flaky_detector", "tab_label": "Flaky",
             "params": {}})
            if r.get("command") == "open")
        _fd_ctx0 = next(r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                        if r.get("type") == "context")
        show("flaky_detector tab (not executed)", "\n".join(
            line for line in _fd_ctx0.splitlines()
            if "[flaky_detector]" in line or "Not executed yet" in line
        ) or "(no flaky_detector lines found)", 6)
        _fd_main = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "flaky_detector", "tab_label": "Flaky",
             "action": {"runs": _fd_runs}})
            if r.get("command") == "execute")
        print(f"### flaky_detector classify: open={_fd_open['status']} "
              f"success={_fd_main.get('success')} runs={_fd_main.get('run_count')} "
              f"tests={_fd_main.get('test_count')} counts={_fd_main.get('counts')} "
              f"trustworthy={_fd_main.get('trustworthy_run')} partial={_fd_main.get('partial')}")
        print(f"### flaky_detector buckets: flaky={_fd_main.get('flaky')} "
              f"deterministic={_fd_main.get('deterministic_fail')} "
              f"new={_fd_main.get('new_fail')} stable={_fd_main.get('stable_pass')} "
              f"flips={[(r['name'], r['flips']) for r in _fd_main.get('tests', []) if r['status'] == 'flaky']}")
        _fd_ctx1 = next(r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                        if r.get("type") == "context")
        show("flaky_detector tab in context (classified)", "\n".join(
            line for line in _fd_ctx1.splitlines()
            if "[flaky_detector]" in line or "Runs:" in line or "Trusted" in line
            or "Trustworthy:" in line or "— flaky" in line or "— deterministic" in line
            or "— new_fail" in line or "— stable" in line or "Next:" in line
        ) or "(no flaky_detector lines found)", 12)
        print(f"### flaky_detector rerun_hint: {_fd_main.get('rerun_hint')!r}")
        print(f"### flaky_detector change_hint: {_fd_main.get('change_hint')!r}")
        print(f"### flaky_detector diagnose_params: {_fd_main.get('diagnose_params')!r}")
        print(f"### flaky_detector select_params (short names): {_fd_main.get('select_params')!r}")
        # Hand-off: paste diagnose_params straight into bug_repro.build.
        _fd_diag = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "bug_repro",
             "action": _fd_json.loads(_fd_main["diagnose_params"])})
            if r.get("command") == "execute")
        print(f"### flaky_detector -> bug_repro: success={_fd_diag.get('success')} "
              f"exception={_fd_diag.get('exception_type')!r} "
              f"focus={(str(_fd_diag.get('focus')) if 'focus' in _fd_diag else _fd_diag.get('focus_line'))!r}")
        # File-like names should yield ready-to-paste test_selector paths.
        _fd_paths = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "flaky_detector",
             "action": {"runs": [
                 {"observations": _fd_obs(("tests/test_a.py::test_a", "pass"),
                                          ("tests/test_c.py::test_c", "pass"))},
                 {"observations": _fd_obs(("tests/test_a.py::test_a", "fail"),
                                          ("tests/test_c.py::test_c", "pass"))},
                 {"observations": _fd_obs(("tests/test_a.py::test_a", "pass"),
                                          ("tests/test_c.py::test_c", "fail"))},
             ]}})
            if r.get("command") == "execute")
        _fd_sel = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "test_selector",
             "action": _fd_json.loads(_fd_paths["select_params"])})
            if r.get("command") == "execute")
        print(f"### flaky_detector -> test_selector: select={_fd_paths.get('select_params')!r} "
              f"success={_fd_sel.get('success')} mapped={len(_fd_sel.get('rows', []))} "
              f"paths_used={_fd_sel.get('path_count', _fd_sel.get('sources_count', 'n/a'))!r}")
        # A clean run with no flips => trustworthy, stable_pass filled.
        _fd_clean = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "flaky_detector",
             "action": {"runs": [
                 {"ok": True, "observations": _fd_obs(("test_p", "pass"), ("test_q", "pass"))},
                 {"ok": True, "observations": _fd_obs(("test_p", "pass"), ("test_q", "pass"))},
             ]}})
            if r.get("command") == "execute")
        print(f"### flaky_detector clean: success={_fd_clean.get('success')} "
              f"trustworthy={_fd_clean.get('trustworthy_run')} "
              f"flaky={_fd_clean.get('flaky')} stable={_fd_clean.get('stable_pass')}")
        # Failures-only runs => partial=true, no false pass counts.
        _fd_partial = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "flaky_detector",
             "action": {"runs": [
                 {"failures": [{"name": "test_z", "reason": "AssertionError: boom"}]},
                 {"failures": [{"name": "test_z", "reason": "timeout waiting"}]},
             ]}})
            if r.get("command") == "execute")
        print(f"### flaky_detector partial: success={_fd_partial.get('success')} "
              f"partial={_fd_partial.get('partial')} "
              f"rows={[(r['name'], r['status'], r['pass_count']) for r in _fd_partial.get('tests', [])]}")
        # min_flips=2 drops a single-flip test out of flaky.
        _fd_flip_runs = [
            {"observations": _fd_obs(("test_x", "pass"), ("test_y", "pass"))},
            {"observations": _fd_obs(("test_x", "fail"), ("test_y", "pass"))},
            {"observations": _fd_obs(("test_x", "fail"), ("test_y", "pass"))},
        ]
        _fd_mf1 = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "flaky_detector",
             "action": {"runs": _fd_flip_runs}})
            if r.get("command") == "execute")
        _fd_mf2 = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "flaky_detector",
             "action": {"runs": _fd_flip_runs, "min_flips": 2}})
            if r.get("command") == "execute")
        _fd_rerun5 = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "flaky_detector",
             "action": {"runs": _fd_flip_runs, "rerun_count": 5}})
            if r.get("command") == "execute")
        print(f"### flaky_detector min_flips: default={_fd_mf1.get('flaky')} "
              f"min2={_fd_mf2.get('flaky')} "
              f"rerun_hint={_fd_rerun5.get('rerun_hint')!r}")
        # Caps + error paths.
        _fd_cap = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "flaky_detector",
             "action": {"runs": [{"observations": _fd_obs(
                 *[(f"test_{i}", "fail") for i in range(8)])}],
                        "max_tests": 2, "max_rows": 1, "max_chars": 5}})
            if r.get("command") == "execute")
        print(f"### flaky_detector caps: success={_fd_cap.get('success')} "
              f"tests={_fd_cap.get('test_count')} rows={len(_fd_cap.get('tests', []))} "
              f"truncated={_fd_cap.get('truncated')}")
        for _fd_label, _fd_action in (
            ("empty runs", {"runs": []}),
            ("bad json", {"runs": "not json"}),
            ("bad op", {"op": "nope"}),
        ):
            _fd_bad = next(r["data"] for r in dispatch(
                services, agent_id,
                {"command": "execute", "app_id": "flaky_detector", "action": _fd_action})
                if r.get("command") == "execute")
            print(f"### flaky_detector {_fd_label}: success={_fd_bad.get('success')} "
                  f"error={_fd_bad.get('error')!r}")
        _fd_clear = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "flaky_detector", "tab_label": "Flaky",
             "action": {"op": "clear"}})
            if r.get("command") == "execute")
        print(f"### flaky_detector clear: success={_fd_clear.get('success')} "
              f"op={_fd_clear.get('op')}")
        _fd_ctx = next(r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                       if r.get("type") == "context")
        show("flaky_detector tab in context", "\n".join(
            line for line in _fd_ctx.splitlines()
            if "[flaky_detector]" in line or "Not executed yet" in line
            or "Runs:" in line
        ) or "(no flaky_detector lines found)", 8)
        _fd_tabs = next(r["data"] for r in dispatch(services, agent_id, {"command": "tabs"})
                        if r.get("command") == "tabs")
        print(f"### flaky_detector single tab: detector_tabs="
              f"{len([t for t in _fd_tabs if t.get('app_id') == 'flaky_detector'])}")

        # 5g5f. change_scorecard: read-only deterministic pre-commit gate
        # aggregator -> normalize capped gate results into pass/fail/unknown
        # rows + blocking + ready + score, with paste-ready commit_message / git
        # / read_from_file next actions; never execute; READ context.
        import json as _cs_json
        _CS_GREEN = {
            "test_report": {"ok": True},
            "flaky_detector": {"trustworthy_run": True},
            "lint_report": {"ok": True},
            "secret_scan": {"ok": True},
            "diff_review": {"ready": True},
            "scope_guard": {"clean": True},
            "dep_guard": {"clean": True},
            "api_diff": {"safe": True},
        }
        _cs_diff = ("--- a/tracked.txt\n+++ b/tracked.txt\n@@ -1 +1 @@\n"
                    "-old\n+alpha\n")
        _cs_open = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "open", "app_id": "change_scorecard", "tab_label": "Score",
             "params": {}})
            if r.get("command") == "open")
        _cs_ctx0 = next(r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                        if r.get("type") == "context")
        show("change_scorecard tab (not executed)", "\n".join(
            line for line in _cs_ctx0.splitlines()
            if "[change_scorecard]" in line or "Not executed yet" in line
        ) or "(no change_scorecard lines found)", 6)
        _cs_green = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "change_scorecard", "tab_label": "Score",
             "action": {"results": _CS_GREEN,
                        "diff_stats": {"subject": "feat: tracked", "diff_text": _cs_diff,
                                       "additions": 1, "deletions": 1}}})
            if r.get("command") == "execute")
        print(f"### change_scorecard all-green: open={_cs_open['status']} "
              f"success={_cs_green.get('success')} gates={_cs_green.get('gate_count')} "
              f"pass={_cs_green.get('passed')} fail={_cs_green.get('failed')} "
              f"unknown={_cs_green.get('unknown')} ready={_cs_green.get('ready')} "
              f"score={_cs_green.get('score')!r} blocking={_cs_green.get('blocking')}")
        print(f"### change_scorecard green git_hint: {_cs_green.get('git_hint')!r}")
        print(f"### change_scorecard green commit_message_params: "
              f"{_cs_green.get('commit_message_params')!r}")
        _cs_ctx1 = next(r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                        if r.get("type") == "context")
        show("change_scorecard tab in context (all green)", "\n".join(
            line for line in _cs_ctx1.splitlines()
            if "[change_scorecard]" in line or "Gates:" in line or "Score:" in line
            or "— pass" in line
        ) or "(no change_scorecard lines found)", 12)
        # Hand-off: paste commit_message_params straight into commit_message.
        _cs_cm = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "commit_message",
             "action": _cs_json.loads(_cs_green["commit_message_params"])})
            if r.get("command") == "execute")
        print(f"### change_scorecard -> commit_message: success={_cs_cm.get('success')} "
              f"ready={_cs_cm.get('ready')} subject={_cs_cm.get('subject')!r}")
        # Two required gates fail; one carries a file/line detail for focus_hint.
        _cs_red = dict(_CS_GREEN)
        _cs_red["scope_guard"] = {"clean": False,
                                  "detail": {"file": str(work / "tracked.txt"), "line": 1}}
        _cs_red["api_diff"] = {"safe": False}
        _cs_bad = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "change_scorecard", "tab_label": "Score",
             "action": {"results": _cs_red}})
            if r.get("command") == "execute")
        print(f"### change_scorecard red: success={_cs_bad.get('success')} "
              f"fail={_cs_bad.get('failed')} ready={_cs_bad.get('ready')} "
              f"score={_cs_bad.get('score')!r} blocking={_cs_bad.get('blocking')}")
        print(f"### change_scorecard red git_hint: {_cs_bad.get('git_hint')!r}")
        print(f"### change_scorecard red focus_hint: {_cs_bad.get('focus_hint')!r}")
        print(f"### change_scorecard red rows(order): "
              f"{[(r['gate'], r['status']) for r in _cs_bad.get('rows', [])]}")
        _cs_ctx2 = next(r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                        if r.get("type") == "context")
        show("change_scorecard tab in context (red)", "\n".join(
            line for line in _cs_ctx2.splitlines()
            if "change_scorecard" in line or "Gates:" in line or "Blocking:" in line
            or "— fail" in line or "not ready" in line
        ) or "(no change_scorecard lines found)", 12)
        # Hand-off: paste focus_hint straight into read_from_file.
        _cs_read = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "read_from_file",
             "action": _cs_json.loads(_cs_bad["focus_hint"])})
            if r.get("command") == "execute")
        print(f"### change_scorecard -> read_from_file: success={_cs_read.get('success')} "
              f"path={_cs_read.get('path')!r}")
        # A lucky green (test_report ok, flaky untrustworthy) must not pass.
        _cs_lucky = dict(_CS_GREEN)
        _cs_lucky["flaky_detector"] = {"trustworthy_run": False}
        _cs_lucky_r = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "change_scorecard",
             "action": {"results": _cs_lucky}})
            if r.get("command") == "execute")
        print(f"### change_scorecard lucky-green: fail={_cs_lucky_r.get('failed')} "
              f"blocking={_cs_lucky_r.get('blocking')} ready={_cs_lucky_r.get('ready')}")
        # Unknown: omit api_diff (required) + supply a gate with no flag.
        _cs_unknown = {k: v for k, v in _CS_GREEN.items() if k != "api_diff"}
        _cs_unknown["mystery_gate"] = {"note": "no verdict"}
        _cs_unk_r = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "change_scorecard",
             "action": {"results": _cs_unknown}})
            if r.get("command") == "execute")
        print(f"### change_scorecard unknown: unknown={_cs_unk_r.get('unknown')} "
              f"blocking={_cs_unk_r.get('blocking')} "
              f"reasons={[(r['gate'], r['reason']) for r in _cs_unk_r.get('rows', []) if r['status'] == 'unknown']}")
        # flag_overrides flips a gate; custom `required` keys readiness only to it.
        _cs_ov = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "change_scorecard",
             "action": {"results": _CS_GREEN, "flag_overrides": {"secret_scan": False}}})
            if r.get("command") == "execute")
        _cs_custom = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "change_scorecard",
             "action": {"results": {"test_report": {"ok": True}, "other": {"ok": False}},
                        "required": ["test_report"]}})
            if r.get("command") == "execute")
        print(f"### change_scorecard override/custom: "
              f"override_fail={_cs_ov.get('failed')} override_blocking={_cs_ov.get('blocking')} "
              f"custom_ready={_cs_custom.get('ready')} custom_blocking={_cs_custom.get('blocking')}")
        # Caps + flat gates row + error paths + clear.
        _cs_many = [{"name": f"gate_{i}", "ok": True} for i in range(20)]
        _cs_cap = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "change_scorecard",
             "action": {"gates": _cs_many, "max_gates": 16}})
            if r.get("command") == "execute")
        _cs_flat = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "change_scorecard",
             "action": {"gates": [{"name": "flat_gate", "ok": False, "detail": "nope"}]}})
            if r.get("command") == "execute")
        print(f"### change_scorecard caps/flat: gates={_cs_cap.get('gate_count')} "
              f"truncated={_cs_cap.get('truncated')} "
              f"flat={[(r['gate'], r['status']) for r in _cs_flat.get('rows', []) if r['gate'] == 'flat_gate']}")
        for _cs_label, _cs_action in (
            ("empty", {"results": {}}),
            ("bad json", {"results": "not json"}),
            ("bad op", {"op": "nope"}),
        ):
            _cs_bad_r = next(r["data"] for r in dispatch(
                services, agent_id,
                {"command": "execute", "app_id": "change_scorecard", "action": _cs_action})
                if r.get("command") == "execute")
            print(f"### change_scorecard {_cs_label}: success={_cs_bad_r.get('success')} "
                  f"error={_cs_bad_r.get('error')!r}")
        _cs_clear = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "change_scorecard", "tab_label": "Score",
             "action": {"op": "clear"}})
            if r.get("command") == "execute")
        print(f"### change_scorecard clear: success={_cs_clear.get('success')} "
              f"op={_cs_clear.get('op')}")
        _cs_ctx = next(r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                       if r.get("type") == "context")
        show("change_scorecard tab in context (cleared)", "\n".join(
            line for line in _cs_ctx.splitlines()
            if "[change_scorecard]" in line or "Not executed yet" in line
        ) or "(no change_scorecard lines found)", 6)
        _cs_tabs = next(r["data"] for r in dispatch(services, agent_id, {"command": "tabs"})
                        if r.get("command") == "tabs")
        print(f"### change_scorecard single tab: scorecard_tabs="
              f"{len([t for t in _cs_tabs if t.get('app_id') == 'change_scorecard'])}")

        # 5g5g. regression_proof: read-only deterministic change-verification
        # gate -> classify before/after fail->pass transitions (proven / already
        # green / still red / regressed / new pass / missing), verified flag +
        # ready-to-paste change_scorecard/git or test_scaffold/bug_repro handoff;
        # never run tests/execute code; READ context.
        import json as _rp_json
        _RP_BEFORE = [
            {"name": "test_a", "status": "fail", "reason": "AssertionError: 1 != 2"},
            {"name": "test_b", "status": "fail", "reason": "ValueError: bad input"},
        ]
        _RP_AFTER = [{"name": "test_a", "status": "pass"},
                     {"name": "test_b", "status": "pass"}]
        _rp_open = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "open", "app_id": "regression_proof", "tab_label": "Proof",
             "params": {}})
            if r.get("command") == "open")
        _rp_ctx0 = next(r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                        if r.get("type") == "context")
        show("regression_proof tab (not executed)", "\n".join(
            line for line in _rp_ctx0.splitlines()
            if "[regression_proof]" in line or "Not executed yet" in line
        ) or "(no regression_proof lines found)", 6)
        _rp_main = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "regression_proof", "tab_label": "Proof",
             "action": {"op": "analyze", "before_json": _RP_BEFORE, "after_json": _RP_AFTER}})
            if r.get("command") == "execute")
        print(f"### regression_proof proof: open={_rp_open['status']} "
              f"success={_rp_main.get('success')} counts={_rp_main.get('counts')} "
              f"proven={_rp_main.get('proven')} verified={_rp_main.get('verified')} "
              f"trustworthy={_rp_main.get('trustworthy')}")
        print(f"### regression_proof proof rows: "
              f"{[(r['name'], r['before'], r['after'], r['verdict']) for r in _rp_main.get('rows', [])]}")
        print(f"### regression_proof proof handoff: "
              f"change_scorecard={_rp_main.get('change_scorecard_params')!r} "
              f"git={_rp_main.get('git_hint')!r}")
        _rp_ctx1 = next(r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                        if r.get("type") == "context")
        show("regression_proof tab in context (proof)", "\n".join(
            line for line in _rp_ctx1.splitlines()
            if "[regression_proof]" in line or "Proven:" in line
            or "regression_proven" in line or "Verified:" in line or "Next:" in line
        ) or "(no regression_proof lines found)", 12)
        # Hand-off: paste change_scorecard_params straight into change_scorecard.
        _rp_cs = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "change_scorecard",
             "action": _rp_json.loads(_rp_main["change_scorecard_params"])})
            if r.get("command") == "execute")
        print(f"### regression_proof -> change_scorecard: success={_rp_cs.get('success')} "
              f"ready={_rp_cs.get('ready')} gates={_rp_cs.get('gate_count')}")
        # Hand-off: paste git_hint straight into the simulator (confirmed commit).
        # Give the commit a tracked change so `git commit -a` has something to do,
        # and scope the git app to the temp repo (never the checkout) as a human
        # would via the git tab's working_dir config.
        (work / "tracked.txt").write_text("v2\n")
        _rp_git_payload = _rp_json.loads(_rp_main["git_hint"])
        _rp_git_payload["action"]["working_dir"] = str(work)
        _rp_git = next(r["data"] for r in dispatch(
            services, agent_id, _rp_git_payload)
            if r.get("command") == "execute")
        print(f"### regression_proof -> git: success={_rp_git.get('success')} "
              f"operation={_rp_git.get('operation')}")
        # Already-green only: never verified, offers a test_scaffold handoff.
        _rp_green = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "regression_proof", "tab_label": "Proof",
             "action": {"op": "analyze",
                        "before_json": [{"name": "t1", "status": "pass"}],
                        "after_json": [{"name": "t1", "status": "pass"}]}})
            if r.get("command") == "execute")
        print(f"### regression_proof green-only: success={_rp_green.get('success')} "
              f"counts={_rp_green.get('counts')} verified={_rp_green.get('verified')} "
              f"scaffold={_rp_green.get('test_scaffold_params')!r}")
        _rp_scaffold = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "test_scaffold",
             "action": _rp_json.loads(_rp_green["test_scaffold_params"])})
            if r.get("command") == "execute")
        print(f"### regression_proof -> test_scaffold: success={_rp_scaffold.get('success')} "
              f"cases={len(_rp_scaffold.get('cases', []))}")
        # Mixed: one proof + one regression -> verified=false, regressions listed.
        _rp_mixed = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "regression_proof", "tab_label": "Proof",
             "action": {"op": "analyze",
                        "before_json": [{"name": "t1", "status": "fail"},
                                        {"name": "t2", "status": "pass"}],
                        "after_json": [{"name": "t1", "status": "pass"},
                                       {"name": "t2", "status": "fail"}]}})
            if r.get("command") == "execute")
        print(f"### regression_proof mixed: proven={_rp_mixed.get('proven')} "
              f"regressions={_rp_mixed.get('regressions')} verified={_rp_mixed.get('verified')}")
        # missing_after then after-only new_pass (never a proof).
        _rp_missing = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "regression_proof", "tab_label": "Proof",
             "action": {"op": "analyze",
                        "before_json": [{"name": "t1", "status": "fail"}], "after_json": []}})
            if r.get("command") == "execute")
        _rp_newpass = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "regression_proof", "tab_label": "Proof",
             "action": {"op": "analyze", "before_json": [],
                        "after_json": [{"name": "t2", "status": "pass"}]}})
            if r.get("command") == "execute")
        print(f"### regression_proof missing/new: missing={_rp_missing.get('counts', {}).get('missing_after')} "
              f"verified={_rp_missing.get('verified')} trust={_rp_missing.get('trustworthy')} "
              f"new={_rp_newpass.get('counts', {}).get('new_pass')} "
              f"proven={_rp_newpass.get('proven')}")
        # treat_error=false / treat_skip=fail / exact vs normalized matching.
        _rp_param = [{"name": "tests/test_x.py::T::t1[2]", "status": "error"}]
        _rp_te = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "regression_proof", "tab_label": "Proof",
             "action": {"op": "analyze", "treat_error": False,
                        "before_json": _rp_param, "after_json": [{"name": "t1", "status": "pass"}]}})
            if r.get("command") == "execute")
        _rp_skip = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "regression_proof", "tab_label": "Proof",
             "action": {"op": "analyze", "treat_skip": "fail",
                        "before_json": [{"name": "t1", "status": "skip"}],
                        "after_json": [{"name": "t1", "status": "pass"}]}})
            if r.get("command") == "execute")
        _rp_norm = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "regression_proof", "tab_label": "Proof",
             "action": {"op": "analyze",
                        "before_json": _rp_param, "after_json": [{"name": "t1", "status": "pass"}]}})
            if r.get("command") == "execute")
        _rp_exact = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "regression_proof", "tab_label": "Proof",
             "action": {"op": "analyze", "match_mode": "exact",
                        "before_json": _rp_param, "after_json": [{"name": "t1", "status": "pass"}]}})
            if r.get("command") == "execute")
        print(f"### regression_proof options: treat_error=false proven={_rp_te.get('counts', {}).get('regression_proven')} "
              f"treat_skip=fail proven={_rp_skip.get('counts', {}).get('regression_proven')} "
              f"normalized proven={_rp_norm.get('counts', {}).get('regression_proven')} "
              f"exact proven={_rp_exact.get('counts', {}).get('regression_proven')}")
        # Caps + error paths.
        _rp_cap = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "regression_proof", "tab_label": "Proof",
             "action": {"op": "analyze",
                        "before_json": [{"name": f"t{i}", "status": "fail"} for i in range(6)],
                        "after_json": [{"name": f"t{i}", "status": "pass"} for i in range(6)],
                        "max_tests": 2, "max_rows": 1, "max_chars": 5}})
            if r.get("command") == "execute")
        print(f"### regression_proof caps: success={_rp_cap.get('success')} "
              f"rows={len(_rp_cap.get('rows', []))} truncated={_rp_cap.get('truncated')}")
        for _rp_label, _rp_action in (
            ("bad json", {"op": "analyze", "before_json": "not json"}),
            ("nameless", {"op": "analyze", "before_json": [{"status": "fail"}]}),
            ("bad op", {"op": "nope"}),
            ("bad match", {"op": "analyze", "match_mode": "fuzzy"}),
        ):
            _rp_bad = next(r["data"] for r in dispatch(
                services, agent_id,
                {"command": "execute", "app_id": "regression_proof", "action": _rp_action})
                if r.get("command") == "execute")
            print(f"### regression_proof {_rp_label}: success={_rp_bad.get('success')} "
                  f"error={_rp_bad.get('error')!r}")
        # Tab-authoritative state: record -> analyze(no inputs) -> list -> clear.
        _rp_rec = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "regression_proof", "tab_label": "Proof",
             "action": {"op": "record", "name": "fix1",
                        "before_json": _RP_BEFORE, "after_json": _RP_AFTER}})
            if r.get("command") == "execute")
        _rp_from_state = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "regression_proof", "tab_label": "Proof",
             "action": {"op": "analyze", "name": "fix1"}})
            if r.get("command") == "execute")
        _rp_list = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "regression_proof", "tab_label": "Proof",
             "action": {"op": "list"}})
            if r.get("command") == "execute")
        print(f"### regression_proof state: record={_rp_rec.get('success')} "
              f"names={_rp_rec.get('snapshot_names')} "
              f"from_state verified={_rp_from_state.get('verified')} "
              f"proven={_rp_from_state.get('proven')} list={_rp_list.get('snapshot_names')}")
        _rp_clear = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "regression_proof", "tab_label": "Proof",
             "action": {"op": "clear"}})
            if r.get("command") == "execute")
        _rp_after_clear = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "regression_proof", "tab_label": "Proof",
             "action": {"op": "analyze"}})
            if r.get("command") == "execute")
        print(f"### regression_proof clear: success={_rp_clear.get('success')} "
              f"after_clear verified={_rp_after_clear.get('verified')} "
              f"capture={bool(_rp_after_clear.get('capture_hint'))}")
        _rp_ctx = next(r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                       if r.get("type") == "context")
        show("regression_proof tab in context (cleared)", "\n".join(
            line for line in _rp_ctx.splitlines()
            if "[regression_proof]" in line or "Verified:" in line or "Not executed yet" in line
        ) or "(no regression_proof lines found)", 8)
        _rp_tabs = next(r["data"] for r in dispatch(services, agent_id, {"command": "tabs"})
                        if r.get("command") == "tabs")
        print(f"### regression_proof single tab: proof_tabs="
              f"{len([t for t in _rp_tabs if t.get('app_id') == 'regression_proof'])}")

        # 5g6. secret_scan: read-only credential scanner -> capped redacted
        # findings + ok git gate (explicit text or path-guarded files), read context.
        ss_open = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "open", "app_id": "secret_scan", "tab_label": "Gate",
             "params": {}})
            if r.get("command") == "open")
        ss_ctx0 = next(r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                       if r.get("type") == "context")
        show("secret_scan tab (not executed)", "\n".join(
            line for line in ss_ctx0.splitlines()
            if "[secret_scan]" in line or "Not executed yet" in line
        ) or "(no secret_scan lines found)", 6)
        ss_secrets = (
            'api_key = "AKIA1234567890ABCDEF"\n'
            "password = 'hunter2'\n"
        )
        ss_scan = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "secret_scan", "tab_label": "Gate",
             "action": {"text": ss_secrets}})
            if r.get("command") == "execute")
        print(f"### secret_scan secrets: open={ss_open['status']} "
              f"success={ss_scan.get('success')} ok={ss_scan.get('ok')} "
              f"count={ss_scan.get('finding_count')} "
              f"types={[f['type'] for f in ss_scan.get('findings', [])]} "
              f"redacted={[f['redacted'] for f in ss_scan.get('findings', [])]}")
        ss_more = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "secret_scan",
             "action": {"text": ("-----BEGIN RSA PRIVATE KEY-----\n"
                                 "tok = eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0."
                                 "dozjgNryP4J3jVmNHl0w5N_XgL0n3I9PlFUP0THsR8U")}})
            if r.get("command") == "execute")
        print(f"### secret_scan pem/jwt: success={ss_more.get('success')} "
              f"ok={ss_more.get('ok')} types={[f['type'] for f in ss_more.get('findings', [])]}")
        ss_clean = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "secret_scan",
             "action": {"text": "def add(a, b): return a + b"}})
            if r.get("command") == "execute")
        print(f"### secret_scan clean: success={ss_clean.get('success')} "
              f"ok={ss_clean.get('ok')} count={ss_clean.get('finding_count')}")
        ss_placeholder = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "secret_scan",
             "action": {"text": 'api_key = "example"'}})
            if r.get("command") == "execute")
        ss_entropy = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "secret_scan",
             "action": {"text": 'blob = "aB3dE7gH1jK9mN2pQ5rS8tU"'}})
            if r.get("command") == "execute")
        print(f"### secret_scan placeholder/entropy: placeholder_ok={ss_placeholder.get('ok')} "
              f"entropy_types={[f['type'] for f in ss_entropy.get('findings', [])]}")
        ss_file = work / "secrets.txt"
        ss_file.write_text("line one is clean\napi_key = 'supersecretvalue123'\n")
        ss_paths = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "secret_scan",
             "action": {"paths": [str(ss_file)]}})
            if r.get("command") == "execute")
        print(f"### secret_scan file: success={ss_paths.get('success')} "
              f"ok={ss_paths.get('ok')} scanned={ss_paths.get('scanned')} "
              f"row0={ss_paths.get('findings', [{}])[0] if ss_paths.get('findings') else None}")
        ss_outside = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "secret_scan",
             "action": {"paths": ["/etc/passwd"]}})
            if r.get("command") == "execute")
        print(f"### secret_scan outside path: success={ss_outside.get('success')} "
              f"error={ss_outside.get('error')!r}")
        ss_none = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "secret_scan", "action": {}})
            if r.get("command") == "execute")
        print(f"### secret_scan no input: success={ss_none.get('success')} "
              f"error={ss_none.get('error')!r}")
        ss_cap = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "secret_scan",
             "action": {"text": ss_secrets, "max_findings": 1}})
            if r.get("command") == "execute")
        print(f"### secret_scan caps: success={ss_cap.get('success')} "
              f"count={ss_cap.get('finding_count')} truncated={ss_cap.get('truncated')}")
        ss_tabs = next(r["data"] for r in dispatch(services, agent_id, {"command": "tabs"})
                       if r.get("command") == "tabs")
        ss_gate_tabs = [t for t in ss_tabs
                        if t.get("app_id") == "secret_scan" and "Gate" in str(t.get("tab_label"))]
        ss_ctx = next(r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                      if r.get("type") == "context")
        show("secret_scan tab in context", "\n".join(
            line for line in ss_ctx.splitlines()
            if "[secret_scan]" in line or "Gate" in line or "Findings:" in line
            or "aws_key" in line
        ) or "(no secret_scan lines found)", 16)
        print(f"### secret_scan single tab: gate_tabs={len(ss_gate_tabs)}")
        dispatch(services, agent_id, {"command": "close", "tab_id": ss_open.get("tab_id", "")})

        # 5g7. commit_message: read-only unified-diff -> capped conventional commit
        # message + ready safety gate (explicit text or path-guarded file), read context.
        cm_open = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "open", "app_id": "commit_message", "tab_label": "Draft",
             "params": {}})
            if r.get("command") == "open")
        cm_ctx0 = next(r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                       if r.get("type") == "context")
        show("commit_message tab (not executed)", "\n".join(
            line for line in cm_ctx0.splitlines()
            if "[commit_message]" in line or "Not executed yet" in line
        ) or "(no commit_message lines found)", 6)
        cm_diff = (
            "diff --git a/src/core.py b/src/core.py\n"
            "+++ b/src/core.py\n"
            "@@ -1,3 +1,7 @@\n"
            " def existing():\n"
            "     pass\n"
            "+def calculate_total(a, b):\n"
            "+    return a + b\n"
            "+    # add support for totals\n"
            "diff --git a/tests/test_core.py b/tests/test_core.py\n"
            "+++ b/tests/test_core.py\n"
            "@@ -0,0 +1,3 @@\n"
            "+def test_calculate_total():\n"
            "+    assert calculate_total(1, 2) == 3\n"
        )
        cm_draft = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "commit_message", "tab_label": "Draft",
             "action": {"text": cm_diff}})
            if r.get("command") == "execute")
        print(f"### commit_message draft: open={cm_open['status']} "
              f"success={cm_draft.get('success')} ready={cm_draft.get('ready')} "
              f"type={cm_draft.get('type')} scope={cm_draft.get('scope')!r} "
              f"subject={cm_draft.get('subject')!r} hunks={cm_draft.get('hunks')} "
              f"files={[f['path'] for f in cm_draft.get('files_changed', [])]}")
        print(f"### commit_message message: {cm_draft.get('message')!r}")
        cm_readme = (
            "diff --git a/README.md b/README.md\n"
            "+++ b/README.md\n"
            "@@ -1,2 +1,3 @@\n"
            " # Project\n"
            "+Add usage section.\n"
        )
        cm_hint = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "commit_message",
             "action": {"text": cm_readme, "type_hint": "docs", "scope": "readme"}})
            if r.get("command") == "execute")
        print(f"### commit_message hint/scope: success={cm_hint.get('success')} "
              f"head={cm_hint.get('message', '').splitlines()[0] if cm_hint.get('message') else ''!r}")
        cm_unsafe = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "commit_message",
             "action": {"text": cm_diff, "secret_ok": False}})
            if r.get("command") == "execute")
        print(f"### commit_message unsafe: ready={cm_unsafe.get('ready')} "
              f"footer={cm_unsafe.get('footer')!r}")
        cm_file = work / "change.diff"
        cm_file.write_text(cm_diff)
        cm_path = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "commit_message",
             "action": {"path": str(cm_file)}})
            if r.get("command") == "execute")
        print(f"### commit_message path: success={cm_path.get('success')} "
              f"source={cm_path.get('source')} head={cm_path.get('message', '').splitlines()[0] if cm_path.get('message') else ''!r}")
        cm_outside = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "commit_message",
             "action": {"path": "/etc/passwd"}})
            if r.get("command") == "execute")
        print(f"### commit_message outside path: success={cm_outside.get('success')} "
              f"error={cm_outside.get('error')!r}")
        cm_cap = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "commit_message",
             "action": {"text": cm_diff, "max_files": 1}})
            if r.get("command") == "execute")
        print(f"### commit_message caps: success={cm_cap.get('success')} "
              f"files={len(cm_cap.get('files_changed', []))} truncated={cm_cap.get('truncated')}")
        cm_none = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "commit_message", "action": {}})
            if r.get("command") == "execute")
        cm_junk = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "commit_message",
             "action": {"text": "just some random prose with no diff"}})
            if r.get("command") == "execute")
        print(f"### commit_message no input: success={cm_none.get('success')} "
              f"error={cm_none.get('error')!r}")
        print(f"### commit_message junk: success={cm_junk.get('success')} "
              f"error={cm_junk.get('error')!r}")
        cm_tabs = next(r["data"] for r in dispatch(services, agent_id, {"command": "tabs"})
                       if r.get("command") == "tabs")
        cm_draft_tabs = [t for t in cm_tabs
                         if t.get("app_id") == "commit_message" and "Draft" in str(t.get("tab_label"))]
        cm_ctx = next(r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                      if r.get("type") == "context")
        show("commit_message tab in context", "\n".join(
            line for line in cm_ctx.splitlines()
            if "[commit_message]" in line or "Draft" in line or "Ready:" in line
            or "feat(" in line
        ) or "(no commit_message lines found)", 16)
        print(f"### commit_message single tab: draft_tabs={len(cm_draft_tabs)}")
        dispatch(services, agent_id, {"command": "close", "tab_id": cm_open.get("tab_id", "")})

        # 5h. reminder: set 'in: 1s' reminder, let it come due, check + read context
        r_open = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "open", "app_id": "reminder", "tab_label": "Alerts"})
            if r.get("command") == "open")
        r_set = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "reminder", "tab_label": "Alerts",
             "action": {"action": "set", "in": "1s", "message": "standup in one second"}})
            if r.get("command") == "execute")
        import time as _rtime
        _rtime.sleep(1.2)  # agent clock advances in real time at ratio 1 by default
        r_check = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "reminder", "tab_label": "Alerts",
             "action": {"action": "check"}})
            if r.get("command") == "execute")
        print(f"### reminder: open={r_open['status']} set={r_set.get('success')} "
              f"alarm={r_set.get('alarm_id')} due_in={r_set.get('seconds_until')} "
              f"fired={r_check.get('fired_count')} wait_hint={r_check.get('_wait_seconds')}")
        r_ctx = next(r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                     if r.get("type") == "context")
        show("reminder tab in context", "\n".join(
            line for line in r_ctx.splitlines()
            if "reminder" in line.lower() or "standup" in line.lower()
            or "due:" in line.lower() or "alarm_id" in line.lower()
        ) or "(no reminder lines found)", 20)
        # acknowledge the fired alarm so the observation leaves no ringing state behind
        if r_check.get("fired"):
            dispatch(services, agent_id, {"command": "acknowledge_alarm",
                                          "alarm_id": r_check["fired"][0].get("alarm_id", "")})

        # 5h2. issue #125: simulator set_alarm must normalize `time_type` exactly
        # like the runner (bogus / non-string -> "agent"), never crash at the
        # SQLite bind. Drive the simulator, then READ the persisted column.
        from core.agent.command_input import normalize_time_type as _ntt
        _tt_future = "2099-01-01T00:00:00+00:00"
        _tt_cases = [
            ("tt-valid-real", "real"),
            ("tt-valid-agent", "agent"),
            ("tt-bogus", "bogus"),
            ("tt-list", ["agent"]),
            ("tt-dict", {"x": 1}),
        ]
        for _tt_msg, _tt_val in _tt_cases:
            try:
                _tt_res = dispatch(services, agent_id, {
                    "command": "set_alarm", "time": _tt_future,
                    "time_type": _tt_val, "message": _tt_msg,
                })
                print(f"### #125 set_alarm {_tt_msg}: raw={_tt_val!r} "
                      f"normalized={_ntt(_tt_val)!r} "
                      f"types={[r.get('type') for r in _tt_res]}")
            except Exception as _tt_exc:
                print(f"### #125 set_alarm {_tt_msg}: CRASH "
                      f"{type(_tt_exc).__name__}: {_tt_exc}")
        _tt_rows = services["alarm_svc"]._svc.query(
            "SELECT message, time_type FROM agent_alarms WHERE agent_id = ? "
            "AND message LIKE 'tt-%' ORDER BY message", (agent_id,)
        )
        for _tt_row in _tt_rows:
            print(f"### #125 persisted {_tt_row['message']}: "
                  f"time_type={_tt_row['time_type']!r}")

        # 5i. notify: configure local webhook, send, flush, list + read context
        import json as _json
        services["agent_app_mgr"].set_app_config(agent_id, "notify", _json.dumps({
            "webhook_url": local_url,
            "timeout_seconds": 5,
            "allow_private": True,
        }))
        n_open = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "open", "app_id": "notify", "tab_label": "Outbox"})
            if r.get("command") == "open")
        n_send = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "notify", "tab_label": "Outbox",
             "action": {"action": "send", "title": "test", "message": "hello from notify"}})
            if r.get("command") == "execute")
        n_flush = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "notify", "tab_label": "Outbox",
             "action": {"action": "flush"}})
            if r.get("command") == "execute")
        n_list = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "notify", "action": {"action": "list"}})
            if r.get("command") == "execute")
        print(f"### notify: open={n_open['status']} sent={n_send.get('success')} "
              f"id={n_send.get('id')} delivered={n_flush.get('delivered')} "
              f"failed={n_flush.get('failed')} webhook_seen={len(received_posts)} "
              f"statuses={[e['status'] for e in n_list.get('outbox', [])]}")
        n_ctx = next(r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                     if r.get("type") == "context")
        show("notify tab in context", "\n".join(
            line for line in n_ctx.splitlines()
            if "notify" in line.lower() or "hello from notify" in line.lower()
            or "outbox:" in line.lower() or "delivered" in line.lower()
        ) or "(no notify lines found)", 20)
        dispatch(services, agent_id,
                 {"command": "execute", "app_id": "notify", "action": {"action": "clear"}})

        # 5i2. goal_decompose: compile a free-text goal into sub-goals + criteria,
        # then READ the tab (open -> execute -> READ context), re-list, and clear.
        gd_open = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "open", "app_id": "goal_decompose", "tab_label": "Goal plan"})
            if r.get("command") == "open")
        gd_exec = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "goal_decompose", "tab_label": "Goal plan",
             "action": {"goal": "fetch three sources, compare the claims, then save a report"}})
            if r.get("command") == "execute")
        print(f"### goal_decompose: open={gd_open['status']} success={gd_exec.get('success')} "
              f"subgoals={gd_exec.get('counts', {}).get('subgoals')} "
              f"criteria={gd_exec.get('counts', {}).get('criteria')} "
              f"ready={gd_exec.get('ready')} gaps={[g['subgoal'] for g in gd_exec.get('gaps', [])]} "
              f"ids={[s['id'] for s in gd_exec.get('subgoals', [])]}")
        print(f"### goal_decompose handoffs: goal_set={gd_exec.get('goal_set_params', '')[:110]}... "
              f"task_lines={len(gd_exec.get('task_add_params', '').splitlines())}")
        gd_ctx = next(r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                      if r.get("type") == "context")
        show("goal_decompose tab in context", "\n".join(
            line for line in gd_ctx.splitlines()
            if "goal_decompose" in line.lower() or "sub-goals:" in line.lower()
            or "fetch three" in line.lower() or "compare the" in line.lower()
            or "save a report" in line.lower() or "gaps:" in line.lower()
            or "next: paste" in line.lower()
        ) or "(no goal_decompose lines found)", 20)
        gd_list = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "goal_decompose", "tab_label": "Goal plan",
             "action": {"op": "list"}})
            if r.get("command") == "execute")
        gd_num = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "goal_decompose",
             "action": {"goal": "count at least 5 sources"}})
            if r.get("command") == "execute")
        print(f"### goal_decompose: list={gd_list.get('op')} subgoals={gd_list.get('counts', {}).get('subgoals')} "
              f"numeric={[(c['check']['op'], c['check'].get('value')) for c in gd_num.get('criteria', [])]} "
              f"numeric_ready={gd_num.get('ready')}")
        dispatch(services, agent_id, {"command": "execute", "app_id": "goal_decompose",
                                      "action": {"op": "clear"}})

        # 5i3. agent_mail: two-agent delegation bus (app-owned table, offline).
        # Agent-to-agent needs two ids; drive the same _dispatch protocol for both.
        am_peer = services["agent_mgr"].create_agent(name="mail-peer").agent_id
        install_app(services, am_peer, "agent_mail")
        am_open = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "open", "app_id": "agent_mail", "tab_label": "Inbox"})
            if r.get("command") == "open")
        am_send = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "agent_mail", "tab_label": "Inbox",
             "action": {"op": "send", "to": am_peer, "subject": "Summarize feed",
                        "body": "read the feed and report back"}})
            if r.get("command") == "execute")
        am_peer_inbox = next(r["data"] for r in dispatch(
            services, am_peer, {"command": "execute", "app_id": "agent_mail",
                                "action": {"op": "inbox"}})
            if r.get("command") == "execute")
        am_read = next(r["data"] for r in dispatch(
            services, am_peer,
            {"command": "execute", "app_id": "agent_mail", "tab_label": "Inbox",
             "action": {"op": "read", "id": am_send.get("id", "")}})
            if r.get("command") == "execute")
        am_ack = next(r["data"] for r in dispatch(
            services, am_peer,
            {"command": "execute", "app_id": "agent_mail", "tab_label": "Inbox",
             "action": {"op": "ack", "id": am_send.get("id", "")}})
            if r.get("command") == "execute")
        am_sent = next(r["data"] for r in dispatch(
            services, agent_id, {"command": "execute", "app_id": "agent_mail",
                                 "action": {"op": "sent"}})
            if r.get("command") == "execute")
        print(f"### agent_mail: open={am_open['status']} sent={am_send.get('success')} "
              f"id={am_send.get('id')} thread={am_send.get('thread')} "
              f"peer_unread={am_peer_inbox.get('unread_count')} "
              f"peer_read={am_read.get('success')} ack_status={am_ack.get('message', {}).get('status')} "
              f"sender_sent={len(am_sent.get('messages', []))} "
              f"sender_seen_status={[m['status'] for m in am_sent.get('messages', [])]}")
        print(f"### agent_mail handoffs: task={am_read.get('task_params', '')[:120]} "
              f"reply={am_read.get('reply_params', '')[:100]}")
        am_ctx = next(r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                      if r.get("type") == "context")
        show("agent_mail tab in context (sender)", "\n".join(
            line for line in am_ctx.splitlines()
            if "agent_mail" in line.lower() or "unread:" in line.lower()
            or "summarize feed" in line.lower() or "thread=" in line.lower()
        ) or "(no agent_mail lines found)", 20)
        # cleanup: recipient deletes delivered mail; sender clears its own view
        dispatch(services, am_peer, {"command": "execute", "app_id": "agent_mail",
                                     "action": {"op": "delete", "id": am_send.get("id", "")}})
        dispatch(services, agent_id, {"command": "execute", "app_id": "agent_mail",
                                      "action": {"op": "clear"}})

        # 5i4. agent_chat: ephemeral addressed pings (app-owned table, two agents).
        ac_peer = services["agent_mgr"].create_agent(name="chat-peer").agent_id
        install_app(services, ac_peer, "agent_chat")
        ac_open = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "open", "app_id": "agent_chat", "tab_label": "Chat"})
            if r.get("command") == "open")
        ac_send = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "agent_chat", "tab_label": "Chat",
             "action": {"op": "send", "to": ac_peer, "body": "endpoint changed to /v2"}})
            if r.get("command") == "execute")
        ac_poll = next(r["data"] for r in dispatch(
            services, ac_peer, {"command": "execute", "app_id": "agent_chat",
                                "action": {"op": "poll"}})
            if r.get("command") == "execute")
        ac_cursor = ac_poll.get("last_id", "")
        ac_poll2 = next(r["data"] for r in dispatch(
            services, ac_peer, {"command": "execute", "app_id": "agent_chat",
                                "action": {"op": "poll", "last_id": ac_cursor}})
            if r.get("command") == "execute")
        ac_reply = next(r["data"] for r in dispatch(
            services, ac_peer, {"command": "execute", "app_id": "agent_chat",
                                "action": {"op": "send", "to": agent_id, "body": "on it"}})
            if r.get("command") == "execute")
        ac_a_poll = next(r["data"] for r in dispatch(
            services, agent_id, {"command": "execute", "app_id": "agent_chat",
                                 "action": {"op": "poll"}})
            if r.get("command") == "execute")
        print(f"### agent_chat: open={ac_open['status']} sent={ac_send.get('success')} "
              f"id={ac_send.get('id')} peer_new={ac_poll.get('new_count')} "
              f"peer_msgs={[m['from'] + ': ' + m['body'] for m in ac_poll.get('messages', [])]} "
              f"second_new={ac_poll2.get('new_count')} "
              f"wait_hint={bool(ac_poll2.get('wait_hint'))} wait_s={ac_poll2.get('_wait_seconds')} "
              f"reply={ac_reply.get('success')} a_new={ac_a_poll.get('new_count')}")
        ac_ctx = next(r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                      if r.get("type") == "context")
        show("agent_chat tab in context (sender)", "\n".join(
            line for line in ac_ctx.splitlines()
            if "agent_chat" in line.lower() or "new:" in line.lower()
            or "endpoint changed" in line.lower() or "on it" in line.lower()
            or "next: poll" in line.lower()
        ) or "(no agent_chat lines found)", 20)
        ac_bad = next(r["data"] for r in dispatch(
            services, agent_id, {"command": "execute", "app_id": "agent_chat",
                                 "action": {"op": "send", "to": "bad id!", "body": "x"}})
            if r.get("command") == "execute")
        print(f"### agent_chat bad recipient: success={ac_bad.get('success')} "
              f"error={ac_bad.get('error')!r}")
        # cleanup: each agent clears only its own received messages
        dispatch(services, ac_peer, {"command": "execute", "app_id": "agent_chat",
                                     "action": {"op": "clear"}})
        dispatch(services, agent_id, {"command": "execute", "app_id": "agent_chat",
                                      "action": {"op": "clear"}})

        # 5i5. task_board: per-agent checklist held entirely in tab state.
        tb_open = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "open", "app_id": "task_board", "tab_label": "Plan",
             "params": {"title": "Research", "tasks": []}})
            if r.get("command") == "open")
        tb_ctx0 = next(r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                       if r.get("type") == "context")
        show("task_board tab (opened, not executed)", "\n".join(
            line for line in tb_ctx0.splitlines()
            if "task_board" in line.lower() or "progress:" in line.lower()
            or "next:" in line.lower() or "board:" in line.lower()
        ) or "(no task_board lines found)", 10)
        tb_add = []
        for step in ("web_search topic", "read three results", "write summary"):
            tb_add.append(next(r["data"] for r in dispatch(
                services, agent_id,
                {"command": "execute", "app_id": "task_board", "tab_label": "Plan",
                 "action": {"op": "add", "task": step}})
                if r.get("command") == "execute"))
        tb_done = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "task_board", "tab_label": "Plan",
             "action": {"op": "done", "index": 1}})
            if r.get("command") == "execute")
        tb_rm = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "task_board", "tab_label": "Plan",
             "action": {"op": "remove", "index": 2}})
            if r.get("command") == "execute")
        tb_bad = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "task_board", "tab_label": "Plan",
             "action": {"op": "done", "index": 99}})
            if r.get("command") == "execute")
        tb_show = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "task_board", "tab_label": "Plan",
             "action": {"op": "show"}})
            if r.get("command") == "execute")
        print(f"### task_board: open={tb_open['status']} adds={[a.get('total') for a in tb_add]} "
              f"done={tb_done.get('done_count')}/{tb_done.get('total')} "
              f"next={tb_done.get('next_text')!r} remove_total={tb_rm.get('total')} "
              f"bad={tb_bad.get('success')} err={tb_bad.get('error')!r} "
              f"after_bad_total={tb_show.get('total')}")
        tb_ctx = next(r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                      if r.get("type") == "context")
        show("task_board tab in context", "\n".join(
            line for line in tb_ctx.splitlines()
            if "[task_board]" in line or "Progress:" in line or "Board:" in line
            or "[x]" in line or "[ ]" in line or "Next:" in line
        ) or "(no task_board lines found)", 20)
        tb_clear = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "task_board", "tab_label": "Plan",
             "action": {"op": "clear"}})
            if r.get("command") == "execute")
        tb_tabs = next(r["data"] for r in dispatch(services, agent_id, {"command": "tabs"})
                       if r.get("command") == "tabs")
        tb_board_tabs = [t for t in tb_tabs if t.get("app_id") == "task_board"]
        print(f"### task_board: clear_total={tb_clear.get('total')} "
              f"board_tabs={len(tb_board_tabs)} labels={[t.get('tab_label') for t in tb_board_tabs]}")
        dispatch(services, agent_id,
                 {"command": "close_tab", "tab_id": tb_board_tabs[0]["tab_id"]})

        # 5j. stage_digest: collect open tabs into one compact, tab-readable digest
        def _sd_stage(aid, label, res):
            return {"app_id": aid, "tab_label": label, "result": res}

        sd_open = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "open", "app_id": "stage_digest", "tab_label": "Pipeline",
             "params": {"recipe": "search_read_edit_test"}})
            if r.get("command") == "open")
        sd_ctx0 = next(r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                       if r.get("type") == "context")
        show("stage_digest tab (not executed)", "\n".join(
            line for line in sd_ctx0.splitlines()
            if "[stage_digest]" in line or "Not executed yet" in line
        ) or "(no stage_digest lines found)", 6)

        sd_full = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "stage_digest", "tab_label": "Pipeline",
             "action": {"recipe": "search_read_edit_test",
                        "tabs": [
                            _sd_stage("file_search", "1 · Search", {"success": True, "match_count": 3, "past_action_summary": "found 3 hits"}),
                            _sd_stage("read_from_file", "2 · Read", {"success": True, "path": "/tmp/src.py", "line_count": 42}),
                            _sd_stage("edit_file", "3 · Edit", {"success": True, "path": "/tmp/src.py"}),
                            _sd_stage("terminal", "4 · Test", {"success": True, "exit_code": 0, "past_action_summary": "tests ok"}),
                        ]}})
            if r.get("command") == "execute")
        print(f"### stage_digest explicit: open={sd_open['status']} success={sd_full.get('success')} "
              f"tabs={sd_full.get('tab_count')} present={sd_full.get('present')} "
              f"missing={sd_full.get('missing')} truncated={sd_full.get('truncated')}")
        show("stage_digest digest + handoff",
             sd_full.get("digest", "") + "\nHandoff: " + sd_full.get("handoff_json", ""), 16)
        sd_ctx = next(r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                      if r.get("type") == "context")
        show("stage_digest tab in context", "\n".join(
            line for line in sd_ctx.splitlines()
            if "[stage_digest]" in line or "Tabs:" in line or "Missing:" in line
            or "Handoff:" in line or "tests ok" in line
        ) or "(no stage_digest lines found)", 16)

        sd_partial = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "stage_digest",
             "action": {"recipe": "search_read_edit_test",
                        "tabs": [
                            _sd_stage("file_search", "1 · Search", {"success": True, "match_count": 3}),
                            _sd_stage("read_from_file", "2 · Read", {"success": True}),
                            _sd_stage("edit_file", "3 · Edit", {"success": True}),
                        ]}})
            if r.get("command") == "execute")
        print(f"### stage_digest missing stage: success={sd_partial.get('success')} "
              f"present={sd_partial.get('present')} missing={sd_partial.get('missing')}")

        sd_live = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "stage_digest",
             "action": {"agent_id": agent_id, "recipe": "research", "max_tabs": 6}})
            if r.get("command") == "execute")
        print(f"### stage_digest live tabs: success={sd_live.get('success')} "
              f"source={sd_live.get('source')} tabs={sd_live.get('tab_count')} "
              f"app_ids={[t['app_id'] for t in sd_live.get('tabs', [])]} "
              f"missing={sd_live.get('missing')}")

        sd_none = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "stage_digest",
             "action": {"agent_id": ""}})
            if r.get("command") == "execute")
        print(f"### stage_digest no source: success={sd_none.get('success')} error={sd_none.get('error')!r}")

        sd_tiny = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "stage_digest",
             "action": {"max_tabs": 2, "max_chars": 200,
                        "tabs": [
                            _sd_stage("file_search", "1", {"success": True, "match_count": 3}),
                            _sd_stage("read_from_file", "2", {"success": True, "line_count": 42}),
                            _sd_stage("edit_file", "3", {"success": True}),
                            _sd_stage("terminal", "4", {"success": True}),
                        ]}})
            if r.get("command") == "execute")
        print(f"### stage_digest caps: success={sd_tiny.get('success')} "
              f"tabs={sd_tiny.get('tab_count')} truncated={sd_tiny.get('truncated')}")

        # 5k. source_notebook: per-agent evidence ledger held in tab state (offline)
        sn_open = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "open", "app_id": "source_notebook", "tab_label": "Research",
             "params": {}})
            if r.get("command") == "open")

        def _sn(action):
            act = dict(action)
            act["tab_label"] = "Research"
            return next(r["data"] for r in dispatch(
                services, agent_id,
                {"command": "execute", "app_id": "source_notebook", "action": act})
                if r.get("command") == "execute")

        sn_add = _sn({"op": "add", "url": "https://Example.org/a/", "title": "Article A",
                      "claim": "X is true", "quote": "X because Y", "tags": "research"})
        sn_dup = _sn({"op": "add", "url": "https://example.org/a", "tags": "dup"})
        _sn({"op": "add", "url": "https://example.org/b", "title": "B", "claim": "B false"})
        sn_visit = _sn({"op": "visit", "index": 1})
        sn_bad = _sn({"op": "remove", "index": 99})
        sn_draft = _sn({"op": "draft", "draft_title": "Findings"})
        print(f"### source_notebook: open={sn_open['status']} add={sn_add.get('success')} "
              f"duplicate={sn_dup.get('duplicate')} total={sn_dup.get('total')} "
              f"visited={sn_visit.get('visited_count')} next={sn_visit.get('next_unvisited')} "
              f"bad_index_ok={not sn_bad.get('success')} draft={sn_draft.get('success')}")
        sn_ctx = next(r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                      if r.get("type") == "context")
        show("source_notebook tab in context", "\n".join(
            line for line in sn_ctx.splitlines()
            if "[source_notebook]" in line or "Sources:" in line or "Next:" in line
            or "Draft:" in line or "Claim:" in line or "Quote:" in line
        ) or "(no source_notebook lines found)", 20)
        _sn({"op": "clear"})

        # 5l. patch_apply: parse a reviewed unified diff -> dry-run / confirm gate /
        # atomic write to a path-guarded working-dir file, then READ context.
        patch_target = work / "patch_me.txt"
        patch_target.write_text("alpha\nbeta\ngamma\n")
        patch_diff = (
            "--- a/patch_me.txt\n"
            "+++ b/patch_me.txt\n"
            "@@ -1,3 +1,3 @@\n"
            " alpha\n"
            "-beta\n"
            "+BETA\n"
            " gamma\n"
        )
        pa_open = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "open", "app_id": "patch_apply", "tab_label": "Apply", "params": {}})
            if r.get("command") == "open")
        pa_ctx0 = next(r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                       if r.get("type") == "context")
        show("patch_apply tab (not executed)", "\n".join(
            line for line in pa_ctx0.splitlines()
            if "[patch_apply]" in line or "Not executed yet" in line
        ) or "(no patch_apply lines found)", 6)
        pa_dry = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "patch_apply", "tab_label": "Apply",
             "action": {"diff": patch_diff, "dry_run": True, "working_dir": str(work)}})
            if r.get("command") == "execute")
        print(f"### patch_apply dry-run: open={pa_open['status']} success={pa_dry.get('success')} "
              f"would_apply={pa_dry.get('would_apply')} written={pa_dry.get('written')} "
              f"applied={pa_dry.get('hunks_applied')} file={patch_target.read_text()!r}")
        pa_noconfirm = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "patch_apply", "tab_label": "Apply",
             "action": {"diff": patch_diff, "dry_run": False, "confirm": False, "working_dir": str(work)}})
            if r.get("command") == "execute")
        print(f"### patch_apply no-confirm: success={pa_noconfirm.get('success')} "
              f"written={pa_noconfirm.get('written')} error={pa_noconfirm.get('error')!r}")
        pa_apply = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "patch_apply", "tab_label": "Apply",
             "action": {"diff": patch_diff, "dry_run": False, "confirm": True, "working_dir": str(work)}})
            if r.get("command") == "execute")
        print(f"### patch_apply confirm: success={pa_apply.get('success')} "
              f"written={pa_apply.get('written')} applied={pa_apply.get('hunks_applied')} "
              f"changed={pa_apply.get('changed')} file={patch_target.read_text()!r}")
        pa_ctx = next(r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                      if r.get("type") == "context")
        show("patch_apply tab in context", "\n".join(
            line for line in pa_ctx.splitlines()
            if "[patch_apply]" in line or "Apply" in line or "would_apply" in line
            or "hunks" in line.lower() or "patch_me.txt" in line or "Verify:" in line
        ) or "(no patch_apply lines found)", 16)
        pa_stale = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "patch_apply",
             "action": {"diff": patch_diff.replace("-beta\n+BETA", "-NOPE\n+BAD"),
                        "dry_run": False, "confirm": True, "working_dir": str(work)}})
            if r.get("command") == "execute")
        print(f"### patch_apply stale hunk: success={pa_stale.get('success')} "
              f"failed={pa_stale.get('hunks_failed')} written={pa_stale.get('written')} "
              f"file={patch_target.read_text()!r}")
        pa_outside = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "patch_apply",
             "action": {"diff": ("--- a//etc/passwd\n+++ b//etc/passwd\n"
                                 "@@ -1 +1 @@\n-root\n+ hacked\n"),
                        "dry_run": True, "working_dir": str(work)}})
            if r.get("command") == "execute")
        print(f"### patch_apply outside path: success={pa_outside.get('success')} "
              f"failed_files={pa_outside.get('failed_files')}")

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

        # 8. issue #101 protocol-loop check: the simulator (_dispatch) and the
        # production AgentRunner must accept the SAME command input forms. Drive
        # all three previously-simulator-only forms through BOTH paths and read
        # the effect (an opened, labeled tab) with our own eyes.
        from core.agent.runner import AgentRunner

        runner = AgentRunner(
            app_tab_mgr=services["app_tab_mgr"],
            endpoint_mgr=None,  # _handle_commands_in_order never uses the LLM endpoint
            agent_mgr=services["agent_mgr"],
            past_actions_svc=services.get("past_actions_svc"),
            notes_manager=services.get("notes_manager"),
            diary_svc=services.get("diary_svc"),
            alarm_svc=services.get("alarm_svc"),
            agent_app_mgr=services.get("agent_app_mgr"),
            time_svc=services.get("time_svc"),
        )
        agent_obj = services["agent_mgr"].get_agent(agent_id)

        def _open_labels():
            tabs = next(r["data"] for r in dispatch(services, agent_id, {"command": "tabs"})
                        if r.get("command") == "tabs")
            return {t.get("tab_label") for t in tabs}

        probes = [
            ("bare-key JSON", '{command: "open", app_id: "list_directory", tab_label: "__LABEL__"}'),
            ("shortcut-key object", '{"open_app": {"app_id": "list_directory", "tab_label": "__LABEL__"}}'),
            ("open alias", '{"command": "open", "app_id": "list_directory", "tab_label": "__LABEL__"}'),
        ]
        for idx, (name, template) in enumerate(probes, 1):
            sim_label = f"Probe{idx}Sim"
            run_label = f"Probe{idx}Runner"
            dispatch(services, agent_id, template.replace("__LABEL__", sim_label))
            sim_opened = sim_label in _open_labels()
            runner._handle_commands_in_order(template.replace("__LABEL__", run_label), agent_obj, agent_id)
            run_opened = run_label in _open_labels()
            print(f"### #101 form '{name}': simulator_opened={sim_opened} runner_opened={run_opened}")

        # 8b. issue #063: list_diary must be observable in BOTH paths. The
        # simulator emits a {"type":"result"} payload; the runner must surface
        # the same entries in-turn (injected response + command_results) without
        # adding a duplicate free-form "response" past action. READ both below.
        import json as _i63_json
        # Fresh agent so the diary entry stays short and inside the runner's
        # intentional content[:2000] cap (see issue #073 for the sim truncation
        # drift); that keeps this parity observation deterministic.
        _i63_agent = services["agent_mgr"].create_agent(name="i63-parity").agent_id
        _i63_diary = services.get("diary_svc")
        _i63_diary.append_diary(
            _i63_agent, "issue063 parity sentinel", time_svc=services.get("time_svc"))
        _i63_sim = dispatch(services, _i63_agent, {"command": "list_diary"})
        _i63_sim_data = next((r["data"] for r in _i63_sim
                              if r.get("command") == "list_diary"), {})
        _i63_sim_visible = "issue063 parity sentinel" in _i63_json.dumps(
            _i63_sim_data.get("entries", []))
        _i63_pa = services.get("past_actions_svc")
        _i63_before = _i63_pa.count_actions(_i63_agent) if _i63_pa else 0
        _i63_agent_obj = services["agent_mgr"].get_agent(_i63_agent)
        _i63_runner = AgentRunner(
            app_tab_mgr=services["app_tab_mgr"], endpoint_mgr=None,
            agent_mgr=services["agent_mgr"], past_actions_svc=_i63_pa,
            notes_manager=services.get("notes_manager"), diary_svc=_i63_diary,
            alarm_svc=services.get("alarm_svc"), agent_app_mgr=services.get("agent_app_mgr"),
            time_svc=services.get("time_svc"))
        _i63_resp, _i63_wait, _i63_cmd_results, _i63_result_only = \
            _i63_runner._handle_commands_in_order('{"command":"list_diary"}',
                                                  _i63_agent_obj, _i63_agent)
        _i63_after = _i63_pa.count_actions(_i63_agent) if _i63_pa else 0
        _i63_run_visible = ("issue063 parity sentinel" in _i63_resp) or any(
            "issue063 parity sentinel" in _i63_json.dumps(c) for c in _i63_cmd_results)
        print(f"### #063 simulator list_diary: result_payload={bool(_i63_sim_data)} "
              f"entries_visible={_i63_sim_visible}")
        print(f"### #063 runner list_diary: in_response={'issue063 parity sentinel' in _i63_resp} "
              f"command_results={[c.get('command') for c in _i63_cmd_results]} "
              f"entries_visible={_i63_run_visible} result_only={_i63_result_only} "
              f"new_past_actions={_i63_after - _i63_before}")

        # 8b2. issue #074: write_diary must be observable in BOTH paths. The
        # simulator emits a {"type":"result"} payload from append_diary and
        # records it; the runner must now capture that result, surface it
        # in-turn (injected response + command_results) and record one compact
        # past action — with no duplicate free-form "response" row. READ both.
        _i74_agent = services["agent_mgr"].create_agent(name="i74-parity").agent_id
        _i74_sim = dispatch(services, _i74_agent,
                            {"command": "write_diary", "content": "issue074 parity sentinel"})
        _i74_sim_data = next((r["data"] for r in _i74_sim
                              if r.get("command") == "write_diary"), {})
        _i74_pa = services.get("past_actions_svc")
        _i74_before = _i74_pa.count_actions(_i74_agent) if _i74_pa else 0
        _i74_agent_obj = services["agent_mgr"].get_agent(_i74_agent)
        _i74_resp, _i74_wait, _i74_cmd_results, _i74_result_only = \
            _i63_runner._handle_commands_in_order(
                '{"command":"write_diary","content":"issue074 runner sentinel"}',
                _i74_agent_obj, _i74_agent)
        _i74_after = _i74_pa.count_actions(_i74_agent) if _i74_pa else 0
        _i74_visible = any(
            c.get("command") == "write_diary" and c.get("data", {}).get("success")
            for c in _i74_cmd_results)
        print(f"### #074 simulator write_diary: result={_i74_sim_data}")
        print(f"### #074 runner write_diary: in_response={'write_diary result' in _i74_resp} "
              f"command_results={[c.get('command') for c in _i74_cmd_results]} "
              f"outcome_visible={_i74_visible} result_only={_i74_result_only} "
              f"new_past_actions={_i74_after - _i74_before}")
        print(f"### #074 runner response: {_i74_resp!r}")

        # 8c. issue #067: the brace-delimited JSON command scanner must be ONE
        # shared implementation used by both the simulator and the production
        # runner, so protocol parsing cannot drift. Drive embedded/multiple
        # commands, escaped quotes and malformed blocks through the shared
        # helper and both dispatch paths, then READ the results below.
        from core.agent.command_input import parse_json_block as _i67_parse
        from core.agent import runner as _i67_runner_mod
        from sim_agent_service import simulator as _i67_sim_mod
        import inspect as _i67_inspect

        # (a) single source of truth: both paths delegate to the shared helper.
        _i67_runner_parse = _i67_runner_mod.AgentRunner._parse_json_block
        _i67_sim_parse = _i67_sim_mod._parse_json_block
        print(f"### #067 shared scanner module={_i67_inspect.getsourcefile(_i67_parse)} "
              f"runner_delegates={'_parse_json_block_shared(' in _i67_inspect.getsource(_i67_runner_parse)} "
              f"sim_delegates={'_parse_json_block_shared(' in _i67_inspect.getsource(_i67_sim_parse)}")

        # (b) direct scan: multiple blocks, a '}' inside a quoted string,
        # escaped quotes, and a malformed block — historical behavior retained.
        _i67_text = ('lead {"command":"open_app","tab_label":"I67-A"} '
                     '{"command":"open_app","tab_label":"I67-B","note":"a } and \\"q\\""} tail')
        _i67_pos, _i67_seen = 0, []
        while True:
            _i67_b = _i67_text.find('{', _i67_pos)
            if _i67_b == -1:
                break
            try:
                _i67_obj, _i67_pos = _i67_parse(_i67_text, _i67_b)
                _i67_seen.append(_i67_obj)
            except Exception:
                _i67_pos = _i67_b + 1
        print(f"### #067 embedded scan: blocks={len(_i67_seen)} "
              f"labels={[o.get('tab_label') for o in _i67_seen]} "
              f"note_with_brace_and_quote={_i67_seen[1].get('note') if len(_i67_seen) > 1 else None!r}")
        try:
            _i67_parse('{"broken": ', 0)
            _i67_mal_res = 'parsed'
        except Exception as _e:
            _i67_mal_res = type(_e).__name__
        print(f"### #067 malformed block -> {_i67_mal_res} (no crash)")

        # (c) both dispatch paths accept the SAME embedded/multiple command
        # forms. Use the main agent (apps installed) and read opened labels.
        def _i67_labels():
            _tabs = next(r["data"] for r in dispatch(services, agent_id, {"command": "tabs"})
                         if r.get("command") == "tabs")
            return {t.get("tab_label") for t in _tabs}

        _i67_raw = ('prefix {"command":"open_app","app_id":"list_directory","tab_label":"I67Sim1"} '
                    'mid {"command":"open_app","app_id":"read_from_file","tab_label":"I67Sim2"} end')
        dispatch(services, agent_id, _i67_raw)
        _i67_sim_labels = _i67_labels()
        _i67_runner = AgentRunner(
            app_tab_mgr=services["app_tab_mgr"], endpoint_mgr=None,
            agent_mgr=services["agent_mgr"], past_actions_svc=services.get("past_actions_svc"),
            notes_manager=services.get("notes_manager"), diary_svc=services.get("diary_svc"),
            alarm_svc=services.get("alarm_svc"), agent_app_mgr=services.get("agent_app_mgr"),
            time_svc=services.get("time_svc"))
        _i67_agent_obj = services["agent_mgr"].get_agent(agent_id)
        _i67_runner._handle_commands_in_order(_i67_raw.replace("I67Sim", "I67Run"),
                                              _i67_agent_obj, agent_id)
        _i67_run_labels = _i67_labels()
        print(f"### #067 both-path embedded multipart: "
              f"simulator={sorted(l for l in _i67_sim_labels if l and l.startswith('I67Sim'))} "
              f"runner={sorted(l for l in _i67_run_labels if l and l.startswith('I67Run'))}")

        # 9. issue #107: a model-supplied execute action must NOT override the
        # harness-owned keys (agent_id, _app_config, _tab_label, any _-prefixed
        # key). Drive BOTH dispatch paths with a capture handler and read the
        # exact action dict that reaches execute() with our own eyes.
        from core.app.app_manager import AppHandler as _AppHandler

        class _CaptureHandler(_AppHandler):
            def __init__(self):
                super().__init__()
                self.seen = None

            def generate_interface(self, params, tab_label=None):
                return "capture"

            def execute(self, params):
                self.seen = dict(params)
                return {"success": True, "past_action_summary": "captured"}

        _capture = _CaptureHandler()
        _orig_handler = services["app_tab_mgr"]._handlers["stage_digest"]
        services["app_tab_mgr"]._handlers["stage_digest"] = _capture
        services["agent_app_mgr"].set_app_config(
            agent_id, "stage_digest", '{"marker": "trusted-config"}')
        _spoof = {
            "agent_id": "spoofed-agent",
            "_app_config": {"allowed_hosts": ["127.0.0.1"]},
            "_tab_label": "spoofed-tab",
            "_evil": "should-be-stripped",
            "benign": "kept",
        }

        def _show_capture(path):
            seen = _capture.seen or {}
            print(f"### #107 {path} action: agent_id={seen.get('agent_id')!r} "
                  f"_app_config={seen.get('_app_config')!r} "
                  f"_tab_label={seen.get('_tab_label')!r} "
                  f"_evil_present={'_evil' in seen} benign={seen.get('benign')!r}")

        try:
            dispatch(services, agent_id, {
                "command": "execute", "app_id": "stage_digest",
                "tab_label": "TrustedLabel", "action": _spoof})
            _show_capture("simulator")

            _capture.seen = None
            runner._handle_commands_in_order(
                '{"command":"execute","app_id":"stage_digest",'
                '"tab_label":"TrustedLabel","action":'
                + __import__("json").dumps(_spoof) + "}",
                agent_obj, agent_id)
            _show_capture("runner")
        finally:
            services["app_tab_mgr"]._handlers["stage_digest"] = _orig_handler

        # 10. issue #033: batch_get_recent_actions must return only the newest
        # max_count rows per agent (bounded query, no full-history scan), still
        # capped and in chronological order, matching the single-agent path.
        pas = services.get("past_actions_svc")
        peer_agent = services["agent_mgr"].create_agent(name="batch-peer").agent_id
        for aid, prefix in ((agent_id, "main"), (peer_agent, "peer")):
            for i in range(1, 7):
                pas.record_action(aid, "assistant", f"{prefix}-action-{i}")
        batch = pas.batch_get_recent_actions([agent_id, peer_agent], 3)
        for aid, prefix in ((agent_id, "main"), (peer_agent, "peer")):
            sl = batch.get(aid, [])
            single = pas.get_recent_actions(aid, 3)
            print(f"### #033 batch {prefix}: n={len(sl)} "
                  f"order={[r.content for r in sl]} "
                  f"matches_get_recent={[r.content for r in sl] == [r.content for r in single]}")
        zero = pas.batch_get_recent_actions([agent_id], 0)
        print(f"### #033 batch ids={sorted(batch)} zero_cap_empty={all(not v for v in zero.values())}")

        # 5j. issue #126: a non-string ``command`` value must be tolerated in
        # the simulator exactly as the runner tolerates it (coerce to str),
        # never crash _dispatch with AttributeError on .lower().
        _nc_cases = [5, ["context"], {"x": 1}, None]
        for _nc_val in _nc_cases:
            try:
                _nc_res = dispatch(services, agent_id, {"command": _nc_val})
                print(f"### #126 non-string command {_nc_val!r}: "
                      f"types={[r.get('type') for r in _nc_res]} "
                      f"errors={[r.get('error') for r in _nc_res if r.get('type') == 'error']}")
            except Exception as _nc_exc:
                print(f"### #126 non-string command {_nc_val!r}: CRASH "
                      f"{type(_nc_exc).__name__}: {_nc_exc}")

        # 5k. issue #127: a title-only edit_note (no ``content``) must be a
        # no-op in BOTH paths — the note body is preserved. The simulator used
        # to default content to "" and erase it while the runner no-oped.
        _nm = services.get("notes_manager")
        if _nm is not None:
            _nid = _nm.create_note(agent_id, title="Original", content="body to preserve")
            _before = _nm.get_note(_nid)["content"]
            # simulator path: no "content" key at all (title-only edit)
            _sim_res = dispatch(services, agent_id, {"command": "edit_note", "note_id": _nid,
                                                      "title": "Sim-only title"})
            _after_sim = _nm.get_note(_nid)
            # production runner path: same command shape, JSON string
            runner._handle_commands_in_order(
                '{"command":"edit_note","note_id":"%s","title":"Runner-only title"}' % _nid,
                agent_obj, agent_id)
            _after_run = _nm.get_note(_nid)
            print(f"### #127 edit_note no-content: before={_before!r} "
                  f"sim_body={_after_sim['content']!r} sim_title={_after_sim['title']!r} "
                  f"runner_body={_after_run['content']!r} runner_title={_after_run['title']!r} "
                  f"sim_results={[r.get('type') for r in _sim_res]}")
            # control: a real edit with content still applies in both paths
            _ctl = dispatch(services, agent_id, {"command": "edit_note", "note_id": _nid,
                                                 "content": "new body", "title": "Real edit"})
            _after_ctl = _nm.get_note(_nid)
            print(f"### #127 edit_note with content: body={_after_ctl['content']!r} "
                  f"title={_after_ctl['title']!r} "
                  f"results={[r.get('type') for r in _ctl]}")

        # 5L. issue #041: soft assembled-context budget with deterministic,
        # ephemeral compaction of the largest non-persistent app tabs. Persistent
        # /system tabs and tab ids are preserved; stored interface_text is not
        # touched, so restoring the budget restores the full context.
        _mgr = services["app_tab_mgr"]
        _orig_budget = _mgr.context_char_budget
        _ctx_default = next(r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                            if r.get("type") == "context")
        _test_budget = 22000  # above the protected persistent/system-tab floor
        _mgr.context_char_budget = _test_budget
        _ctx_budgeted = next(r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                             if r.get("type") == "context")
        _mgr.context_char_budget = _orig_budget
        _ctx_restored = next(r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                             if r.get("type") == "context")
        def _cw(text):
            return next((ln.strip() for ln in text.splitlines() if "Tokens:" in ln), "(none)")

        print(f"### #041 context budget: default_len={len(_ctx_default)} "
              f"budgeted_len={len(_ctx_budgeted)} (budget={_test_budget}) "
              f"restored_len={len(_ctx_restored)} | "
              f"markers default/budgeted/restored="
              f"{_ctx_default.count('[compacted:')}/{_ctx_budgeted.count('[compacted:')}/"
              f"{_ctx_restored.count('[compacted:')}")
        print(f"### #041 context-window usage (post-compaction should drop): "
              f"default={_cw(_ctx_default)!r} budgeted={_cw(_ctx_budgeted)!r} "
              f"restored={_cw(_ctx_restored)!r}")
        _bl = _ctx_budgeted.splitlines()
        _pair = []
        for _i, _ln in enumerate(_bl):
            if "[compacted:" in _ln:
                if _i > 0:
                    _pair.append(_bl[_i - 1])
                _pair.append(_ln)
        show("#041 compacted tabs (header + marker)", "\n".join(_pair[:12])
             or "(no compacted lines found)", 12)
        show("#041 persistent tabs kept intact under budget", "\n".join(
            line for line in _ctx_budgeted.splitlines()
            if "persistent tab" in line or "[Notes]" in line or "[Diary]" in line
            or "[Time]" in line or "[Past Actions]" in line
        ) or "(no persistent tab lines found)", 14)

        # 11. issue #042: production runner must record the SAME structured
        # assistant past actions as the simulator for config / set_alarm /
        # acknowledge_alarm / wait / wait_until. Drive both paths against clean
        # agents and READ both __past_actions__ tails side by side (observe,
        # don't assert). The runner object + agent_obj above are reused.
        import json as _i42_json
        _i42_pa = services.get("past_actions_svc")
        _i42_cmds = [
            {"command": "config", "max_past_actions": 20},
            {"command": "config", "max_past_actions": 1},          # error case
            {"command": "set_alarm", "time": "2099-01-01T00:00:00+00:00", "message": "i42"},
            {"command": "acknowledge_alarm", "alarm_id": "no-such-alarm"},  # error case
            {"command": "wait", "duration": 0.25},
            {"command": "wait_until", "time": "2099-01-01T00:00:00+00:00"},
        ]

        def _i42_new_agent(label):
            aid = services["agent_mgr"].create_agent(name=label).agent_id
            services["agent_mgr"].update_agent(aid, agent_can_change_max_past_actions=True)
            return aid

        def _i42_history(aid):
            # The simulator echoes each command as a "user" row before its
            # "assistant" result row; the runner command handler only emits the
            # structured assistant rows. Compare those (issue #042's contract).
            rows = _i42_pa.get_recent_actions(aid, len(_i42_cmds) * 2 + 2)
            return [rec.content for rec in rows if rec.role == "assistant"]

        def _i42_shapes(aid):
            shapes = []
            for content in _i42_history(aid):
                try:
                    shapes.append(tuple(sorted(_i42_json.loads(content).keys())))
                except Exception:
                    shapes.append(("non-json",))
            return shapes

        _i42_sim_agent = _i42_new_agent("issue042-sim")
        for _c in _i42_cmds:
            dispatch(services, _i42_sim_agent, _c)

        _i42_run_agent = _i42_new_agent("issue042-runner")
        _i42_run_obj = services["agent_mgr"].get_agent(_i42_run_agent)
        for _c in _i42_cmds:
            runner._handle_commands_in_order(_i42_json.dumps(_c), _i42_run_obj, _i42_run_agent)

        show("#042 simulator __past_actions__ tail", "\n".join(_i42_history(_i42_sim_agent)), 12)
        show("#042 runner __past_actions__ tail", "\n".join(_i42_history(_i42_run_agent)), 12)
        _sim_shapes = _i42_shapes(_i42_sim_agent)
        _run_shapes = _i42_shapes(_i42_run_agent)
        print(f"### #042 parity: sim_rows={len(_sim_shapes)} runner_rows={len(_run_shapes)} "
              f"payload_keys_match={_sim_shapes == _run_shapes}")
        for _idx, (_ss, _rs) in enumerate(zip(_sim_shapes, _run_shapes), 1):
            print(f"### #042 row {_idx}: sim={_ss} runner={_rs} match={_ss == _rs}")

        # 11b. issue #044: wait / wait_until responses must carry a refreshed
        # context snapshot like every other state-changing simulator command.
        # READ the result-stream shapes (observe, don't assert).
        _i44_agent = _i42_new_agent("issue044-observe")
        for _c in (
            {"command": "wait", "duration": 0.01},
            {"command": "wait", "duration": 0},                       # error path
            {"command": "wait_until", "time": "2099-01-01T00:00:00+00:00"},
            {"command": "wait_until", "time": "not-a-time"},          # error path
        ):
            _rs = dispatch(services, _i44_agent, _c)
            _arg = _c.get("duration", _c.get("time"))
            print(f"### #044 {_c['command']}({_arg}) -> "
                  f"types={[r.get('type') for r in _rs]} "
                  f"has_context={any(r.get('type') == 'context' for r in _rs)}")

        # 11c. issue #058: `config max_past_actions` must bound the value in
        # BOTH the simulator (the contract) and the production runner, so an
        # agent cannot inflate every rebuilt context. Drive both paths with the
        # same three values and READ the observable outcomes (don't assert).
        _i58_cmds = [
            {"command": "config", "max_past_actions": 20},          # valid
            {"command": "config", "max_past_actions": 1},           # below min
            {"command": "config", "max_past_actions": 999999999},   # above cap
        ]
        _i58_sim_agent = _i42_new_agent("issue058-sim")
        for _c in _i58_cmds:
            _rs = dispatch(services, _i58_sim_agent, _c)
            _payload = next((r.get("data") for r in _rs
                             if r.get("type") in ("result", "error")), None)
            _stored = services["agent_mgr"].get_agent(_i58_sim_agent).max_past_actions
            print(f"### #058 sim config({_c['max_past_actions']}) -> "
                  f"types={[r.get('type') for r in _rs]} payload={_payload} stored={_stored}")

        _i58_run_agent = _i42_new_agent("issue058-runner")
        _i58_run_obj = services["agent_mgr"].get_agent(_i58_run_agent)
        for _c in _i58_cmds:
            runner._handle_commands_in_order(_i42_json.dumps(_c), _i58_run_obj, _i58_run_agent)
            _rows = _i42_pa.get_recent_actions(_i58_run_agent, 1)
            _last = _rows[0].content if _rows else None
            print(f"### #058 runner config({_c['max_past_actions']}) -> "
                  f"stored={_i58_run_obj.max_past_actions} last_outcome={_last}")

        # 5g5f. dup_code_scan: read-only AST clone detector -> shingle-dice clone
        # pairs with line refs + hand-offs, then READ context.
        import json as _obs_json

        _dcs = work / "dup_clone_fixtures"
        _dcs.mkdir(parents=True, exist_ok=True)
        (_dcs / "a.py").write_text(
            "def normalize(value, keep_case=False):\n"
            "    text = value.strip()\n"
            "    if not keep_case:\n"
            "        text = text.lower()\n"
            "    return text.replace(' ', '_')\n"
        )
        (_dcs / "b.py").write_text(
            "def normalize(value, keep_case=False):\n"
            "    text = value.strip()\n"
            "    if not keep_case:\n"
            "        text = text.lower()\n"
            "    result = text.replace(' ', '_')\n"
            "    return result\n"
        )
        (_dcs / "c.py").write_text(
            "def compute_total(items, tax_rate, discount):\n"
            "    subtotal = sum(items)\n"
            "    adjusted = subtotal - discount\n"
            "    return adjusted * tax_rate\n"
        )
        (_dcs / "broken.py").write_text("def broken(:\n    pass\n")

        _dcs_open = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "open", "app_id": "dup_code_scan", "tab_label": "Clones", "params": {}})
            if r.get("command") == "open")
        _dcs_ctx0 = next(r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                         if r.get("type") == "context")
        show("dup_code_scan tab (not executed)", "\n".join(
            line for line in _dcs_ctx0.splitlines()
            if "[dup_code_scan]" in line or "Not executed yet" in line
        ) or "(no dup_code_scan lines found)", 6)

        def _dcs_exec(action):
            return next(r["data"] for r in dispatch(
                services, agent_id,
                {"command": "execute", "app_id": "dup_code_scan", "tab_label": "Clones",
                 "action": action})
                if r.get("command") == "execute")

        def _paste(hint, app_id=None):
            parsed = _obs_json.loads(hint)
            return next(r["data"] for r in dispatch(
                services, agent_id,
                {"command": "execute", "app_id": app_id or parsed.get("app_id"),
                 "action": parsed.get("action", parsed)})
                if r.get("command") == "execute")

        _dcs_scan = _dcs_exec({"paths_json": _obs_json.dumps(
            [str(_dcs / "a.py"), str(_dcs / "b.py"), str(_dcs / "c.py"), str(_dcs / "broken.py")])})
        print(f"### dup_code_scan scan: open={_dcs_open['status']} "
              f"success={_dcs_scan.get('success')} files={_dcs_scan.get('files_scanned')} "
              f"units={_dcs_scan.get('units')} pairs={_dcs_scan.get('dup_count')} "
              f"clean={_dcs_scan.get('clean')} skipped={_dcs_scan.get('skipped')}")
        print(f"### dup_code_scan pair rows: "
              f"{[(p['a']['name'], p['b']['name'], p['similarity'], p['kind']) for p in _dcs_scan.get('pairs', [])]}")
        _dcs_read = _paste(_dcs_scan["read_hint"])
        _dcs_impact = _paste(_dcs_scan["impact_hint"])
        print(f"### dup_code_scan -> read_from_file: success={_dcs_read.get('success')} "
              f"path={_dcs_read.get('path')!r}")
        print(f"### dup_code_scan -> change_impact: success={_dcs_impact.get('success')} "
              f"target={_dcs_impact.get('target')!r} found={_dcs_impact.get('found')}")
        _dcs_list = _dcs_exec({"op": "list"})
        print(f"### dup_code_scan list: success={_dcs_list.get('success')} "
              f"pairs={_dcs_list.get('dup_count')} clean={_dcs_list.get('clean')}")
        _dcs_ctx = next(r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                        if r.get("type") == "context")
        show("dup_code_scan tab in context (clone pair)", "\n".join(
            line for line in _dcs_ctx.splitlines()
            if "HARNESS" not in line and "YOU:" not in line
            and ("[dup_code_scan]" in line or "Pairs:" in line or "Next:" in line
                 or "~" in line or "skip:" in line)
        ) or "(no dup_code_scan lines found)", 16)

        _dcs_hi = _dcs_exec({"paths_json": _obs_json.dumps(
            [str(_dcs / "a.py"), str(_dcs / "b.py")]), "threshold": "0.99"})
        print(f"### dup_code_scan threshold=0.99: pairs={_dcs_hi.get('dup_count')} "
              f"clean={_dcs_hi.get('clean')}")
        _dcs_ex = _dcs_exec({"paths_json": _obs_json.dumps(
            [str(_dcs / "a.py"), str(_dcs / "b.py")]), "exact_threshold": "0.5"})
        print(f"### dup_code_scan exact_threshold=0.5: pairs={_dcs_ex.get('dup_count')} "
              f"exact={_dcs_ex.get('exact_count')}")
        _dcs_short = _dcs_exec({"paths_json": _obs_json.dumps(
            [str(_dcs / "a.py"), str(_dcs / "b.py")]), "min_tokens": 100})
        print(f"### dup_code_scan min_tokens=100: units={_dcs_short.get('units')} "
              f"pairs={_dcs_short.get('dup_count')} short_skipped={len(_dcs_short.get('skipped', []))}")

        _lit_a = ("def scale(value, factor, base=1):\n"
                  "    result = value * factor\n"
                  "    if base:\n"
                  "        result += base\n"
                  "    return result + 10\n")
        _lit_b = ("def scale(value, factor, base=1):\n"
                  "    result = value * factor\n"
                  "    if base:\n"
                  "        result += base\n"
                  "    return result + 99\n")
        _dcs_inline = _dcs_exec({"sources_json": _obs_json.dumps(
            [{"name": "x.py", "code": _lit_a}, {"name": "y.py", "code": _lit_b}])})
        print(f"### dup_code_scan inline sources: success={_dcs_inline.get('success')} "
              f"files={_dcs_inline.get('files_scanned')} pairs={_dcs_inline.get('dup_count')} "
              f"clean={_dcs_inline.get('clean')}")

        _dcs_out = _dcs_exec({"paths_json": '["/etc/passwd"]'})
        _dcs_bad = _dcs_exec({"paths_json": "not json"})
        print(f"### dup_code_scan path-guard: success={_dcs_out.get('success')} "
              f"error={_dcs_out.get('error')!r}")
        print(f"### dup_code_scan bad JSON: success={_dcs_bad.get('success')} "
              f"error={_dcs_bad.get('error')!r}")
        _dcs_cap = _dcs_exec({"paths_json": _obs_json.dumps(
            [str(_dcs / "a.py"), str(_dcs / "b.py"), str(_dcs / "c.py")]),
            "max_files": 1, "max_pairs": 1, "max_chars": 5})
        print(f"### dup_code_scan caps: success={_dcs_cap.get('success')} "
              f"files={_dcs_cap.get('files_scanned')} pairs={len(_dcs_cap.get('pairs', []))} "
              f"truncated={_dcs_cap.get('truncated')}")
        _dcs_tabs = next(r["data"] for r in dispatch(services, agent_id, {"command": "tabs"})
                         if r.get("command") == "tabs")
        print(f"### dup_code_scan single tab: tabs="
              f"{len([t for t in _dcs_tabs if t.get('app_id') == 'dup_code_scan'])}")
        _dcs_clear = _dcs_exec({"op": "clear"})
        print(f"### dup_code_scan clear: success={_dcs_clear.get('success')} "
              f"pairs={_dcs_clear.get('dup_count')}")
        dispatch(services, agent_id, {"command": "close", "tab_id": _dcs_open.get("tab_id", "")})

        # 5g5g. sast_scan: read-only AST security auditor -> fixed detector table,
        # severity counts, safe flag + hand-offs, then READ context.
        _ss = work / "sast_fixtures"
        _ss.mkdir(parents=True, exist_ok=True)
        (_ss / "bad.py").write_text(
            "import os, subprocess, pickle, hashlib, requests\n"
            "def run(cmd, user_input):\n"
            "    eval(cmd)\n"
            "    subprocess.run(cmd, shell=True)\n"
            "    pickle.loads(b'x')\n"
            "    cursor.execute('SELECT ' + user_input)\n"
            "    hashlib.md5(b'x')\n"
            "    assert user_input\n"
            "    requests.get('http://x')\n"
            "    try:\n"
            "        pass\n"
            "    except Exception:\n"
            "        pass\n"
            "    return '/etc/shadow'\n"
        )
        (_ss / "clean.py").write_text(
            "def add(a, b):\n    return a + b\n"
        )
        (_ss / "broken.py").write_text("def broken(:\n    pass\n")

        _ss_open = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "open", "app_id": "sast_scan", "tab_label": "Audit", "params": {}})
            if r.get("command") == "open")
        _ss_ctx0 = next(r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                        if r.get("type") == "context")
        show("sast_scan tab (not executed)", "\n".join(
            line for line in _ss_ctx0.splitlines()
            if "[sast_scan]" in line or "Not executed yet" in line
        ) or "(no sast_scan lines found)", 6)

        def _ss_exec(action):
            return next(r["data"] for r in dispatch(
                services, agent_id,
                {"command": "execute", "app_id": "sast_scan", "tab_label": "Audit",
                 "action": action})
                if r.get("command") == "execute")

        _ss_audit = _ss_exec({"paths": _obs_json.dumps(
            [str(_ss / "bad.py"), str(_ss / "clean.py"), str(_ss / "broken.py")])})
        print(f"### sast_scan audit: open={_ss_open['status']} "
              f"success={_ss_audit.get('success')} files={_ss_audit.get('files_scanned')} "
              f"counts={_ss_audit.get('counts')} safe={_ss_audit.get('safe')} "
              f"must_review={_ss_audit.get('must_review')} skipped={_ss_audit.get('skipped')}")
        print(f"### sast_scan finding rows: "
              f"{[(r['severity'], r['rule'], r['line']) for r in _ss_audit.get('rows', [])]}")
        _ss_focus = _paste(_ss_audit["focus_hint"])
        _ss_impact = _paste(_ss_audit["impact_hint"])
        _ss_gate = _paste(_ss_audit["gate_hint"], "change_scorecard")
        print(f"### sast_scan -> read_from_file: success={_ss_focus.get('success')} "
              f"path={_ss_focus.get('path')!r}")
        print(f"### sast_scan -> change_impact: success={_ss_impact.get('success')} "
              f"target={_ss_impact.get('target')!r}")
        print(f"### sast_scan -> change_scorecard: success={_ss_gate.get('success')} "
              f"ready={_ss_gate.get('ready')} score={_ss_gate.get('score')}")
        _ss_ctx_audit = next(r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                             if r.get("type") == "context")
        show("sast_scan tab in context (findings)", "\n".join(
            line for line in _ss_ctx_audit.splitlines()
            if "HARNESS" not in line and "YOU:" not in line
            and ("[sast_scan]" in line or "High:" in line or "Safe:" in line
                 or "high " in line or "Next:" in line or "Gate:" in line)
        ) or "(no sast_scan lines found)", 16)

        _ss_high = _ss_exec({"paths": _obs_json.dumps([str(_ss / "bad.py")]),
                             "severity_floor": "high"})
        print(f"### sast_scan floor=high: rows={len(_ss_high.get('rows', []))} "
              f"counts={_ss_high.get('counts')}")
        _ss_rule = _ss_exec({"paths": _obs_json.dumps([str(_ss / "bad.py")]),
                             "rules": '["broad_except_pass"]'})
        print(f"### sast_scan rule subset: rows={len(_ss_rule.get('rows', []))} "
              f"rules_used={_ss_rule.get('rules_used')}")

        _ss_clean = _ss_exec({"sources": _obs_json.dumps(
            [{"name": "safe.py", "code": "def add(a, b):\n    return a + b\n"}])})
        print(f"### sast_scan clean source: rows={len(_ss_clean.get('rows', []))} "
              f"safe={_ss_clean.get('safe')} must_review={_ss_clean.get('must_review')}")
        _ss_syntax = _ss_exec({"sources": _obs_json.dumps(
            [{"name": "bad.py", "code": "def broken(:\n    pass\n"}])})
        print(f"### sast_scan syntax-error source: success={_ss_syntax.get('success')} "
              f"skipped={_ss_syntax.get('skipped')}")
        _ss_out = _ss_exec({"paths": '["/etc/passwd"]'})
        print(f"### sast_scan path-guard: success={_ss_out.get('success')} "
              f"error={_ss_out.get('error')!r}")

        _ss_caps_src = _obs_json.dumps([
            {"name": f"f{i}.py", "code": f"def f{i}():\n    return '/etc/x'\n"}
            for i in range(12)
        ])
        _ss_cap = _ss_exec({"sources": _ss_caps_src, "max_files": 8, "max_rows": 6})
        print(f"### sast_scan caps: success={_ss_cap.get('success')} "
              f"files={_ss_cap.get('files_scanned')} rows={len(_ss_cap.get('rows', []))} "
              f"truncated={_ss_cap.get('truncated')}")
        for _ss_label, _ss_action in (
            ("bad-op", {"op": "nope"}),
            ("bad-rules", {"rules": '["bogus"]', "sources": _ss_caps_src}),
            ("bad-floor", {"severity_floor": "critical", "sources": _ss_caps_src}),
            ("empty", {}),
        ):
            _ss_bad = _ss_exec(_ss_action)
            print(f"### sast_scan {_ss_label}: success={_ss_bad.get('success')} "
                  f"error={_ss_bad.get('error')!r}")
        _ss_clear = _ss_exec({"op": "clear"})
        print(f"### sast_scan clear: success={_ss_clear.get('success')} "
              f"rows={len(_ss_clear.get('rows', []))}")
        _ss_ctx = next(r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                       if r.get("type") == "context")
        show("sast_scan tab in context (not executed after clear)", "\n".join(
            line for line in _ss_ctx.splitlines()
            if "HARNESS" not in line and "YOU:" not in line
            and ("[sast_scan]" in line or "High:" in line or "Safe:" in line
                 or "Not executed yet" in line)
        ) or "(no sast_scan lines found)", 8)
        _ss_tabs = next(r["data"] for r in dispatch(services, agent_id, {"command": "tabs"})
                        if r.get("command") == "tabs")
        print(f"### sast_scan single tab: tabs="
              f"{len([t for t in _ss_tabs if t.get('app_id') == 'sast_scan'])}")
        dispatch(services, agent_id, {"command": "close", "tab_id": _ss_open.get("tab_id", "")})

        # 5g5h. complexity_audit: read-only AST complexity auditor -> ranked
        # hotspots, risk counts, clean flag + hand-offs, then READ context.
        _cx = work / "complexity_fixtures"
        _cx.mkdir(parents=True, exist_ok=True)
        (_cx / "flat.py").write_text(
            "def flat(a, b):\n    return a + b\n"
        )
        (_cx / "tangled.py").write_text(
            "def branchy(items, flag):\n"
            "    total = 0\n"
            "    if flag and items:\n"
            "        for x in items:\n"
            "            if x > 0:\n"
            "                total += x\n"
            "    try:\n"
            "        total = total or 1\n"
            "    except Exception:\n"
            "        total = -1\n"
            "    return total\n"
            "\n"
            "def deeply_nested(a, b, c, d, e):\n"
            "    if a:\n"
            "        if b:\n"
            "            for i in range(3):\n"
            "                if c:\n"
            "                    while d:\n"
            "                        if e:\n"
            "                            return 1\n"
            "    return 0\n"
            "\n"
            "class Helper:\n"
            "    def _secret(self, x):\n"
            "        return x\n"
            "\n"
            "    def public(self, x):\n"
            "        return x * 2 if x else 0\n"
        )
        (_cx / "broken.py").write_text("def broken(:\n    pass\n")

        _cx_open = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "open", "app_id": "complexity_audit", "tab_label": "Hotspots", "params": {}})
            if r.get("command") == "open")
        _cx_ctx0 = next(r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                        if r.get("type") == "context")
        show("complexity_audit tab (not executed)", "\n".join(
            line for line in _cx_ctx0.splitlines()
            if "[complexity_audit]" in line or "Not executed yet" in line
        ) or "(no complexity_audit lines found)", 6)

        def _cx_exec(action):
            return next(r["data"] for r in dispatch(
                services, agent_id,
                {"command": "execute", "app_id": "complexity_audit", "tab_label": "Hotspots",
                 "action": action})
                if r.get("command") == "execute")

        _cx_audit = _cx_exec({"working_dir": str(_cx), "paths": _obs_json.dumps(
            [str(_cx / "flat.py"), str(_cx / "tangled.py"), str(_cx / "broken.py")])})
        print(f"### complexity_audit audit: open={_cx_open['status']} "
              f"success={_cx_audit.get('success')} files={_cx_audit.get('files_scanned')} "
              f"functions={_cx_audit.get('functions')} counts={_cx_audit.get('counts')} "
              f"clean={_cx_audit.get('clean')} skipped={_cx_audit.get('skipped')}")
        print(f"### complexity_audit hotspot rows: "
              f"{[(r['risk'], r['qualname'], r['complexity'], r['nesting'], r['line']) for r in _cx_audit.get('rows', [])]}")
        _cx_impact = _paste(_cx_audit["top_hint"])
        _cx_outline = _paste(_cx_audit["outline_hint"])
        _cx_focus = _paste(_cx_audit["focus_hint"])
        print(f"### complexity_audit -> change_impact: success={_cx_impact.get('success')} "
              f"target={_cx_impact.get('target')!r}")
        print(f"### complexity_audit -> code_outline: success={_cx_outline.get('success')} "
              f"symbols={len(_cx_outline.get('symbols', []))}")
        print(f"### complexity_audit -> read_from_file: success={_cx_focus.get('success')} "
              f"path={_cx_focus.get('path')!r}")
        _cx_ctx_audit = next(r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                             if r.get("type") == "context")
        show("complexity_audit tab in context (hotspots)", "\n".join(
            line for line in _cx_ctx_audit.splitlines()
            if "HARNESS" not in line and "YOU:" not in line
            and ("[complexity_audit]" in line or "High:" in line or "Clean:" in line
                 or "high " in line or "medium " in line or "low " in line
                 or "c=" in line or "Next:" in line or "Outline:" in line)
        ) or "(no complexity_audit lines found)", 16)

        _cx_src = _obs_json.dumps([
            {"name": "flat.py", "code": "def flat(a, b):\n    return a + b\n"},
            {"name": "tangled.py", "code": (
                "def deeply_nested(a, b, c, d, e):\n"
                "    if a:\n        if b:\n            if c:\n                if d:\n"
                "                    if e:\n                        return 1\n    return 0\n")},
        ])
        _cx_hi = _cx_exec({"sources": _cx_src,
                           "thresholds": _obs_json.dumps({"high": 20, "medium": 12})})
        print(f"### complexity_audit thresholds=high20/med12: "
              f"success={_cx_hi.get('success')} clean={_cx_hi.get('clean')} "
              f"counts={_cx_hi.get('counts')} used={_cx_hi.get('thresholds_used')}")
        _cx_out = _cx_exec({"paths": '["/etc/passwd"]'})
        print(f"### complexity_audit path-guard: success={_cx_out.get('success')} "
              f"error={_cx_out.get('error')!r}")
        _cx_priv = _cx_exec({"paths": _obs_json.dumps([str(_cx / "tangled.py")]),
                             "include_private": True})
        print(f"### complexity_audit include_private: "
              f"names={[r['name'] for r in _cx_priv.get('rows', [])]}")
        _cx_caps_src = _obs_json.dumps([
            {"name": f"f{i}.py", "code": f"def f{i}(x):\n    if x:\n        return i\n"}
            for i in range(12)
        ])
        _cx_cap = _cx_exec({"sources": _cx_caps_src, "max_files": 8, "max_rows": 6})
        print(f"### complexity_audit caps: success={_cx_cap.get('success')} "
              f"files={_cx_cap.get('files_scanned')} rows={len(_cx_cap.get('rows', []))} "
              f"truncated={_cx_cap.get('truncated')}")
        for _cx_label, _cx_action in (
            ("bad-op", {"op": "nope"}),
            ("bad-thresholds", {"thresholds": _obs_json.dumps({"high": 2, "medium": 9}),
                                "sources": _cx_src}),
            ("empty", {}),
        ):
            _cx_bad = _cx_exec(_cx_action)
            print(f"### complexity_audit {_cx_label}: success={_cx_bad.get('success')} "
                  f"error={_cx_bad.get('error')!r}")
        _cx_clear = _cx_exec({"op": "clear"})
        print(f"### complexity_audit clear: success={_cx_clear.get('success')} "
              f"rows={len(_cx_clear.get('rows', []))}")
        _cx_ctx = next(r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                       if r.get("type") == "context")
        show("complexity_audit tab in context (not executed after clear)", "\n".join(
            line for line in _cx_ctx.splitlines()
            if "HARNESS" not in line and "YOU:" not in line
            and ("[complexity_audit]" in line or "High:" in line
                 or "Not executed yet" in line)
        ) or "(no complexity_audit lines found)", 8)
        _cx_tabs = next(r["data"] for r in dispatch(services, agent_id, {"command": "tabs"})
                        if r.get("command") == "tabs")
        print(f"### complexity_audit single tab: tabs="
              f"{len([t for t in _cx_tabs if t.get('app_id') == 'complexity_audit'])}")
        dispatch(services, agent_id, {"command": "close", "tab_id": _cx_open.get("tab_id", "")})

        # 5g5i. dependency_audit: deterministic offline advisory dependency-hygiene
        # gate — parse manifest/lockfile text or a deps list, flag unpinned versions,
        # direct refs, prereleases, duplicate aliases, license policy and caller
        # risky names, hand verification to web_search and a change_scorecard sketch.
        _da_open = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "open", "app_id": "dependency_audit", "tab_label": "Audit", "params": {}})
            if r.get("command") == "open")
        _da_ctx0 = next(r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                        if r.get("type") == "context")
        show("dependency_audit tab (not executed)", "\n".join(
            line for line in _da_ctx0.splitlines()
            if "[dependency_audit]" in line or "Not executed yet" in line
        ) or "(no dependency_audit lines found)", 6)

        def _da_exec(action):
            return next(r["data"] for r in dispatch(
                services, agent_id,
                {"command": "execute", "app_id": "dependency_audit", "tab_label": "Audit",
                 "action": action})
                if r.get("command") == "execute")

        _da_reqs = ("requests==2.31.0\nflask>=2.0\nnumpy*\n"
                    "git+https://example.com/pkg.git\nlegacy==1.0rc1\n")
        _da_audit = _da_exec({"deps_text": _da_reqs})
        print(f"### dependency_audit python requirements: open={_da_open['status']} "
              f"success={_da_audit.get('success')} deps={_da_audit.get('dep_count')} "
              f"findings={_da_audit.get('finding_count')} high={_da_audit.get('high')} "
              f"med={_da_audit.get('medium')} low={_da_audit.get('low')} "
              f"clean={_da_audit.get('clean')} truncated={_da_audit.get('truncated')}")
        print(f"### dependency_audit findings: "
              f"{[(f['severity'], f['name'], f['issue']) for f in _da_audit.get('findings', [])]}")
        # Verify handoff is a paste-ready verification REQUEST, not a fabricated CVE.
        _da_verify = _obs_json.loads(_da_audit["verify_hint"])
        _da_scorecard = _paste(_da_audit["scorecard_hint"])
        print(f"### dependency_audit verify_hint: app={_da_verify.get('app_id')} "
              f"query={_da_verify.get('action', {}).get('query')!r}")
        print(f"### dependency_audit -> change_scorecard: success={_da_scorecard.get('success')} "
              f"ready={_da_scorecard.get('ready')} score={_da_scorecard.get('score')!r}")
        _da_ctx1 = next(r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                        if r.get("type") == "context")
        show("dependency_audit tab in context (findings)", "\n".join(
            line for line in _da_ctx1.splitlines()
            if "HARNESS" not in line and "YOU:" not in line
            and ("[dependency_audit]" in line or "Deps:" in line or "Findings:" in line
                 or "high " in line or "medium " in line or "low " in line
                 or "Next:" in line)
        ) or "(no dependency_audit lines found)", 16)

        _da_alias = _da_exec({"deps_json": _obs_json.dumps([
            {"name": "foo-bar", "version": "1.0"}, {"name": "foo_bar", "version": "2.0"}])})
        print(f"### dependency_audit alias conflict: success={_da_alias.get('success')} "
              f"findings={[(f['name'], f['issue']) for f in _da_alias.get('findings', [])]}")
        _da_policy = _da_exec({
            "deps_json": _obs_json.dumps([
                {"name": "gplpkg", "version": "1.0", "license": "GPL-3.0"},
                {"name": "nopin"}]),
            "policy_json": _obs_json.dumps(
                {"licenses_deny": ["GPL-3.0"], "require_pinned": True})})
        print(f"### dependency_audit policy deny: success={_da_policy.get('success')} "
              f"high={_da_policy.get('high')} "
              f"findings={[(f['name'], f['issue']) for f in _da_policy.get('findings', [])]}")
        _da_allow = _da_exec({
            "deps_json": _obs_json.dumps([{"name": "odd", "version": "1.0", "license": "AGPL-3.0"}]),
            "policy_json": _obs_json.dumps({"licenses_allow": ["MIT", "Apache-2.0"]})})
        print(f"### dependency_audit license allow: "
              f"findings={[(f['name'], f['issue']) for f in _da_allow.get('findings', [])]}")
        _da_advisory = _da_exec({
            "deps_json": _obs_json.dumps([{"name": "reqeusts", "version": "1.0"}]),
            "advisory_json": _obs_json.dumps(
                {"risky_names": ["reqeusts"], "notes": {"reqeusts": "typosquat"}})})
        print(f"### dependency_audit risky name: "
              f"findings={[(f['severity'], f['name'], f['reason']) for f in _da_advisory.get('findings', [])]}")
        _da_node = _da_exec({"deps_text": '{"dependencies":{"left-pad":"^1.0.0","x":"latest"}}'})
        print(f"### dependency_audit node path: success={_da_node.get('success')} "
              f"deps={_da_node.get('dep_count')} "
              f"findings={[(f['name'], f['issue']) for f in _da_node.get('findings', [])]}")
        _da_caps = _da_exec({"deps_text": _da_reqs, "max_deps": 2,
                             "max_findings": 1, "max_chars": 6})
        print(f"### dependency_audit caps: success={_da_caps.get('success')} "
              f"deps={_da_caps.get('dep_count')} findings={_da_caps.get('finding_count')} "
              f"truncated={_da_caps.get('truncated')}")
        for _da_label, _da_action in (
            ("bad-json", {"deps_json": "{nope"}),
            ("empty", {}),
            ("bad-eco", {"deps_text": "x==1", "ecosystem": "ruby"}),
            ("bad-op", {"op": "nope"}),
            ("bad-policy", {"deps_text": "x==1", "policy_json": "[not an object]"}),
        ):
            _da_bad = _da_exec(_da_action)
            print(f"### dependency_audit {_da_label}: success={_da_bad.get('success')} "
                  f"error={_da_bad.get('error')!r}")
        _da_clean = _da_exec({"deps_json": _obs_json.dumps(
            [{"name": "safe", "version": "1.2.3", "license": "MIT"}])})
        print(f"### dependency_audit clean: success={_da_clean.get('success')} "
              f"findings={_da_clean.get('finding_count')} clean={_da_clean.get('clean')} "
              f"verify_hint={_da_clean.get('verify_hint')!r} "
              f"next={_da_clean.get('next_action')!r}")
        _da_set = _da_exec({"op": "set", "name": "web",
                            "manifest": _obs_json.dumps({
                                "name": "web", "text": "requests==2.31.0\nflask>=2.0\n"})})
        _da_run = _da_exec({"op": "run", "name": "web"})
        _da_list = _da_exec({"op": "list"})
        _da_clear = _da_exec({"op": "clear"})
        print(f"### dependency_audit state: set={_da_set.get('success')} "
              f"deps={_da_set.get('dep_count')} run={_da_run.get('success')} "
              f"rfindings={_da_run.get('finding_count')} "
              f"list={_da_list.get('manifest_names')} clear={_da_clear.get('success')}")
        _da_tabs = next(r["data"] for r in dispatch(services, agent_id, {"command": "tabs"})
                        if r.get("command") == "tabs")
        print(f"### dependency_audit single tab: tabs="
              f"{len([t for t in _da_tabs if t.get('app_id') == 'dependency_audit'])}")
        dispatch(services, agent_id, {"command": "close", "tab_id": _da_open.get("tab_id", "")})

        # 5g5j. repo_map: deterministic read-only repository orientation builder —
        # parse (never execute) a capped path-guarded .py tree or inline sources,
        # infer per-module roles, entry points, per-dir summaries and a first-party
        # import layer hint, and hand ready-to-paste paths to the locate tools.
        _rm_open = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "open", "app_id": "repo_map", "tab_label": "Map", "params": {}})
            if r.get("command") == "open")
        _rm_ctx0 = next(r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                        if r.get("type") == "context")
        show("repo_map tab (not executed)", "\n".join(
            line for line in _rm_ctx0.splitlines()
            if "[repo_map]" in line or "Not executed yet" in line
        ) or "(no repo_map lines found)", 6)

        def _rm_exec(action):
            return next(r["data"] for r in dispatch(
                services, agent_id,
                {"command": "execute", "app_id": "repo_map", "tab_label": "Map",
                 "action": action})
                if r.get("command") == "execute")

        _rm_src = _obs_json.dumps([
            {"path": "pkg/__init__.py", "text": '"""Package init."""\n'},
            {"path": "pkg/cli.py", "text": (
                '"""Command line entry."""\nimport os\nimport json\n'
                'from pkg.core import engine\n\ndef main():\n    return engine.run()\n\n'
                'if __name__ == "__main__":\n    main()\n')},
            {"path": "pkg/core/engine.py", "text": (
                '"""Core engine domain logic."""\nimport requests\n\n'
                'class Engine:\n    def run(self):\n        return 1\n\ndef build():\n'
                '    return Engine()\n')},
            {"path": "tests/test_engine.py", "text": "def test_engine():\n    assert True\n"},
        ])
        _rm_map = _rm_exec({"sources_json": _rm_src})
        print(f"### repo_map offline map: open={_rm_open['status']} "
              f"success={_rm_map.get('success')} files={_rm_map.get('file_count')} "
              f"dirs={_rm_map.get('dir_count')} modules={_rm_map.get('module_count')} "
              f"entries={_rm_map.get('entry_point_count')} clean={_rm_map.get('clean')} "
              f"truncated={_rm_map.get('truncated')}")
        print(f"### repo_map roles/layers: "
              f"{[(m['path'], m['role'], m['layer']) for m in _rm_map.get('modules', [])]}")
        print(f"### repo_map entries: "
              f"{[(e['path'], e['kind'], e['symbol']) for e in _rm_map.get('entry_points', [])]}")
        print(f"### repo_map dirs: "
              f"{[(d['dir'], d['files'], d['dominant_role'], d['import_edges']) for d in _rm_map.get('dirs', [])]}")
        print(f"### repo_map layers: {_rm_map.get('layers')}")
        _rm_ctx1 = next(r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                        if r.get("type") == "context")
        _rm_ctx_lines = _rm_ctx1.splitlines()
        _rm_tab_i = next((i for i, l in enumerate(_rm_ctx_lines)
                          if "[repo_map] (Map)" in l), None)
        _rm_view = _rm_ctx_lines[_rm_tab_i:_rm_tab_i + 14] if _rm_tab_i is not None else []
        show("repo_map tab in context (map)", "\n".join(
            line for line in _rm_view if "HARNESS" not in line and "YOU:" not in line
        ) or "(no repo_map lines found)", 14)
        # Hand-offs are paste-ready params (offline paths are virtual, so downstream
        # file apps may report 'not found' — we observe that the params are accepted).
        for _rm_h, _rm_app in (("outline_hint", "code_outline"),
                               ("read_hint", "read_from_file"),
                               ("impact_hint", "change_impact")):
            _rm_paste = _paste(_rm_map[_rm_h])
            print(f"### repo_map -> {_rm_app}: parsed app_id="
                  f"{_obs_json.loads(_rm_map[_rm_h]).get('app_id')} "
                  f"success={_rm_paste.get('success')} error={_rm_paste.get('error')!r}")

        # Real path-guarded tree: working_dir + include/exclude globs, with hints
        # that point at real files and chain into the locate tools.
        _rm_tree = tmp / "rm_tree"
        (_rm_tree / "pkg" / "core").mkdir(parents=True)
        (_rm_tree / "tests").mkdir()
        (_rm_tree / "pkg" / "__init__.py").write_text('"""Package init."""\n')
        (_rm_tree / "pkg" / "cli.py").write_text(
            '"""Command line entry."""\nimport os\nfrom pkg.core import engine\n\n'
            'def main():\n    return engine.run()\n\n'
            'if __name__ == "__main__":\n    main()\n')
        (_rm_tree / "pkg" / "core" / "engine.py").write_text(
            '"""Core engine domain logic."""\nimport requests\nclass Engine:\n    def run(self): return 1\n')
        (_rm_tree / "tests" / "test_engine.py").write_text("def test_engine():\n    assert True\n")
        _rm_disk = _rm_exec({"working_dir": str(_rm_tree)})
        print(f"### repo_map disk map: success={_rm_disk.get('success')} "
              f"root={_rm_disk.get('root')!r} files={_rm_disk.get('file_count')} "
              f"clean={_rm_disk.get('clean')}")
        _rm_noglobs = _rm_exec({"working_dir": str(_rm_tree), "exclude_globs": "tests/*"})
        print(f"### repo_map exclude tests/*: files={_rm_noglobs.get('file_count')} "
              f"roles={[m['role'] for m in _rm_noglobs.get('modules', [])]}")
        for _rm_h, _rm_app in (("outline_hint", "code_outline"),
                               ("read_hint", "read_from_file"),
                               ("impact_hint", "change_impact")):
            _rm_paste = _paste(_rm_disk[_rm_h])
            print(f"### repo_map disk -> {_rm_app}: success={_rm_paste.get('success')} "
                  f"error={_rm_paste.get('error')!r}")
        _rm_ci = _paste(_rm_disk["impact_hint"], "call_site_audit")
        print(f"### repo_map disk -> call_site_audit: success={_rm_ci.get('success')} "
              f"error={_rm_ci.get('error')!r}")

        # Syntax error + oversized file -> clean=false, skipped with reasons.
        (_rm_tree / "bad.py").write_text("def broken(:\n    pass\n")
        _rm_bad = _rm_exec({"working_dir": str(_rm_tree)})
        print(f"### repo_map syntax skip: success={_rm_bad.get('success')} "
              f"clean={_rm_bad.get('clean')} "
              f"skipped={[(s['path'], s['reason'][:34]) for s in _rm_bad.get('skipped', [])]}")
        # Import classification: stdlib (os/json), external (requests), first-party (pkg.core).
        _rm_imports = _rm_exec({"sources_json": _obs_json.dumps([
            {"path": "pkg/cli.py", "text": "import os\nimport requests\nfrom pkg.core import engine\n"},
            {"path": "pkg/core/engine.py", "text": "def run(): return 1\n"}])})
        print(f"### repo_map import classes: "
              f"{[(m['path'], m['imports']) for m in _rm_imports.get('modules', [])]}")

        # Errors, caps, state round-trip, clear, single tab, close.
        for _rm_label, _rm_action in (
            ("bad-json", {"sources_json": "{nope"}),
            ("not-a-list", {"sources_json": '{"path":"a.py"}'}),
            ("empty", {"sources_json": "[]"}),
            ("denied-root", {"working_dir": "/etc/passwd"}),
            ("bad-op", {"op": "nope"}),
        ):
            _rm_bad2 = _rm_exec(_rm_action)
            print(f"### repo_map {_rm_label}: success={_rm_bad2.get('success')} "
                  f"error={_rm_bad2.get('error')!r}")
        _rm_caps = _rm_exec({"sources_json": _rm_src, "max_files": 2,
                             "max_dirs": 1, "max_chars": 6})
        print(f"### repo_map caps: success={_rm_caps.get('success')} "
              f"modules={_rm_caps.get('module_count')} dirs={_rm_caps.get('dir_count')} "
              f"truncated={_rm_caps.get('truncated')}")
        _rm_seed = _rm_map["state_json"]
        _rm_restore = _rm_exec({"state_json": _rm_seed})
        print(f"### repo_map state restore: success={_rm_restore.get('success')} "
              f"modules={_rm_restore.get('module_count')} "
              f"summary={_rm_restore.get('past_action_summary')!r}")
        _rm_clear = _rm_exec({"op": "clear"})
        print(f"### repo_map clear: success={_rm_clear.get('success')} "
              f"modules={len(_rm_clear.get('modules', []))}")
        _rm_tabs = next(r["data"] for r in dispatch(services, agent_id, {"command": "tabs"})
                        if r.get("command") == "tabs")
        print(f"### repo_map single tab: tabs="
              f"{len([t for t in _rm_tabs if t.get('app_id') == 'repo_map'])}")
        dispatch(services, agent_id, {"command": "close", "tab_id": _rm_open.get("tab_id", "")})

        # #064: no-op tab interface/params updates must skip the DB write.
        # Spy on UPDATE statements around the two hot paths so the *absence*
        # of redundant writes is directly observable (no assertions).
        _n64_mgr = services["app_tab_mgr"]
        _n64_open = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "open", "app_id": "text_diff", "tab_label": "NoopWrite"})
            if r.get("command") == "open")
        _n64_tid = _n64_open["tab_id"]
        _n64_svc = _n64_mgr._svc
        _n64_real_execute = _n64_svc.execute
        _n64_updates = []

        def _n64_spy(sql, params=None):
            if sql.lstrip().upper().startswith("UPDATE AGENT_OPEN_APPS"):
                _n64_updates.append(sql.split()[1].upper())
            return _n64_real_execute(sql, params)

        _n64_svc.execute = _n64_spy
        try:
            # Establish a persisted params value and a persisted interface.
            _n64_mgr.update_tab_params(_n64_tid, {"a_label": "v1"}, agent_id=agent_id)
            _n64_mgr._interface_cache.pop(_n64_tid, None)
            _n64_mgr.refresh_interface(_n64_tid, agent_id=agent_id)
            _n64_base = len(_n64_updates)

            # Two identical no-op param merges + two identical re-renders.
            _n64_mgr.update_tab_params(_n64_tid, {"a_label": "v1"}, agent_id=agent_id)
            _n64_mgr.update_tab_params(_n64_tid, {"a_label": "v1"}, agent_id=agent_id)
            _n64_noop_params = len(_n64_updates) - _n64_base
            _n64_mark = len(_n64_updates)
            _n64_mgr._interface_cache.pop(_n64_tid, None)
            _n64_mgr.refresh_interface(_n64_tid, agent_id=agent_id)
            _n64_mgr._interface_cache.pop(_n64_tid, None)
            _n64_mgr.refresh_interface(_n64_tid, agent_id=agent_id)
            _n64_noop_iface = len(_n64_updates) - _n64_mark

            # A genuine change must still write.
            _n64_mark = len(_n64_updates)
            _n64_mgr.update_tab_params(_n64_tid, {"a_label": "v2"}, agent_id=agent_id)
            _n64_real_param = len(_n64_updates) - _n64_mark
        finally:
            _n64_svc.execute = _n64_real_execute

        print(f"### #064 no-op write skip: params_updates={_n64_noop_params} "
              f"interface_updates={_n64_noop_iface} (both should be 0); "
              f"real_param_change_updates={_n64_real_param} (should be >=1) "
              f"total_agent_open_apps_updates={len(_n64_updates)}")

        # #075: an ephemeral tab's interface is derived, not durable. The stored
        # interface_text column stays NULL, the rendered context still shows the
        # tab, and repeated context rebuilds never rewrite its interface_text.
        _o75_mgr = services["app_tab_mgr"]
        _o75_open = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "open", "app_id": "text_diff", "tab_label": "Obs075"})
            if r.get("command") == "open")
        _o75_tid = _o75_open["tab_id"]
        _o75_svc = _o75_mgr._svc
        _o75_row = _o75_svc.query_one(
            "SELECT interface_text, is_persistent FROM agent_open_apps WHERE id = ?",
            (_o75_tid,))
        _o75_ctx = next(r["content"] for r in dispatch(
            services, agent_id, {"command": "context"}) if r.get("type") == "context")

        _o75_real_execute = _o75_svc.execute
        _o75_iface_updates = []

        def _o75_spy(sql, params=None):
            if (sql.lstrip().upper().startswith("UPDATE AGENT_OPEN_APPS")
                    and "INTERFACE_TEXT" in sql.upper()):
                _o75_iface_updates.append(params[-1] if params else None)
            return _o75_real_execute(sql, params)

        _o75_svc.execute = _o75_spy
        try:
            for _ in range(3):
                dispatch(services, agent_id, {"command": "context"})
        finally:
            _o75_svc.execute = _o75_real_execute

        _o75_own = [t for t in _o75_iface_updates if t == _o75_tid]
        print(f"### #075 ephemeral interface: stored_interface_text="
              f"{_o75_row['interface_text']!r} "
              f"is_persistent={_o75_row['is_persistent']} "
              f"rendered_in_context={'Obs075' in _o75_ctx} "
              f"tab_id_in_context={_o75_tid in _o75_ctx}")
        print(f"### #075 own interface_text UPDATEs over 3 context rebuilds: "
              f"{_o75_own} (ephemeral tab should contribute none); "
              f"all interface updates={_o75_iface_updates}")

        # #076: a freshly-triggered alarm gets a full [Alarm Ringing!] banner
        # once; the same unacknowledged alarm on later turns must NOT re-inject
        # that whole banner every turn — only a single bounded reminder line.
        # Drive the production AgentRunner.run() with a capture endpoint and
        # READ what the model would actually see, three turns in a row.
        import datetime as _i76_dt

        _i76_agent = services["agent_mgr"].create_agent(name="i076-banner").agent_id
        _i76_time = services["time_svc"]
        _i76_alarms = services["alarm_svc"]

        class _I76Endpoint:
            def __init__(self):
                self.last_content = None
                self.tracker = self

            def chat(self, messages, **kwargs):
                self.last_content = messages[0].content
                return "", None

            def record_run(self, **kwargs):
                pass

        _i76_ep = _I76Endpoint()
        _i76_runner = AgentRunner(
            app_tab_mgr=services["app_tab_mgr"], endpoint_mgr=_i76_ep,
            agent_mgr=services["agent_mgr"],
            past_actions_svc=services.get("past_actions_svc"),
            notes_manager=services.get("notes_manager"),
            diary_svc=services.get("diary_svc"), alarm_svc=_i76_alarms,
            agent_app_mgr=services.get("agent_app_mgr"), time_svc=_i76_time)

        _i76_now = _i76_time.now()
        _i76_id = _i76_alarms.set_alarm(
            _i76_agent, (_i76_now + _i76_dt.timedelta(seconds=60)).isoformat(),
            "agent", "i076 smoke alarm")
        _i76_old_epoch = _i76_time._agent_epoch
        _i76_time.set_config(
            agent_epoch=(_i76_old_epoch + _i76_dt.timedelta(seconds=120)).isoformat())

        _i76_banners = []
        _i76_reminders = []
        try:
            for _ in range(3):
                _i76_runner.run(_i76_agent)
                _content = _i76_ep.last_content or ""
                _i76_banners.append("[Alarm Ringing!]" in _content)
                _i76_reminders.append("Alarms awaiting acknowledgement" in _content)
        finally:
            _i76_time.set_config(agent_epoch=_i76_old_epoch.isoformat())

        _i76_outstanding = len(_i76_alarms.get_triggered_alarms(_i76_agent))
        print(f"### #076 ringing banner across 3 turns: {_i76_banners} "
              f"(only the 1st turn should be True)")
        print(f"### #076 compact reminder across 3 turns: {_i76_reminders} "
              f"(turns 2-3 should carry a single bounded line)")
        print(f"### #076 triggered alarm still pending (ack semantics unchanged): "
              f"{_i76_outstanding} id={_i76_id}")
        # clean up so no ringing state leaks into later observations
        if _i76_id:
            _i76_alarms.acknowledge_alarm(_i76_id)

        # #082: the context persisted via save_agent_context must carry the
        # same [Alarm Ringing!] banner the model was actually shown. Drive a
        # fresh production AgentRunner turn with a triggered alarm, then READ
        # both the LLM-bound message and the saved agents.last_context row.
        import datetime as _i82_dt

        _i82_agent = services["agent_mgr"].create_agent(name="i082-saved-ctx").agent_id
        _i82_time = services["time_svc"]
        _i82_alarms = services["alarm_svc"]

        class _I82Endpoint:
            def __init__(self):
                self.last_content = None
                self.tracker = self

            def chat(self, messages, **kwargs):
                self.last_content = messages[0].content
                return "", None

            def record_run(self, **kwargs):
                pass

        _i82_ep = _I82Endpoint()
        _i82_runner = AgentRunner(
            app_tab_mgr=services["app_tab_mgr"], endpoint_mgr=_i82_ep,
            agent_mgr=services["agent_mgr"],
            past_actions_svc=services.get("past_actions_svc"),
            notes_manager=services.get("notes_manager"),
            diary_svc=services.get("diary_svc"), alarm_svc=_i82_alarms,
            agent_app_mgr=services.get("agent_app_mgr"), time_svc=_i82_time)

        _i82_now = _i82_time.now()
        _i82_id = _i82_alarms.set_alarm(
            _i82_agent, (_i82_now + _i82_dt.timedelta(seconds=60)).isoformat(),
            "agent", "i082 saved-context alarm")
        _i82_old_epoch = _i82_time._agent_epoch
        _i82_time.set_config(
            agent_epoch=(_i82_old_epoch + _i82_dt.timedelta(seconds=120)).isoformat())
        try:
            _i82_runner.run(_i82_agent)
        finally:
            _i82_time.set_config(agent_epoch=_i82_old_epoch.isoformat())
            if _i82_id:
                _i82_alarms.acknowledge_alarm(_i82_id)

        _i82_bound = _i82_ep.last_content or ""
        _i82_saved_row = services["svc"].query_one(
            "SELECT last_context FROM agents WHERE agent_id = ?", (_i82_agent,))
        _i82_saved = (_i82_saved_row["last_context"] if _i82_saved_row else "") or ""
        print(f"### #082 alarm banner in LLM-bound prompt: "
              f"{'[Alarm Ringing!]' in _i82_bound}")
        print(f"### #082 alarm banner in saved agent context: "
              f"{'[Alarm Ringing!]' in _i82_saved}")
        print(f"### #082 saved-context head: {_i82_saved.splitlines()[:3]!r}")

        # #083: a turn whose LLM call raises used to leave no agent_runs row at
        # all. Drive the production AgentRunner with a capture endpoint whose
        # chat() fails, READ the telemetry it recorded, then confirm a normal
        # turn still records status="completed" (success path unchanged).
        class _I83Endpoint:
            def __init__(self, fail=False):
                self.fail = fail
                self.last_content = None
                self.runs = []
                self.tracker = self

            def chat(self, messages, **kwargs):
                if self.fail:
                    raise RuntimeError("forced chat failure for #083")
                self.last_content = messages[0].content
                return "", None

            def record_run(self, **kwargs):
                self.runs.append(kwargs)

        _i83_agent = services["agent_mgr"].create_agent(name="i083-run-stats").agent_id

        def _i83_runner_for(endpoint):
            return AgentRunner(
                app_tab_mgr=services["app_tab_mgr"], endpoint_mgr=endpoint,
                agent_mgr=services["agent_mgr"],
                past_actions_svc=services.get("past_actions_svc"),
                notes_manager=services.get("notes_manager"),
                diary_svc=services.get("diary_svc"),
                alarm_svc=services.get("alarm_svc"),
                agent_app_mgr=services.get("agent_app_mgr"),
                time_svc=services.get("time_svc"))

        _i83_fail_ep = _I83Endpoint(fail=True)
        _i83_raised = None
        try:
            _i83_runner_for(_i83_fail_ep).run(_i83_agent)
        except Exception as exc:
            _i83_raised = f"{type(exc).__name__}: {exc}"

        _i83_ok_ep = _I83Endpoint()
        _i83_runner_for(_i83_ok_ep).run(_i83_agent)

        _i83_failed = _i83_fail_ep.runs
        _i83_ok = _i83_ok_ep.runs
        print(f"### #083 forced chat failure re-raised: {_i83_raised!r}")
        print(f"### #083 failed-turn run rows: {len(_i83_failed)} "
              f"status={[r.get('status') for r in _i83_failed]} "
              f"error={[r.get('error') for r in _i83_failed]} "
              f"llm_ms={[round(r.get('llm_duration_ms') or 0, 2) for r in _i83_failed]} "
              f"agent={[r.get('agent_name') for r in _i83_failed]}")
        print(f"### #083 normal-turn run rows: {len(_i83_ok)} "
              f"status={[r.get('status') for r in _i83_ok]} "
              f"error={[r.get('error') for r in _i83_ok]}")

        # #085: the runner used to save agent context only *before* the LLM
        # call, so a turn whose response mutated tabs left the DB-stored snapshot
        # stale. Drive a fresh production AgentRunner turn whose reply creates a
        # titled note (a post-command tab mutation), then READ agents.last_context
        # before/after: the post-command refresh must put the new note tab in the
        # saved snapshot even though it was absent from the pre-LLM prompt.
        _i85_agent = services["agent_mgr"].create_agent(name="i085-post-cmd-ctx").agent_id

        class _I85Endpoint:
            def __init__(self):
                self.last_content = None
                self.tracker = self

            def chat(self, messages, **kwargs):
                self.last_content = messages[0].content
                return ('{"command": "create_note", "title": "I085_MARKER_TAB", '
                        '"content": "body"}'), None

            def record_run(self, **kwargs):
                pass

        _i85_ep = _I85Endpoint()
        _i85_runner = AgentRunner(
            app_tab_mgr=services["app_tab_mgr"], endpoint_mgr=_i85_ep,
            agent_mgr=services["agent_mgr"],
            past_actions_svc=services.get("past_actions_svc"),
            notes_manager=services.get("notes_manager"),
            diary_svc=services.get("diary_svc"),
            alarm_svc=services.get("alarm_svc"),
            agent_app_mgr=services.get("agent_app_mgr"),
            time_svc=services.get("time_svc"))

        def _i85_saved():
            row = services["svc"].query_one(
                "SELECT last_context FROM agents WHERE agent_id = ?", (_i85_agent,))
            return (row["last_context"] if row else "") or ""

        _i85_before = _i85_saved()
        _i85_runner.run(_i85_agent)
        _i85_after = _i85_saved()
        print(f"### #085 marker in pre-LLM prompt (expected False): "
              f"{'I085_MARKER_TAB' in (_i85_ep.last_content or '')}")
        print(f"### #085 marker in saved context BEFORE run: "
              f"{'I085_MARKER_TAB' in _i85_before}")
        print(f"### #085 marker in saved context AFTER run:  "
              f"{'I085_MARKER_TAB' in _i85_after}")
        print(f"### #085 saved-context marker lines: "
              f"{[ln.strip() for ln in _i85_after.splitlines() if 'I085_MARKER_TAB' in ln][:4]!r}")

        # failure_cluster: deterministic offline failure-signature grouping for
        # the coding loop (open -> execute -> READ context). One missing module
        # fails several tests; this groups them into one bug with member tests,
        # a fixed root-cause category and ready-to-paste diagnose/re-test hints.
        import json as _fc_json

        _fc_open = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "open", "app_id": "failure_cluster", "tab_label": "Fails",
             "params": {}})
            if r.get("command") == "open")
        _fc_ctx0 = next(r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                        if r.get("type") == "context")
        show("failure_cluster tab (not executed)", "\n".join(
            line for line in _fc_ctx0.splitlines()
            if "[failure_cluster]" in line or "Not executed yet" in line
        ) or "(no failure_cluster lines found)", 6)

        _fc_failures = [
            {"name": "test_imp_a", "status": "fail",
             "message": "ModuleNotFoundError: No module named 'foo'",
             "traceback": "Traceback (most recent call last):\n  File /a.py line 12\nModuleNotFoundError: No module named 'foo'"},
            {"name": "test_imp_b", "status": "fail",
             "message": "ModuleNotFoundError: No module named 'foo'",
             "traceback": "Traceback (most recent call last):\n  File /b.py line 44\nModuleNotFoundError: No module named 'foo'"},
            {"name": "test_imp_c", "status": "fail",
             "message": "ModuleNotFoundError: No module named 'foo' in plugin",
             "traceback": "Traceback (most recent call last):\n  File /c.py line 7\nModuleNotFoundError: No module named 'foo'"},
            {"name": "test_asrt_a", "status": "fail", "message": "AssertionError: expected 3 got 4"},
            {"name": "test_asrt_b", "status": "fail", "message": "AssertionError: expected 3 got 4"},
            {"name": "test_to", "status": "fail", "message": "TimeoutError: timed out after 3s"},
        ]
        _fc_exec = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "failure_cluster", "tab_label": "Fails",
             "action": {"op": "cluster", "failures_json": _fc_json.dumps(_fc_failures)}})
            if r.get("command") == "execute")
        print(f"### failure_cluster cluster: open={_fc_open['status']} "
              f"success={_fc_exec.get('success')} failures={_fc_exec.get('failure_count')} "
              f"causes={_fc_exec.get('distinct_causes')} grouped={_fc_exec.get('grouped_count')} "
              f"singletons={_fc_exec.get('singletons')}")
        print(f"### failure_cluster categories={_fc_exec.get('category_counts')} "
              f"top={_fc_exec.get('top_cluster')!r}")
        print(f"### failure_cluster clusters(order): "
              f"{[(c.get('count'), c.get('category'), c.get('members')) for c in _fc_exec.get('clusters', [])]}")
        _fc_ctx1 = next(r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                        if r.get("type") == "context")
        show("failure_cluster tab in context (clustered)", "\n".join(
            line for line in _fc_ctx1.splitlines()
            if "[failure_cluster]" in line or "Causes:" in line or "x [" in line
            or "members:" in line
        ) or "(no failure_cluster lines found)", 14)

        def _fc_paste(app_id, raw):
            return next(r["data"] for r in dispatch(
                services, agent_id,
                {"command": "execute", "app_id": app_id,
                 "action": _fc_json.loads(raw) if isinstance(raw, str) else raw})
                if r.get("command") == "execute")

        _fc_br = _fc_paste("bug_repro", _fc_exec.get("repro_hint", "{}"))
        _fc_te = _fc_paste("traceback_explain", _fc_exec.get("explain_hint", "{}"))
        _fc_ts = _fc_paste("test_selector", _fc_exec.get("selector_hint", "{}"))
        print(f"### failure_cluster hints -> bug_repro={_fc_br.get('success')} "
              f"traceback_explain={_fc_te.get('success')} test_selector={_fc_ts.get('success')}")

        _fc_strict = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "failure_cluster", "tab_label": "Fails",
             "action": {"op": "cluster", "threshold": "0.99",
                        "failures_json": _fc_json.dumps(_fc_failures)}})
            if r.get("command") == "execute")
        print(f"### failure_cluster threshold=0.99: causes={_fc_strict.get('distinct_causes')} "
              f"(grouping is deterministic + threshold-driven)")

        _fc_rec = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "failure_cluster", "tab_label": "Fails",
             "action": {"op": "record", "name": "run1",
                        "failures_json": _fc_json.dumps(_fc_failures)}})
            if r.get("command") == "execute")
        _fc_list = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "failure_cluster", "tab_label": "Fails",
             "action": {"op": "list"}})
            if r.get("command") == "execute")
        _fc_parity = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "failure_cluster", "tab_label": "Fails",
             "action": {"op": "cluster", "name": "run1"}})
            if r.get("command") == "execute")
        print(f"### failure_cluster record/list/offline-parity: "
              f"record={_fc_rec.get('success')} runs={_fc_list.get('runs')} "
              f"parity={_fc_parity.get('success')} causes={_fc_parity.get('distinct_causes')}")

        _fc_filter = _fc_failures + [{"name": "test_green", "status": "pass", "message": "ok"}]
        _fc_fo = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "failure_cluster", "tab_label": "Fails",
             "action": {"op": "cluster", "failed_only": True,
                        "failures_json": _fc_json.dumps(_fc_filter)}})
            if r.get("command") == "execute")
        _fc_fa = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "failure_cluster", "tab_label": "Fails",
             "action": {"op": "cluster", "failed_only": False,
                        "failures_json": _fc_json.dumps(_fc_filter)}})
            if r.get("command") == "execute")
        print(f"### failure_cluster failed_only: true={_fc_fo.get('failure_count')} "
              f"false={_fc_fa.get('failure_count')}")

        for _fc_label, _fc_action in (
            ("bad-json", {"op": "cluster", "failures_json": "{not json"}),
            ("empty", {"op": "cluster", "failures_json": "[]"}),
            ("bad-threshold", {"op": "cluster", "threshold": "9",
                               "failures_json": _fc_json.dumps(_fc_failures)}),
            ("bad-op", {"op": "nope"}),
        ):
            _fc_bad = next(r["data"] for r in dispatch(
                services, agent_id,
                {"command": "execute", "app_id": "failure_cluster", "tab_label": "Fails",
                 "action": _fc_action})
                if r.get("command") == "execute")
            print(f"### failure_cluster {_fc_label}: success={_fc_bad.get('success')} "
                  f"error={_fc_bad.get('error')!r}")
        _fc_cap = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "failure_cluster", "tab_label": "Fails",
             "action": {"op": "cluster", "max_failures": 2, "max_clusters": 1,
                        "max_chars": 6, "failures_json": _fc_json.dumps(_fc_failures)}})
            if r.get("command") == "execute")
        print(f"### failure_cluster caps: causes={_fc_cap.get('distinct_causes')} "
              f"truncated={_fc_cap.get('truncated')}")
        _fc_clear = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "failure_cluster", "tab_label": "Fails",
             "action": {"op": "clear"}})
            if r.get("command") == "execute")
        _fc_tabs = next(r["data"] for r in dispatch(services, agent_id, {"command": "tabs"})
                        if r.get("command") == "tabs")
        print(f"### failure_cluster clear/single-tab: op={_fc_clear.get('op')} "
              f"tabs={len([t for t in _fc_tabs if t.get('app_id') == 'failure_cluster'])}")

        # change_brief: deterministic offline change-review packet assembly
        # (open -> execute -> READ context). Joins diff + impact + tests + gates
        # into one human-inspectable scope/impact/verification/risks verdict with
        # ready-to-paste commit/scorecard/report/scaffold hand-offs.
        _cb_open = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "open", "app_id": "change_brief", "tab_label": "Brief",
             "params": {}})
            if r.get("command") == "open")
        _cb_ctx0 = next(r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                        if r.get("type") == "context")
        show("change_brief tab (not executed)", "\n".join(
            line for line in _cb_ctx0.splitlines()
            if "[change_brief]" in line or "Not executed yet" in line
        ) or "(no change_brief lines found)", 6)

        _cb_diff = [
            {"path": "src/auth.py", "added": 5, "removed": 2, "hunks": 1},
            {"path": "src/config.py", "added": 2, "removed": 1, "hunks": 1},
            {"path": "tests/test_auth.py", "added": 8, "removed": 0, "hunks": 1},
        ]
        _cb_impact = [{"symbol": "refresh_token", "path": "src/auth.py",
                       "kind": "function", "callers": 3}]
        _cb_tests = [
            {"name": "tests/test_auth.py::test_refresh_token", "status": "pass"},
            {"name": "tests/test_auth.py::test_login", "status": "pass"},
        ]
        _cb_gates = [{"name": n, "verdict": "pass"} for n in ("lint", "tests", "secret")]
        _cb_exec = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "change_brief", "tab_label": "Brief",
             "action": {"op": "assemble", "why": "fix auth token refresh",
                        "diff_json": _fc_json.dumps(_cb_diff),
                        "impact_json": _fc_json.dumps(_cb_impact),
                        "tests_json": _fc_json.dumps(_cb_tests),
                        "gates_json": _fc_json.dumps(_cb_gates)}})
            if r.get("command") == "execute")
        print(f"### change_brief assemble: open={_cb_open['status']} "
              f"success={_cb_exec.get('success')} verdict={_cb_exec.get('verdict')} "
              f"changes={_cb_exec.get('change_count')} impact={_cb_exec.get('impact_count')} "
              f"tests={_cb_exec.get('test_count')} gates={_cb_exec.get('gate_count')} "
              f"untested={_cb_exec.get('untested_count')}")
        print(f"### change_brief risk rows: "
              f"{[(c.get('path'), c.get('risk')) for c in _cb_exec.get('changes', [])]}")
        show("change_brief brief (five sections + verdict)", _cb_exec.get("brief", ""), 10)
        _cb_ctx1 = next(r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                        if r.get("type") == "context")
        show("change_brief tab in context (assembled)", "\n".join(
            line for line in _cb_ctx1.splitlines()
            if "[change_brief]" in line or "Verdict:" in line or "Changes:" in line
            or "[high]" in line or "[low]" in line
        ) or "(no change_brief lines found)", 12)

        def _cb_paste(app_id, raw):
            return next(r["data"] for r in dispatch(
                services, agent_id,
                {"command": "execute", "app_id": app_id,
                 "action": _fc_json.loads(raw) if isinstance(raw, str) else raw})
                if r.get("command") == "execute")

        _cb_cm = _cb_paste("commit_message", _cb_exec.get("commit_hint", "{}"))
        _cb_cs = _cb_paste("change_scorecard", _cb_exec.get("scorecard_hint", "{}"))
        _cb_rr = _cb_paste("run_report", _cb_exec.get("report_hint", "{}"))
        print(f"### change_brief hints -> commit_message={_cb_cm.get('success')} "
              f"change_scorecard={_cb_cs.get('success')} run_report={_cb_rr.get('success')}")

        _cb_imp2 = _cb_impact + [{"symbol": "rotate_key", "path": "src/auth.py"}]
        _cb_ut = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "change_brief", "tab_label": "Brief",
             "action": {"op": "assemble", "why": "fix auth token refresh",
                        "diff_json": _fc_json.dumps(_cb_diff),
                        "impact_json": _fc_json.dumps(_cb_imp2),
                        "tests_json": _fc_json.dumps(_cb_tests),
                        "gates_json": _fc_json.dumps(_cb_gates)}})
            if r.get("command") == "execute")
        _cb_scaffold = _cb_paste("test_scaffold",
                                 _cb_ut.get("test_hints", "{}").splitlines()[0])
        print(f"### change_brief untested: count={_cb_ut.get('untested_count')} "
              f"verdict={_cb_ut.get('verdict')} "
              f"test_scaffold={_cb_scaffold.get('success')} "
              f"tokens={[u.get('symbol') for u in _cb_ut.get('untested_symbols', [])]}")

        _cb_red_tests = [{"name": "tests/test_auth.py::test_refresh_token", "status": "fail"},
                         {"name": "tests/test_auth.py::test_login", "status": "pass"}]
        _cb_red = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "change_brief", "tab_label": "Brief",
             "action": {"op": "assemble", "why": "fix auth token refresh",
                        "diff_json": _fc_json.dumps(_cb_diff),
                        "tests_json": _fc_json.dumps(_cb_red_tests),
                        "gates_json": _fc_json.dumps(_cb_gates)}})
            if r.get("command") == "execute")
        _cb_reg = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "change_brief", "tab_label": "Brief",
             "action": {"op": "assemble", "why": "fix auth token refresh",
                        "diff_json": _fc_json.dumps(_cb_diff),
                        "gates_json": _fc_json.dumps(_cb_gates),
                        "regression_json": '{"verified": false}'}})
            if r.get("command") == "execute")
        print(f"### change_brief red-test/regression: red={_cb_red.get('verdict')} "
              f"residual={len(_cb_red.get('residual_risks', []))} "
              f"regression={_cb_reg.get('verdict')}")
        _cb_fg = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "change_brief", "tab_label": "Brief",
             "action": {"op": "assemble", "why": "fix auth token refresh",
                        "diff_json": _fc_json.dumps(_cb_diff),
                        "gates_json": '[{"name":"secret","verdict":"fail","severity":"high"}]'}})
            if r.get("command") == "execute")
        _cb_ng = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "change_brief", "tab_label": "Brief",
             "action": {"op": "assemble", "why": "fix auth token refresh",
                        "diff_json": _fc_json.dumps(_cb_diff),
                        "gates_json": '[{"name":"lint","verdict":"pass"}]'}})
            if r.get("command") == "execute")
        print(f"### change_brief gates: failed-gate={_cb_fg.get('verdict')} "
              f"failed={_cb_fg.get('failed_count')} missing-required={_cb_ng.get('verdict')}")

        for _cb_label, _cb_action in (
            ("bad-json", {"op": "assemble", "diff_json": "{not json"}),
            ("empty", {"op": "assemble"}),
            ("bad-op", {"op": "nope"}),
        ):
            _cb_bad = next(r["data"] for r in dispatch(
                services, agent_id,
                {"command": "execute", "app_id": "change_brief", "tab_label": "Brief",
                 "action": _cb_action})
                if r.get("command") == "execute")
            print(f"### change_brief {_cb_label}: success={_cb_bad.get('success')} "
                  f"verdict={_cb_bad.get('verdict')} error={_cb_bad.get('error')!r}")
        _cb_cap = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "change_brief", "tab_label": "Brief",
             "action": {"op": "assemble", "why": "fix",
                        "diff_json": _fc_json.dumps(_cb_diff),
                        "max_changes": 1, "max_tests": 1, "max_chars": 6}})
            if r.get("command") == "execute")
        print(f"### change_brief caps: changes={_cb_cap.get('change_count')} "
              f"truncated={_cb_cap.get('truncated')}")
        _cb_list = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "change_brief", "tab_label": "Brief",
             "action": {"op": "list"}})
            if r.get("command") == "execute")
        _cb_clear = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "execute", "app_id": "change_brief", "tab_label": "Brief",
             "action": {"op": "clear"}})
            if r.get("command") == "execute")
        _cb_tabs = next(r["data"] for r in dispatch(services, agent_id, {"command": "tabs"})
                        if r.get("command") == "tabs")
        print(f"### change_brief list/clear/single-tab: briefs={_cb_list.get('briefs')} "
              f"clear={_cb_clear.get('op')} "
              f"tabs={len([t for t in _cb_tabs if t.get('app_id') == 'change_brief'])}")

        # run_log: per-agent tab-state append-only execution ledger for composed
        # runs (open -> start/record/finish/report/list -> READ context). Records
        # an ordered step->status->summary trace with idempotent step ids so loop
        # retries update in place; purely human-observable, no I/O.
        _rl_open = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "open", "app_id": "run_log", "tab_label": "Log",
             "params": {}})
            if r.get("command") == "open")
        _rl_ctx0 = next(r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                        if r.get("type") == "context")
        show("run_log tab (not executed)", "\n".join(
            line for line in _rl_ctx0.splitlines()
            if "[run_log]" in line or '{"op": "start"' in line
        ) or "(no run_log lines found)", 6)

        def _rl_ex(action):
            return next(r["data"] for r in dispatch(
                services, agent_id,
                {"command": "execute", "app_id": "run_log", "tab_label": "Log",
                 "action": action})
                if r.get("command") == "execute")

        _rl_start = _rl_ex({"op": "start", "run_id": "r1", "goal": "fix bug",
                            "recipe": "search_read_edit_test"})
        print(f"### run_log start: open={_rl_open['status']} "
              f"success={_rl_start.get('success')} run={_rl_start.get('run_id')} "
              f"status={_rl_start.get('status')} steps={_rl_start.get('step_count')}")
        _rl_r1 = _rl_ex({"op": "record", "run_id": "r1", "step": "1",
                         "app_id": "fetch_url", "status": "ok", "summary": "fetched page"})
        _rl_r2 = _rl_ex({"op": "record", "run_id": "r1", "step": "2",
                         "app_id": "patch_apply", "status": "fail", "summary": "stale hunk"})
        print(f"### run_log record: success={_rl_r2.get('success')} "
              f"steps={_rl_r2.get('step_count')} ok={_rl_r2.get('ok_count')} "
              f"fail={_rl_r2.get('fail_count')} skip={_rl_r2.get('skip_count')} "
              f"failures={[f.get('step') for f in _rl_r2.get('failures', [])]}")
        _rl_ctx1 = next(r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                        if r.get("type") == "context")
        show("run_log tab in context (two steps, one failed)", "\n".join(
            line for line in _rl_ctx1.splitlines()
            if "[run_log]" in line or line.strip().startswith("Run:")
            or "Steps:" in line or line.strip().startswith(("1. [", "2. ["))
            or line.strip().startswith(("Failed:", "- 2:"))
        ) or "(no run_log lines found)", 16)

        _rl_again = _rl_ex({"op": "record", "run_id": "r1", "step": "2",
                            "app_id": "patch_apply", "status": "ok", "summary": "applied"})
        print(f"### run_log idempotent re-record: success={_rl_again.get('success')} "
              f"steps={_rl_again.get('step_count')} fail={_rl_again.get('fail_count')}")
        _rl_finish = _rl_ex({"op": "finish", "run_id": "r1", "outcome": "partial"})
        _rl_report = _rl_ex({"op": "report", "run_id": "r1"})
        _rl_list = _rl_ex({"op": "list"})
        print(f"### run_log finish/report/list: status={_rl_finish.get('status')} "
              f"report_ok={_rl_report.get('success')} "
              f"runs={[r.get('run_id') for r in _rl_list.get('runs', [])]}")
        show("run_log compact report", _rl_report.get("report", ""), 10)

        for _rl_label, _rl_action in (
            ("no-run-id", {"op": "record", "step": "x"}),
            ("unknown", {"op": "record", "run_id": "nope", "step": "x"}),
            ("bad-status", {"op": "record", "run_id": "r1", "step": "x", "status": "maybe"}),
            ("duplicate", {"op": "start", "run_id": "r1"}),
        ):
            _rl_bad = _rl_ex(_rl_action)
            print(f"### run_log {_rl_label}: success={_rl_bad.get('success')} "
                  f"error={_rl_bad.get('error')!r}")
        _rl_cap = _rl_ex({"op": "record", "run_id": "r1", "step": "a", "max_steps": 1})
        print(f"### run_log cap: steps={_rl_cap.get('step_count')} "
              f"truncated={_rl_cap.get('truncated')}")
        _rl_tabs = next(r["data"] for r in dispatch(services, agent_id, {"command": "tabs"})
                        if r.get("command") == "tabs")
        print(f"### run_log single-tab: "
              f"tabs={len([t for t in _rl_tabs if t.get('app_id') == 'run_log'])}")
        _rl_clear = _rl_ex({"op": "clear", "run_id": "r1"})
        print(f"### run_log clear: op={_rl_clear.get('op')}")
        dispatch(services, agent_id,
                 {"command": "close_tab", "tab_id": _rl_open.get("tab_id")})

        # run_budget: per-agent tab-state resource governor for composed runs
        # (open -> define/charge/report/observe/list/clear -> READ context).
        # Charges are idempotent by step id so loop retries do not double-count;
        # a halt is a valid result, not an error. No I/O.
        _rb_open = next(r["data"] for r in dispatch(
            services, agent_id,
            {"command": "open", "app_id": "run_budget", "tab_label": "Budget",
             "params": {}})
            if r.get("command") == "open")
        _rb_ctx0 = next(r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                        if r.get("type") == "context")
        show("run_budget tab (not executed)", "\n".join(
            line for line in _rb_ctx0.splitlines()
            if "[run_budget]" in line or '{"op": "define"' in line
        ) or "(no run_budget lines found)", 6)

        def _rb_ex(action):
            return next(r["data"] for r in dispatch(
                services, agent_id,
                {"command": "execute", "app_id": "run_budget", "tab_label": "Budget",
                 "action": action})
                if r.get("command") == "execute")

        _rb_def = _rb_ex({"op": "define", "run_id": "r1", "goal": "fix bug",
                          "max_steps": 5, "max_fetches": 2, "max_tool_calls": 10})
        print(f"### run_budget define: open={_rb_open['status']} "
              f"success={_rb_def.get('success')} within={_rb_def.get('within_budget')} "
              f"halted={_rb_def.get('halted')} halt={_rb_def.get('halt_reason')!r} "
              f"used={_rb_def.get('used')}")
        _rb_ctx1 = next(r["content"] for r in dispatch(services, agent_id, {"command": "context"})
                        if r.get("type") == "context")
        show("run_budget tab in context (defined, zeroed)", "\n".join(
            line for line in _rb_ctx1.splitlines()
            if "[run_budget]" in line or line.strip().startswith(("Run:", "Steps:", "Fetches:"))
        ) or "(no run_budget lines found)", 12)

        _rb_s1 = _rb_ex({"op": "charge", "run_id": "r1", "step": "s1", "kind": "step"})
        _rb_f1 = _rb_ex({"op": "charge", "run_id": "r1", "step": "f1", "kind": "fetch"})
        print(f"### run_budget charge: success={_rb_f1.get('success')} "
              f"steps={_rb_f1.get('used', {}).get('step')} "
              f"fetches={_rb_f1.get('used', {}).get('fetch')} "
              f"ledger={len(_rb_f1.get('ledger', []))} within={_rb_f1.get('within_budget')}")
        _rb_report = _rb_ex({"op": "report", "run_id": "r1"})
        _rb_observe = _rb_ex({"op": "observe", "run_id": "r1"})
        print(f"### run_budget report/observe: report_ok={_rb_report.get('success')} "
              f"observe_ok={_rb_observe.get('success')} "
              f"unchanged={_rb_report.get('report') == _rb_observe.get('report')}")
        show("run_budget compact report", _rb_report.get("report", ""), 10)

        _rb_f2 = _rb_ex({"op": "charge", "run_id": "r1", "step": "f2", "kind": "fetch"})
        _rb_f3 = _rb_ex({"op": "charge", "run_id": "r1", "step": "f3", "kind": "fetch"})
        print(f"### run_budget halt: success={_rb_f3.get('success')} "
              f"halted={_rb_f3.get('halted')} halt={_rb_f3.get('halt_reason')!r} "
              f"within={_rb_f3.get('within_budget')} "
              f"fetches={_rb_f3.get('used', {}).get('fetch')}")
        _rb_recharge = _rb_ex({"op": "charge", "run_id": "r1", "step": "s1",
                               "kind": "step", "amount": 3})
        print(f"### run_budget idempotent re-charge: success={_rb_recharge.get('success')} "
              f"steps={_rb_recharge.get('used', {}).get('step')} "
              f"ledger={len(_rb_recharge.get('ledger', []))}")

        for _rb_label, _rb_action in (
            ("bad-amount", {"op": "charge", "run_id": "r1", "step": "x", "amount": -1}),
            ("unknown", {"op": "charge", "run_id": "nope"}),
            ("duplicate", {"op": "define", "run_id": "r1"}),
            ("bad-kind", {"op": "charge", "run_id": "r1", "step": "x", "kind": "bogus"}),
        ):
            _rb_bad = _rb_ex(_rb_action)
            print(f"### run_budget {_rb_label}: success={_rb_bad.get('success')} "
                  f"error={_rb_bad.get('error')!r}")
        _rb_list = _rb_ex({"op": "list"})
        _rb_cap = _rb_ex({"op": "charge", "run_id": "r1", "step": "z",
                          "max_steps_ledger": 1})
        print(f"### run_budget list/cap: runs={_rb_list.get('runs')} "
              f"ledger={len(_rb_cap.get('ledger', []))} "
              f"truncated={_rb_cap.get('truncated')}")
        _rb_tabs = next(r["data"] for r in dispatch(services, agent_id, {"command": "tabs"})
                        if r.get("command") == "tabs")
        print(f"### run_budget single-tab: "
              f"tabs={len([t for t in _rb_tabs if t.get('app_id') == 'run_budget'])}")
        _rb_clear = _rb_ex({"op": "clear", "run_id": "r1"})
        _rb_after = _rb_ex({"op": "list"})
        print(f"### run_budget clear: op={_rb_clear.get('op')} "
              f"runs={_rb_after.get('runs')}")
        dispatch(services, agent_id,
                 {"command": "close_tab", "tab_id": _rb_open.get("tab_id")})

        print("\nOBSERVE SESSION COMPLETE — read the above as the agent would.")
        return 0
    finally:
        try:
            httpd.shutdown()
        except Exception:
            pass
        try:
            httpd.server_close()
        except Exception:
            pass
        stop_services(services)


if __name__ == "__main__":
    sys.exit(main())

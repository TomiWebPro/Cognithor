"""Agents that answer through Claude Code, with a stand-in for the program."""

from __future__ import annotations

import json
import os
import sys
import time

import pytest

from endpoint import EndpointManager, Message, claude_code
from endpoint.claude_code import ClaudeCodeError, ClaudeCodeProvider, find_program, provider_record
from endpoint.database import Tracker
from log_service import LogService
from log_service.database import LogDatabase

# Says what it was given, as the real program would print an answer.
_PROGRAM = r'''
import json, os, sys, time
say = lambda **e: print(json.dumps(e), flush=True)
args = sys.argv[1:]
mode = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "mode")).read()
if args[:2] == ["auth", "status"]:
    say(loggedIn=mode != "out", authMethod="api_key" if mode == "key" else "claude.ai", email="someone@example.com")
    sys.exit(mode == "out")
asked = sys.stdin.buffer.read().decode("utf-8")
say(type="system", subtype="init", apiKeySource="ANTHROPIC_API_KEY" if mode == "key" else "none")
if mode == "slow":
    time.sleep(60)
if mode == "out":
    say(type="result", subtype="success", is_error=True, result="Not logged in")
    sys.exit(1)
if mode == "old":
    sys.exit("error: unknown option '--safe-mode'")
delta = lambda **d: say(type="stream_event", event={"type": "content_block_delta", "delta": d})
delta(type="thinking_delta", thinking="Hm.")
delta(type="text_delta", text="Hel")
delta(type="text_delta", text="lo")
say(type="result", subtype="success", is_error=False, total_cost_usd=0.5,
    result="Hello " + json.dumps([args, asked, os.listdir(".")]),
    usage=dict(input_tokens=9, output_tokens=7, cache_read_input_tokens=64, cache_creation_input_tokens=3))
'''


@pytest.fixture
def program(tmp_path, monkeypatch):
    home = tmp_path / "bin"
    home.mkdir()
    (home / "stand_in.py").write_text(_PROGRAM, encoding="utf-8")
    if sys.platform == "win32":
        start = home / "claude.cmd"
        start.write_text(f'@"{sys.executable}" "%~dp0stand_in.py" %*\n')
    else:
        start = home / "claude"
        start.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{home}/stand_in.py" "$@"\n')
        start.chmod(0o755)
    monkeypatch.delenv("COGNITHOR_CLAUDE_CODE", raising=False)
    monkeypatch.setenv("PATH", f"{home}{os.pathsep}{os.environ['PATH']}")

    def behave(mode):
        (home / "mode").write_text(mode)
        return ClaudeCodeProvider(provider_record())

    behave("good")
    return behave


def test_it_only_answers_and_keeps_nothing(program):
    seen = []
    text, usage = program("good").chat(
        [Message("system", "Kurz."), Message("user", 'Grüße & "%PATH%" | echo')], "opus",
        on_delta=lambda kind, part: seen.append((kind, part)),
    )
    args, asked, folder = json.loads(text.removeprefix("Hello "))
    assert asked == 'Kurz.\n\nGrüße & "%PATH%" | echo' and folder == []
    assert args[args.index("--model") + 1] == "opus" and args[args.index("--tools") + 1] == ""
    assert {"-p", "--strict-mcp-config", "--safe-mode", "--no-session-persistence"} <= set(args)
    assert seen == [("reasoning", "Hm."), ("content", "Hel"), ("content", "lo")]
    assert (usage.input_tokens, usage.output_tokens, usage.cache_read_tokens) == (9, 7, 64)
    assert usage.reasoning_content == "Hm." and usage.cost == 0.0


def test_with_an_api_key_it_costs_and_the_status_says_so(program):
    _, usage = program("key").chat([Message("user", "hi")], "haiku")
    assert usage.cost == 0.5
    now = claude_code.status()
    assert now["installed"] and now["signed_in"] and not now["on_plan"]


@pytest.mark.parametrize("mode, why", [("out", "Not logged in"), ("old", "--safe-mode")])
def test_it_says_why_it_does_not_answer(program, mode, why):
    with pytest.raises(ClaudeCodeError, match=why):
        program(mode).chat([Message("user", "hi")], "opus")
    assert claude_code.status()["signed_in"] is (mode != "out")


def test_it_is_stopped_when_it_takes_too_long(program, monkeypatch):
    provider = program("slow")
    monkeypatch.setattr(claude_code, "max", lambda *_: 2, raising=False)
    began = time.monotonic()
    with pytest.raises(ClaudeCodeError, match="within 2 seconds"):
        provider.chat([Message("user", "hi")], "opus")
    assert time.monotonic() - began < 20


@pytest.mark.parametrize("model", ["opus & calc", "--dangerously-skip-permissions", "a b", '"'])
def test_a_model_name_cannot_smuggle_in_options(program, model):
    with pytest.raises(ClaudeCodeError, match="name of a Claude model"):
        program("good").chat([Message("user", "hi")], model)


def test_a_program_in_the_current_folder_is_not_run(tmp_path, monkeypatch):
    for name in ("claude", "claude.exe", "claude.cmd"):
        (tmp_path / name).write_text("x")
        (tmp_path / name).chmod(0o755)
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("COGNITHOR_CLAUDE_CODE", raising=False)
    monkeypatch.setattr(claude_code.Path, "home", lambda: tmp_path / "nobody")
    monkeypatch.setenv("PATH", os.pathsep.join(["", "."]))
    assert find_program() is None


def test_it_becomes_a_provider_that_agents_can_choose(program, tmp_path):
    log = LogService(database=LogDatabase(db_path=tmp_path / "log.db", use_encryption=False))
    tracker = Tracker(db_path=tmp_path / "db.db", use_encryption=False, log_service=log)
    manager = EndpointManager(tracker=tracker, log_service=log)
    manager.add_plan(provider_record())
    record = manager.add_plan(provider_record())
    assert list(record.models) == ["opus", "sonnet", "haiku", "fable"]
    assert len([p for p in tracker.list_providers() if p.auth_type == claude_code.AUTH_TYPE]) == 1
    text, _ = manager.chat([Message("user", "hi")], provider="claude-code", model="sonnet")
    assert text.startswith("Hello ")
    manager.close()

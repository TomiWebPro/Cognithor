"""Lets agents answer through the Claude Code program on this computer.

Anthropic does not let other programs use a Claude subscription themselves, so
this does not: it runs the unchanged program that the user installed and signed
in to, with every way to sign in that it has, and reads what it prints. It never
asks for, reads or keeps a sign-in. The user signs in in Claude Code itself.
https://code.claude.com/docs/en/legal-and-compliance
"""

from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Callable, Optional

from .models import Message, ProviderRecord

AUTH_TYPE = "claude_code"
PROVIDER = "claude-code"
GUIDE_URL = "https://code.claude.com/docs/en/quickstart"

# The names Claude Code itself gives its models; each is always the newest.
MODELS = [
    {"id": "opus", "name": "Claude Opus", "description": "For complex work in many steps."},
    {"id": "sonnet", "name": "Claude Sonnet", "description": "For lighter, well-defined work."},
    {"id": "haiku", "name": "Claude Haiku", "description": "Fast, for simple work."},
    {"id": "fable", "name": "Claude Fable", "description": "For the hardest and longest work."},
]

_MODEL_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._\[\]-]{0,80}")
_MAX_OUTPUT = 5 * 1024 * 1024
_MAX_LINE = 2 * 1024 * 1024
_WINDOWS = sys.platform == "win32"

# Cognithor has its own tools and its own context, so Claude Code only answers:
# no tools, no servers, none of the user's own additions, nothing kept.
_ONLY_ANSWER = [
    "--tools", "", "--strict-mcp-config", "--safe-mode", "--no-session-persistence",
    "--system-prompt", "Follow the message you are given. Answer in text only.",
]


class ClaudeCodeError(RuntimeError):
    """Something the user can read and act on."""


def find_program() -> Optional[str]:
    """The installed program. The current folder is never searched: agents write there."""
    chosen = os.environ.get("COGNITHOR_CLAUDE_CODE")
    if chosen:
        return chosen if Path(chosen).is_absolute() and Path(chosen).is_file() else None
    names = ("claude.exe", "claude.cmd") if _WINDOWS else ("claude",)
    places = [*os.environ.get("PATH", "").split(os.pathsep), str(Path.home() / ".local" / "bin")]
    for place in places:
        place = place.strip('"')
        if not place or not os.path.isabs(place):
            continue
        for name in names:
            found = os.path.join(place, name)
            if os.path.isfile(found) and os.access(found, os.X_OK):
                return found
    return None


def _start(command: list[str], folder: str, errors: Any) -> subprocess.Popen:
    own_group = (
        {"creationflags": subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP}
        if _WINDOWS else {"start_new_session": True}
    )
    return subprocess.Popen(
        command, cwd=folder, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=errors,
        **own_group,
    )


def _stop(process: subprocess.Popen) -> None:
    """Ends the program with whatever it started."""
    if process.poll() is not None:
        return
    try:
        if _WINDOWS:
            subprocess.run(
                ["taskkill", "/T", "/F", "/PID", str(process.pid)],
                capture_output=True, timeout=10, creationflags=subprocess.CREATE_NO_WINDOW,
            )
        else:
            os.killpg(process.pid, signal.SIGKILL)
    except (OSError, subprocess.SubprocessError):
        process.kill()


def status() -> dict[str, Any]:
    """Whether the program is there and signed in, as it says itself."""
    program = find_program()
    found = {
        "installed": program is not None, "signed_in": False, "on_plan": False,
        "account": None, "guide_url": GUIDE_URL,
    }
    if program is None:
        return found
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        process = _start([program, "auth", "status"], folder, subprocess.DEVNULL)
        try:
            said, _ = process.communicate(timeout=20)
            about = json.loads(said)
        except (subprocess.TimeoutExpired, ValueError):
            about = {}
        finally:
            _stop(process)
    if isinstance(about, dict) and process.returncode == 0:
        found["signed_in"] = True
        # With an API key in the environment Claude Code bills that key instead.
        found["on_plan"] = about.get("authMethod") in ("claude.ai", "oauth_token")
        found["account"] = about.get("email") or None
    return found


class ClaudeCodeProvider:
    """Answers like ``HttpProvider``, through the program."""

    def __init__(self, record: ProviderRecord):
        self.record = record
        # Every run is a program of its own, so only a few at a time.
        self._places = threading.BoundedSemaphore(max(1, int(record.max_concurrent or 1)))

    def close(self) -> None:
        """Nothing stays open between two answers."""

    def chat(
        self,
        messages: list[Message],
        model: Optional[str] = None,
        temperature: float = 0.7,
        max_tokens: Optional[int] = None,
        on_delta: Optional[Callable[[str, str], None]] = None,
    ):
        """Claude Code sets temperature and length itself."""
        model = model or MODELS[0]["id"]
        if not _MODEL_NAME.fullmatch(model):
            raise ClaudeCodeError("That is not the name of a Claude model.")
        program = find_program()
        if program is None:
            raise ClaudeCodeError("Claude Code is not installed on this computer.")
        began = time.perf_counter()
        limit = max(30, min(int(self.record.timeout_seconds or 300), 900))
        if not self._places.acquire(timeout=limit):
            raise ClaudeCodeError("Claude Code is still busy with other agents.")
        try:
            return self._ask(program, messages, model, limit, began, on_delta)
        finally:
            self._places.release()

    def _ask(self, program, messages, model, limit, began, on_delta):
        from .providers import MAX_CONTENT_CHARS, UsageInfo

        command = [
            program, "-p", "--model", model, "--output-format", "stream-json", "--verbose",
            "--include-partial-messages", "--max-turns", "1", *_ONLY_ANSWER,
        ]
        prompt = "\n\n".join(m.content for m in messages if m.content).encode("utf-8")
        text: list[str] = []
        thought: list[str] = []
        result: dict[str, Any] = {}
        key_source = None
        size = 0
        late = threading.Event()
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder, \
                tempfile.TemporaryFile() as errors:
            process = _start(command, folder, errors)

            def time_is_up() -> None:
                late.set()
                _stop(process)

            clock = threading.Timer(limit, time_is_up)
            clock.daemon = True
            clock.start()
            try:
                try:
                    process.stdin.write(prompt)
                    process.stdin.close()
                except OSError:
                    pass  # It ended early; what it printed says why.
                while line := process.stdout.readline(_MAX_LINE):
                    size += len(line)
                    if size > _MAX_OUTPUT:
                        raise ClaudeCodeError("Claude Code answered far too much.")
                    try:
                        event = json.loads(line)
                    except ValueError:
                        continue
                    if not isinstance(event, dict):
                        continue
                    kind = event.get("type")
                    if kind == "system" and "apiKeySource" in event:
                        key_source = event["apiKeySource"]
                    elif kind == "result":
                        result = event
                    elif kind == "stream_event":
                        delta = (event.get("event") or {}).get("delta") or {}
                        for name, part, kept in (
                            ("content", delta.get("text"), text),
                            ("reasoning", delta.get("thinking"), thought),
                        ):
                            if isinstance(part, str) and part:
                                kept.append(part)
                                if on_delta is not None:
                                    on_delta(name, part)
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                pass  # It has answered; that it lingers does not matter.
            finally:
                clock.cancel()
                _stop(process)
                process.stdout.close()
            errors.seek(0)
            complaint = errors.read(600).decode("utf-8", errors="replace").strip()
        if late.is_set():
            raise ClaudeCodeError(f"Claude Code did not answer within {limit} seconds.")
        answer = result.get("result")
        if result.get("is_error") or not isinstance(answer, str):
            said = answer if isinstance(answer, str) and answer else complaint
            raise ClaudeCodeError(f"Claude Code did not answer: {(said or 'no reason given')[:600]}")
        answer = answer or "".join(text)
        if on_delta is not None and not text and answer:
            on_delta("content", answer)

        spent = result.get("usage") if isinstance(result.get("usage"), dict) else {}

        def count(name: str) -> int:
            value = spent.get(name)
            return value if isinstance(value, int) and value > 0 else 0

        on_plan = key_source in (None, "none", "oauth")
        cost = result.get("total_cost_usd")
        length = len(answer)
        return answer[:MAX_CONTENT_CHARS], UsageInfo(
            input_tokens=count("input_tokens"),
            output_tokens=count("output_tokens"),
            cache_read_tokens=count("cache_read_input_tokens"),
            cache_write_tokens=count("cache_creation_input_tokens"),
            # A plan is paid by the month; what Claude Code names is a guess.
            cost=0.0 if on_plan or not isinstance(cost, (int, float)) else float(cost),
            duration_ms=(time.perf_counter() - began) * 1000,
            model=model,
            response_bytes=size,
            content_truncated=length > MAX_CONTENT_CHARS,
            original_content_chars=length,
            reasoning_content="".join(thought),
        )


def provider_record() -> ProviderRecord:
    return ProviderRecord(
        name=PROVIDER,
        base_url="https://code.claude.com",  # Names the program; nothing is sent there.
        auth_type=AUTH_TYPE,
        timeout_seconds=300,
        max_concurrent=3,
    )

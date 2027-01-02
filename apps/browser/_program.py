"""Runs agent-browser (Apache-2.0, https://github.com/vercel-labs/agent-browser).

It is a separate program that keeps one browser per session in the background.
Commands go in as JSON over stdin, so no text of an agent or a page ever
becomes an option of the program.
"""
from __future__ import annotations

import json
import os
import platform
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Optional

from apps.browser._gate import gate_address

_TIMEOUT = 75
# A browser that nobody uses goes away by itself, also when Cognithor ends.
_IDLE = "20m"
_MAX_BROWSERS = 4
# What a program needs to run at all. Keys and tokens of Cognithor stay out.
_ENV = ("PATH", "PATHEXT", "SYSTEMROOT", "WINDIR", "COMSPEC", "TEMP", "TMP", "TMPDIR", "HOME", "USERPROFILE",
        "HOMEDRIVE", "HOMEPATH", "APPDATA", "LOCALAPPDATA", "PROGRAMFILES", "PROGRAMFILES(X86)", "PROGRAMDATA",
        "SYSTEMDRIVE", "LANG", "LC_ALL", "DISPLAY", "WAYLAND_DISPLAY", "XDG_RUNTIME_DIR")
_INSTALL = ("The program agent-browser is not installed. Ask the user to install it "
            "(npm install -g agent-browser) or to set its path in the settings of this app")


class BrowserTrouble(Exception):
    """Something the agent should read."""


def _program(config: dict) -> str:
    given = str(config.get("program") or "").strip()
    found = os.path.expanduser(given) if given else shutil.which("agent-browser")
    if not found or not os.path.isfile(found):
        raise BrowserTrouble(_INSTALL if not given else f"There is no program at {given}. Ask the user to check the settings")
    if os.name == "nt" and not found.lower().endswith(".exe"):
        # npm puts a script there, which would run through cmd.exe.
        machine = "arm64" if "arm" in platform.machine().lower() else "x64"
        found = str(Path(found).parent / "node_modules/agent-browser/bin" / f"agent-browser-win32-{machine}.exe")
        if not os.path.isfile(found):
            raise BrowserTrouble(_INSTALL)
    return found


def _browser(config: dict) -> Optional[str]:
    """A browser to use, or None when agent-browser finds one on its own."""
    given = str(config.get("browser_path") or "").strip()
    if given:
        return os.path.expanduser(given)
    if os.name != "nt" or (Path.home() / ".agent-browser/browsers").is_dir():
        return None
    places = [os.environ.get(n) for n in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA")]
    places = [Path(p) for p in places if p]
    if any((p / "Google/Chrome/Application/chrome.exe").is_file() for p in places):
        return None
    # Every Windows has Edge, and agent-browser does not look for it.
    return next((str(p / "Microsoft/Edge/Application/msedge.exe") for p in places
                 if (p / "Microsoft/Edge/Application/msedge.exe").is_file()), None)


def _room() -> Path:
    room = Path(tempfile.gettempdir()) / "cognithor-browser"
    room.mkdir(mode=0o700, exist_ok=True)
    return room


def run(config: dict, session: str, commands: list[list[str]]) -> list[dict]:
    """Runs commands one after the other and returns an answer for each that ran."""
    program, browser, room = _program(config), _browser(config), _room()
    # Only this empty file is read: the settings of the user could hand over
    # the browser with all sign-ins.
    settings = room / "config.json"
    settings.write_text("{}", encoding="utf-8")
    call = [program, "--config", str(settings), "--namespace", "cognithor", "--session", session, "--json",
            "--idle-timeout", _IDLE, "--max-sessions", str(_MAX_BROWSERS),
            # <-loopback>: without it a browser reaches this computer past the proxy.
            "--proxy", gate_address(), "--proxy-bypass", "<-loopback>",
            "--args", "--webrtc-ip-handling-policy=disable_non_proxied_udp", "--no-webmcp"]
    if browser:
        call += ["--executable-path", browser]
    env = {name: os.environ[name] for name in _ENV if os.environ.get(name)}
    env.update(AGENT_BROWSER_NO_VERSION_CHECK="1", AGENT_BROWSER_DEFAULT_TIMEOUT="20000", NO_COLOR="1")
    try:
        done = subprocess.run(
            [*call, "batch", "--bail"], input=json.dumps(commands).encode(), capture_output=True,
            cwd=room, env=env, timeout=_TIMEOUT, shell=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired:
        raise BrowserTrouble(f"The browser did not answer within {_TIMEOUT} seconds") from None
    except OSError as exc:
        raise BrowserTrouble(f"agent-browser could not be started: {exc}") from None
    try:
        answers = json.loads(done.stdout.decode("utf-8", errors="replace"))
    except ValueError:
        said = done.stderr.decode("utf-8", errors="replace").strip() or "no reason given"
        raise BrowserTrouble(f"The browser could not be used: {said}") from None
    if isinstance(answers, dict):
        raise BrowserTrouble(f"The browser could not be used: {answers.get('error') or 'no reason given'}")
    return [a for a in answers if isinstance(a, dict)]

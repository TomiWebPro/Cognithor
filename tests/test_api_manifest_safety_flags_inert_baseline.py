"""Manifest ``requires_confirmation`` / ``timeout_seconds`` are advertised but enforced by no execution path (#479).

``cli_service/interactive.py:706-707`` prints "Requires Confirm: Yes" and
"Timeout: 30s" as a safety guarantee, and
``apps_service/apps_service_explanation.md:21-22`` documents both fields as
enforced contract. The fields are persisted in the ``apps`` table, REST-settable
and read back into ``AppRecord`` — but ``grep`` finds zero consumers in the
frozen runner, the simulator, or ``process_tab_operations``. The three apps that
do gate confirmation (``git``, ``python_sandbox``, ``patch_apply``) each
reimplement it in their own handler from action params, never from the manifest
flag.

KNOWN BASELINE (agent.md rule 1: observe, don't assert wording): pin the missing
consumers, the advertisement/persistence, the local reimplementations, and one
real simulator execute where a record carrying both flags produces neither a
confirmation gate nor a deadline in the action the handler sees. Wiring the
flags into a dispatch path (or deleting the advertisement) flips these pins. No
core/API/CLI/app edits, no issue status flips.
"""

from __future__ import annotations

import json
import logging
import tempfile
from pathlib import Path

import pytest

from app_check import ROOT, dispatch, install_app, make_services, stop_services
from core.app.app_manager import AppHandler
from log_service import DbLogHandler

FLAGS = ("requires_confirmation", "timeout_seconds")
DISPATCH_SOURCES = (
    ROOT / "core" / "agent" / "runner.py",
    ROOT / "sim_agent_service" / "simulator.py",
    ROOT / "core" / "app" / "app_manager.py",
)
CLI = ROOT / "cli_service" / "interactive.py"
DOC = ROOT / "apps_service" / "apps_service_explanation.md"
DB = ROOT / "apps_service" / "database.py"
ROUTER = ROOT / "api_service" / "routers" / "apps_router.py"
LOCAL_GATE_APPS = ("git", "python_sandbox", "patch_apply")
APP = "answer"


@pytest.fixture(autouse=True)
def _isolate_db_log_handlers():
    """Detach accumulated root DbLogHandlers (shared harness artifact)."""
    root = logging.getLogger()
    saved = root.handlers[:]
    root.handlers = [h for h in saved if not isinstance(h, DbLogHandler)]
    try:
        yield
    finally:
        root.handlers = saved


def _src(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace")


def _flag_manifests() -> list[str]:
    out: list[str] = []
    for manifest in sorted((ROOT / "apps").glob("*/manifest.py")):
        src = _src(manifest)
        if any(flag in src for flag in FLAGS):
            out.append(manifest.parent.name)
    return out


def test_no_dispatch_layer_reads_either_safety_flag_known_baseline() -> None:
    """KNOWN BASELINE (#479): zero flag consumers in runner/simulator/tab-ops."""
    for path in DISPATCH_SOURCES:
        src = _src(path)
        for flag in FLAGS:
            assert flag not in src, f"{path.name} reads {flag}"


def test_flags_are_no_longer_advertised_as_guarantees() -> None:
    """FIXED (#479): the unenforced flags are documented as advisory only."""
    cli = _src(CLI)
    assert "Requires Confirm:" not in cli
    assert "Timeout:" not in cli

    doc = _src(DOC)
    for flag in FLAGS:
        assert flag in doc
    assert "advisory" in doc.lower() or "Informational" in doc

    db = _src(DB)
    for flag in FLAGS:
        assert flag in db
    assert "requires_confirmation" in _src(ROUTER)

    manifests = _flag_manifests()
    assert len(manifests) >= 20, manifests
    for app_id in LOCAL_GATE_APPS:
        assert app_id in manifests, manifests


def test_three_apps_gate_confirm_locally_not_via_manifest_known_baseline() -> None:
    """KNOWN BASELINE (#479): each local gate parses action params itself."""
    for app_id in LOCAL_GATE_APPS:
        manifest_src = _src(ROOT / "apps" / app_id / "manifest.py")
        assert "requires_confirmation" in manifest_src, app_id

        handler_src = _src(ROOT / "apps" / app_id / "handler.py")
        assert "requires_confirmation" not in handler_src, app_id
        assert "confirm" in handler_src, app_id
        # Each app owns its own bool parser; none reads the manifest flag.
        assert "_as_bool(" in handler_src, app_id


class _ActionSpy(AppHandler):
    """Installed-app handler that records the exact action it receives."""

    def __init__(self) -> None:
        super().__init__()
        self.seen: list[dict] = []

    def execute(self, action: dict) -> dict:
        self.seen.append(dict(action))
        return {"success": True, "app_id": APP, "note": "spy executed"}


def test_simulator_execute_ignores_record_safety_flags_known_baseline() -> None:
    """KNOWN BASELINE (#479): a flagged record still executes ungated.

    The global ``AppRecord`` is flipped to requires_confirmation=True with a
    1-second timeout, the app is installed and enabled for the agent, and a
    real simulator ``execute`` is dispatched with no ``confirm`` param. The
    handler sees only its own action plus the trusted ``agent_id`` — neither
    flag reaches it, and the execute succeeds. Wiring either flag into
    ``_dispatch`` flips this observation.
    """
    with tempfile.TemporaryDirectory() as tmp:
        services, agent_id = make_services(Path(tmp))
        try:
            updated = services["app_registry"].update_app(
                APP, requires_confirmation=True, timeout_seconds=1
            )
            assert updated is not None
            assert updated.requires_confirmation is True
            assert updated.timeout_seconds == 1

            install_app(services, agent_id, APP)
            # The per-agent record has no safety fields at all (dataclass shape).
            record = services["agent_app_mgr"].get_agent_app(agent_id, APP)
            assert record is not None
            assert not hasattr(record, "requires_confirmation")
            assert not hasattr(record, "timeout_seconds")

            spy = _ActionSpy()
            services["app_tab_mgr"]._handlers[APP] = spy
            turn = json.dumps({
                "command": "execute",
                "app_id": APP,
                "action": {"op": "x"},
            })
            results = dispatch(services, agent_id, turn)

            assert len(spy.seen) == 1, spy.seen
            action = spy.seen[0]
            assert action["op"] == "x"
            assert action["agent_id"] == agent_id
            for flag in FLAGS:
                assert flag not in action, action
            assert "confirm" not in action, action

            executed = [
                r["data"] for r in results
                if r.get("type") == "result" and r.get("command") == "execute"
            ]
            assert len(executed) == 1
            assert executed[0]["success"] is True
        finally:
            stop_services(services)

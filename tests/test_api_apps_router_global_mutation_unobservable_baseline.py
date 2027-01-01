"""Global app-registry DELETE/PUT are cause-less, non-durable world mutations (#492).

``DELETE /apps/{app_id}`` hard-deletes a row shared by every agent and
``PUT /apps/{app_id}`` overwrites its operator-managed flags, yet
``api_service/routers/apps_router.py`` writes no past-action cause row and the
simulator exposes no command that can produce (or even report) the transition.
Worse, both startup paths call ``AppRegistry.scan_apps_directory``, which
unconditionally re-registers deleted rows and forces ``is_available=True`` —
so the next boot silently reverts the operator's world again. A human rehearsing
in ``python -m cli_service.server -s`` cannot step into either transition.

These are KNOWN BASELINE observation smokes (agent.md rule 1: observe, don't
assert wording): pin the absent cause writer, the hard DELETE and the flag
overwrite, then observe one app vanish from the world with no cause and reappear
after a rescan. The frozen ``api_service`` exception is used exactly as in
#310/#319/#320/#332/#486/#489 — no code under it (or under ``apps_service`` /
``core`` / ``sim_agent_service``) is edited and no issue Status is flipped.
Landing a durable, observable command flips these pins.
"""

from __future__ import annotations

import inspect
import json
import logging
import tempfile
from pathlib import Path

import pytest

from api_service.routers import apps_router
from app_check import ROOT, dispatch, install_app, make_services, stop_services
from log_service import DbLogHandler
from sim_agent_service import simulator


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


def _context_content(results: list[dict]) -> str:
    for r in results:
        if r.get("type") == "context" and isinstance(r.get("content"), str):
            return r["content"]
    raise AssertionError(f"no context observation in {results!r}")


def test_global_registry_delete_put_write_no_cause_row_known_baseline() -> None:
    """FIXED (#492): the two routes persist and record one cause row per agent."""
    delete_src = inspect.getsource(apps_router.unregister_app)
    put_src = inspect.getsource(apps_router.update_app)
    assert "app_registry.unregister_app(app_id)" in delete_src
    for token in ("record_global_mutation", "past_actions_svc"):
        assert token in delete_src, token
        assert token in put_src, token
    for flag in ("is_available", "requires_confirmation", "timeout_seconds"):
        assert flag in put_src, flag

    db_src = (Path(ROOT) / "apps_service" / "database.py").read_text(encoding="utf-8")
    assert 'DELETE FROM apps WHERE app_id = ?' in db_src  # hard delete


def test_startup_scan_overwrites_operator_managed_flags_known_baseline() -> None:
    """FIXED (#492): the boot scan preserves operator-managed columns.

    The unconditional flag overwrite survives only behind the intentional
    ``refresh_managed`` reset path; the default boot scan refreshes genuinely
    derived metadata (manifest JSON / version / directory) and leaves the
    operator's ``is_available`` / ``requires_confirmation`` /
    ``timeout_seconds`` / name / description / icon alone. Discovery still
    registers manifests with no row yet (a present directory is a present
    app — see reset_apps_to_manifest_defaults for the tombstone rationale).
    """
    db_src = (Path(ROOT) / "apps_service" / "database.py").read_text(encoding="utf-8")
    i = db_src.index("def scan_apps_directory(")
    scan = db_src[i:db_src.rindex("return registered", i)]
    assert "refresh_managed" in scan  # intentional reset, never boot default
    assert "def reset_apps_to_manifest_defaults" in db_src
    assert "self.register_app(manifest" in scan  # discovery of new dirs stays


def test_startup_scan_preserves_operator_flags_and_reset_restores_defaults() -> None:
    """FIXED (#492): disable/tighten/rename survives a rescan; reset reverts."""
    from apps_service.database import AppRegistry

    manifest = (
        "MANIFEST = {\n"
        "    'app_id': 'probe_flags',\n"
        "    'name': 'Probe Flags',\n"
        "    'description': 'flag durability probe',\n"
        "    'version': '1.0.0',\n"
        "    'author': 'test',\n"
        "    'icon': 'P',\n"
        "    'parameters': [],\n"
        "    'outputs': [],\n"
        "}\n"
    )
    with tempfile.TemporaryDirectory() as tmp:
        services, _agent_id = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            apps_dir = Path(tmp) / "apps"
            app_dir = apps_dir / "probe_flags"
            app_dir.mkdir(parents=True)
            (app_dir / "manifest.py").write_text(manifest, encoding="utf-8")

            registry = AppRegistry(svc=services["svc"])
            registry.scan_apps_directory(str(apps_dir))
            row = registry.get_app("probe_flags")
            assert row is not None and row.is_available is True

            # Operator intent via the PUT-equivalent writer.
            registry.update_app(
                "probe_flags", name="Custom Name", description="custom desc",
                icon="Q", is_available=False,
                requires_confirmation=True, timeout_seconds=999,
            )
            # A reboot (startup scan) must not revert any of it.
            registry.scan_apps_directory(str(apps_dir))
            kept = registry.get_app("probe_flags")
            assert kept.name == "Custom Name"
            assert kept.description == "custom desc"
            assert kept.icon == "Q"
            assert kept.is_available is False
            assert kept.requires_confirmation is True
            assert kept.timeout_seconds == 999

            # The intentional reset restores manifest defaults wholesale.
            registry.reset_apps_to_manifest_defaults(str(apps_dir))
            reset = registry.get_app("probe_flags")
            assert reset.name == "Probe Flags"
            assert reset.is_available is True
            assert reset.requires_confirmation is False
            assert reset.timeout_seconds == 30
        finally:
            stop_services(services)


def test_deleted_app_vanishes_with_no_cause_then_revives_on_rescan_known_baseline() -> None:
    """KNOWN BASELINE (#492): a direct registry delete writes no cause row
    (the route does) and the boot scan re-registers a present directory."""
    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            past = services["past_actions_svc"]
            registry = services["app_registry"]
            install_app(services, aid, "list_directory")

            # Prime one observation so its own record is not counted as a cause.
            dispatch(services, aid, {"command": "context"})
            before = past.count_actions(aid)

            assert registry.unregister_app("list_directory") is True
            assert past.count_actions(aid) == before  # no cause row for the flip

            opened = dispatch(services, aid, {
                "command": "open_app", "app_id": "list_directory",
            })
            assert "not found" in json.dumps(opened[0]["data"])
            world = _context_content(dispatch(services, aid, {"command": "context"}))
            listed = '{"command": "open", "app_id": "list_directory"}'
            assert listed not in world  # affordance gone

            registry.scan_apps_directory(str(ROOT / "apps"))
            revived = registry.get_app("list_directory")
            assert revived is not None and revived.is_available is True
            world = _context_content(dispatch(services, aid, {"command": "context"}))
            assert listed in world  # silently back
        finally:
            stop_services(services)


def test_simulator_has_no_registry_mutation_command_known_baseline() -> None:
    """KNOWN BASELINE (#492): apps is read-only; no replayable registry edit."""
    sim_src = (Path(ROOT) / "sim_agent_service" / "simulator.py").read_text(encoding="utf-8")
    # The command catalog moved to the shared helper (#280); read it from there.
    from core.agent.command_input import help_catalog

    apps_entry = help_catalog()["apps"]
    assert '"command": "apps"' in apps_entry["usage"]  # no mutation arguments
    for token in ("unregister_app", "delete_app", "update_app("):
        assert token not in apps_entry["usage"], token
    assert '"apps": _command_apps' in sim_src
    assert "list_available_apps()" in inspect.getsource(
        simulator._SimulationCommands._command_apps
    )

    with tempfile.TemporaryDirectory() as tmp:
        services, aid = make_services(Path(tmp))
        try:
            services["alarm_scheduler"].stop()
            observed = dispatch(services, aid, {
                "command": "apps", "op": "delete", "app_id": "list_directory",
            })
            assert len([r for r in observed if r.get("command") == "apps"]) == 1
            assert services["app_registry"].get_app("list_directory") is not None
        finally:
            stop_services(services)

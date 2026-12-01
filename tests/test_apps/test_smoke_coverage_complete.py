"""One smoke per app, enforced (agent.md binding testing rules).

agent.md rule 2: "Essential tests only. One smoke per app (manifest valid +
one real execute through the simulator path)". A new app directory under
``apps/`` without a ``tests/test_apps/test_<app_id>_smoke.py`` companion is a
coverage gap; a smoke file missing its manifest check or its
open -> execute -> observe -> close protocol loop is a contract gap. This
meta-test observes the filesystem (no wording snapshots) and pins the
invariant so the gap cannot reappear silently. No source edits.
"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
APPS_DIR = ROOT / "apps"
SMOKE_DIR = ROOT / "tests" / "test_apps"


def _app_ids() -> list[str]:
    return sorted(
        p.name
        for p in APPS_DIR.iterdir()
        if p.is_dir()
        and p.name != "_lib"
        and not p.name.startswith(".")
        and (p / "manifest.py").exists()
        and (p / "handler.py").exists()
    )


def test_every_app_has_one_smoke() -> None:
    apps = _app_ids()
    assert apps, "no apps discovered under apps/"
    missing = [
        app_id
        for app_id in apps
        if not (SMOKE_DIR / f"test_{app_id}_smoke.py").exists()
    ]
    assert not missing, f"apps missing tests/test_apps smoke files: {missing}"
    extra = sorted(
        p.name[len("test_") : -len("_smoke.py")]
        for p in SMOKE_DIR.glob("test_*_smoke.py")
        if p.name[len("test_") : -len("_smoke.py")] not in apps
        and p.name != "test_smoke_coverage_complete.py"
    )
    assert not extra, f"smoke files without a matching app: {extra}"


def test_every_smoke_is_manifest_check_plus_protocol_loop() -> None:
    weak = []
    for app_id in _app_ids():
        smoke = (SMOKE_DIR / f"test_{app_id}_smoke.py").read_text(encoding="utf-8")
        has_manifest = "test_manifest_valid" in smoke
        has_open = '"command": "open"' in smoke or "'command': 'open'" in smoke
        has_execute = '"command": "execute"' in smoke or "'command': 'execute'" in smoke
        has_close = '"command": "close"' in smoke or "'command': 'close'" in smoke
        if not (has_manifest and has_open and has_execute and has_close):
            weak.append(app_id)
    assert not weak, f"smoke files lacking manifest check or full loop: {weak}"

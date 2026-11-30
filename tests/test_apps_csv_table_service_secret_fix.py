"""Regression: csv_table denies service-owned files before reading (#338).

`resolve_fs_path()` only enforces containment, and the workspace root contains
`data/cognithor.db` (the live JWT signing-key store). A NUL-delimited,
headerless preview used to split those bytes into cells and return the secret.
The app now applies the #182 service-path deny-list after resolution and
before `open()`.

Temp roots and a sentinel file only; no live secrets, no network.
"""

from __future__ import annotations

from pathlib import Path

from apps.csv_table.handler import execute_csv_table

SECRET = "JWT_SIGNING_SENTINEL_338"


def _cfg(root: Path) -> dict:
    return {"fs_allow_roots": [str(root)]}


def test_service_db_named_file_is_denied_before_read(tmp_path: Path) -> None:
    db = tmp_path / "cognithor.db"
    db.write_text(f"secret_key={SECRET}\n", encoding="utf-8")

    result = execute_csv_table(
        str(db),
        delimiter="\x00",
        has_header=False,
        head=100,
        max_chars=40000,
        max_scan_rows=50000,
        app_config=_cfg(tmp_path),
    )

    assert result["success"] is False
    assert "Service configuration paths are not accessible" in result["error"]
    assert SECRET not in repr(result)
    assert not result.get("rows")


def test_symlink_alias_to_service_db_is_denied(tmp_path: Path) -> None:
    db = tmp_path / "cognithor.db"
    db.write_text(f"secret_key={SECRET}\n", encoding="utf-8")
    alias = tmp_path / "innocent.csv"
    alias.symlink_to(db)

    result = execute_csv_table(alias, app_config=_cfg(tmp_path))

    assert result["success"] is False
    assert "Service configuration paths are not accessible" in result["error"]
    assert SECRET not in repr(result)


def test_service_config_and_key_material_denied(tmp_path: Path) -> None:
    for name in ("endpoint_config.json", ".env", "signing.pem"):
        target = tmp_path / name
        target.write_text(SECRET + "\n", encoding="utf-8")
        result = execute_csv_table(target, app_config=_cfg(tmp_path))
        assert result["success"] is False, name
        assert "Service configuration paths are not accessible" in result["error"], name


def test_ordinary_workspace_csv_still_previews(tmp_path: Path) -> None:
    csv_path = tmp_path / "people.csv"
    csv_path.write_text("name,role\nalice,dev\nbob,qa\n", encoding="utf-8")

    result = execute_csv_table(csv_path, app_config=_cfg(tmp_path))

    assert result["success"] is True, result
    assert result["columns"] == ["name", "role"]
    assert ["alice", "dev"] in result["rows"]

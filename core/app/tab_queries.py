"""SQLite reads for open tabs."""

from __future__ import annotations

from secure_db_service import SecureDbService


def list_tab_rows(svc: SecureDbService, agent_id: str):
    return svc.query(
        "SELECT * FROM agent_open_apps WHERE agent_id = ? ORDER BY opened_at",
        (agent_id,),
    )


def list_batch_tab_rows(svc: SecureDbService, agent_ids: list[str]):
    if not agent_ids:
        return []
    placeholders = ",".join("?" for _ in agent_ids)
    return svc.query(
        f"SELECT * FROM agent_open_apps WHERE agent_id IN ({placeholders}) ORDER BY opened_at",
        agent_ids,
    )


def get_tab_row(svc: SecureDbService, tab_id: str, agent_id: str | None):
    if agent_id is None:
        return svc.query_one("SELECT * FROM agent_open_apps WHERE id = ?", (tab_id,))
    return svc.query_one(
        "SELECT * FROM agent_open_apps WHERE id = ? AND agent_id = ?",
        (tab_id, agent_id),
    )


def find_tab_row(
    svc: SecureDbService, agent_id: str, app_id: str, tab_label: str | None,
    *, identity_only: bool = False,
):
    # App-emitted updates have always matched labels by strict equality.
    # Avoid binding containers or letting SQLite coerce a number into a label.
    if identity_only and tab_label is not None and not isinstance(tab_label, str):
        return None
    columns = "id, app_id, tab_label" if identity_only else "*"
    return svc.query_one(
        f"""SELECT {columns} FROM agent_open_apps
         WHERE agent_id = ? AND app_id = ?
           AND (tab_label = ? OR (tab_label IS NULL AND ? IS NULL))
         ORDER BY opened_at, rowid LIMIT 1""",
        (agent_id, app_id, tab_label, tab_label),
    )

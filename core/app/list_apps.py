from __future__ import annotations

from typing import Optional

from apps_service import AppRegistry, AgentAppManager

from core.app.app_manager import AppHandler

# The __list_apps__ tab is always present and its interface is rebuilt into
# context every turn, so every token here is paid repeatedly (issue #045).
# Keep it to one compact line per app with a short description budget.
_DESC_MAX = 80
# Issue #200: the count of app lines was unbounded and this tab is exempt from
# the global context budget (persistent + `__`-prefixed), so with a large
# install it was the single largest block in every rebuilt context. Render a
# bounded head plus one "more" marker; execute() still exposes the full list.
_CATALOG_MAX_APPS = 24


class ListAppsHandler(AppHandler):
    def __init__(self, app_registry: AppRegistry, agent_app_mgr: AgentAppManager):
        self._app_registry = app_registry
        self._agent_app_mgr = agent_app_mgr

    def generate_interface(
        self,
        params: dict,
        tab_label: Optional[str] = None,
    ) -> str:
        agent_id = params.get("agent_id", "")
        # Issue #462: only app ids are ever read — skip the full config
        # column (SELECT app_id, no record decoding) on this per-turn tab.
        installed = self._agent_app_mgr.list_enabled_agent_app_ids(agent_id) if agent_id else []
        if not installed:
            return ""
        label = f" ({tab_label})" if tab_label else ""
        # Single concise header; keep the command forms parseable/observable.
        lines = [
            f"[Available Apps]{label} open: {{open_app:\"<id>\"}}; "
            f"batch: [{{open_app:\"<id>\"}}, {{close_tab:\"<id>\"}}]"
        ]
        shown = 0
        total = 0
        for app_id in installed:
            # NOTE (#462 follow-up, deliberately not done): get_app() stays
            # outside the shown-guard — the "+N more" marker counts
            # registry-known apps, which needs the lookup for every id.
            # The cached registry read is cheap; the removed cost is the
            # per-turn SELECT * + config decode, which the ids query fixes.
            app = self._app_registry.get_app(app_id)
            if app is None:
                continue
            total += 1
            if shown >= _CATALOG_MAX_APPS:
                continue
            name = " ".join(str(app.name or "").split())
            desc = " ".join(str(app.description or "").split())
            if len(desc) > _DESC_MAX:
                desc = desc[: _DESC_MAX - 1].rstrip() + "\u2026"
            detail = f" - {name}" if name else ""
            if desc:
                detail += f": {desc}"
            # One line per app; the inline command stays observable to humans
            # and parseable by the brace parser, no repeated blank lines/template.
            lines.append(f'  {{open_app:"{app.app_id}"}}{detail}')
            shown += 1
        if total > shown:
            lines.append(
                f'  (+{total - shown} more — execute __list_apps__ for the full catalog)'
            )

        return "\n".join(lines)

    def execute(self, params: dict) -> dict:
        agent_id = params.get("agent_id", "")
        installed = self._agent_app_mgr.list_enabled_agent_app_ids(agent_id) if agent_id else []
        return {
            "success": True,
            "type": "system_list_apps",
            "app_count": len(installed),
            # Issue #200: the tab shows only a bounded head; the full catalog
            # stays observable on demand via execute (human or agent).
            "apps": list(installed),
        }

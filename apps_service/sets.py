"""App sets: groups of apps that go onto an agent together.

A set only ever adds. Apps an agent already has keep their settings, also when
they are switched off.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

from .database import AgentAppManager, AppRegistry

# What nearly every task needs. An agent reads these first, so they stay in
# sight when it has more apps than its list shows.
BASIC_APPS = (
    "read_from_file", "write_to_file", "edit_file", "list_directory", "file_search",
    "code_grep", "terminal", "web_search", "fetch_url", "memory_search",
)


@dataclass(frozen=True)
class AppSet:
    id: str
    name: str
    description: str
    app_ids: tuple[str, ...]


APP_SETS = (
    AppSet(
        "everyday", "Everyday",
        "Files, the web, sums and reminders. No terminal.",
        ("read_from_file", "write_to_file", "edit_file", "list_directory", "file_search",
         "web_search", "fetch_url", "memory_search", "pdf_reader", "python_sandbox", "reminder"),
    ),
    AppSet(
        "coding", "Coding",
        "Read, change and check a project, with Git and a terminal.",
        ("read_from_file", "write_to_file", "edit_file", "list_directory", "file_search",
         "code_grep", "terminal", "git", "repo_map", "code_outline", "code_scan", "text_diff",
         "patch_apply", "test_selector", "diagnose"),
    ),
    AppSet(
        "research", "Research",
        "Search, read and weigh sources, then write an answer that cites them.",
        ("read_from_file", "write_to_file", "web_search", "fetch_url", "html_to_text",
         "pdf_reader", "memory_search", "research_loop", "search_pool", "source_rank",
         "evidence_synth", "answer"),
    ),
)


def get_app_set(set_id: str) -> AppSet | None:
    return next((s for s in APP_SETS if s.id == set_id), None)


def basics_first(app_ids: Iterable[str]) -> list[str]:
    """The same ids, the basic apps in front and the rest in the order given."""
    place = {app_id: n for n, app_id in enumerate(BASIC_APPS)}
    return sorted(app_ids, key=lambda app_id: place.get(app_id, len(place)))


def install_app_set(
    app_set: AppSet, agent_id: str, registry: AppRegistry, manager: AgentAppManager,
) -> dict[str, list[str]]:
    """Add the apps of a set that the agent lacks, and say what became of each."""
    result: dict[str, list[str]] = {"installed": [], "already_installed": [], "unavailable": []}
    for app_id in app_set.app_ids:
        app = registry.get_app(app_id)
        if manager.get_agent_app(agent_id, app_id) is not None:
            result["already_installed"].append(app_id)
        elif app is None or not app.is_available:
            result["unavailable"].append(app_id)
        elif manager.install_app(agent_id, app_id) is None:
            result["already_installed"].append(app_id)
        else:
            result["installed"].append(app_id)
    return result

"""App groups: apps of one kind, shown to an agent and to people as one entry.

A group changes how apps are listed and nothing else. Each app keeps its id,
its settings and its tabs, and is opened and executed under its own name. What
an app takes is shown when it is opened, so a few words are enough in the list.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable


@dataclass(frozen=True)
class AppGroup:
    id: str
    name: str
    description: str
    # App id -> what it is for, in a few words.
    apps: dict[str, str]


APP_GROUPS = (
    AppGroup("code_reading", "Code reading", "Find your way in a project before you change it.", {
        "repo_map": "overview of a repository",
        "code_outline": "symbols and imports of source files",
        "toolchain_probe": "how the project is built, tested and checked",
        "change_impact": "what a change to a symbol would touch",
        "call_site_audit": "calls that a new function signature would break",
        "api_diff": "breaking changes in the public API",
    }),
    AppGroup("code_changing", "Code changing", "Plan, write and describe a change.", {
        "edit_plan": "ordered steps for an edit",
        "patch_sketch": "draft of a fix from a diagnosis",
        "patch_apply": "apply a reviewed diff to files",
        "text_diff": "compare two texts or files",
        "test_scaffold": "skeleton of tests for given symbols",
        "change_brief": "review summary of a diff with its risks",
        "commit_message": "commit message from a diff",
    }),
    AppGroup("code_checking", "Code checking", "Check a change and find out why something fails.", {
        "code_scan": "lint, security, secrets, complexity, clones, dead code, imports, dependencies",
        "code_gate": "checks on asserts, errors, diffs and scope, and a ranked list of fixes",
        "diagnose": "explain a failure, its likely causes and the commit to blame",
        "test_selector": "tests that belong to changed files",
        "test_coverage_map": "public symbols without a test",
        "flaky_detector": "tests that fail only sometimes",
        "regression_proof": "test results before and after a change",
    }),
    AppGroup("searching", "Searching", "Steer a search over several rounds.", {
        "research_loop": "what to search or fetch next, and when to stop",
        "search_pool": "collect and merge results of several searches",
        "query_reformer": "better words for a search that found nothing",
    }),
    AppGroup("sources", "Sources", "Weigh what a search found.", {
        "source_rank": "order by authority and freshness",
        "relevance_score": "order by how well they fit the goal",
        "source_dedup": "drop texts that say the same",
        "source_compare": "two documents side by side",
        "source_appraisal": "bias and conflicts of interest",
        "source_diversity": "are they varied enough",
        "provenance_check": "do they all copy one origin",
    }),
    AppGroup("claims", "Claims", "Make sure a statement holds.", {
        "evidence_synth": "collect evidence, check quotes, number the citations",
        "claim_audit": "stability, counter-evidence, conflicting values, recomputed numbers",
        "generality_audit": "does a claim say more than its evidence",
        "temporal_audit": "is a claim still true today",
        "field_extract": "named fields out of a text",
    }),
    AppGroup("run_planning", "Run planning", "Prepare a run of several steps.", {
        "plan_validate": "form, order and parallel steps of a plan",
        "plan_rehearsal": "are all inputs bound, dry run, what is permitted",
        "launch_decision": "go or no-go",
        "run_compose": "routes, branches, repeats and steps for a goal",
        "recipe_book": "save and load recipes of several apps",
    }),
    AppGroup("run_watching", "Run watching", "Keep a long run on course.", {
        "run_control": "trace, budget, checkpoints, resume, undo",
        "run_diagnose": "drift from the plan, causes, a new plan, a report",
        "stage_digest": "digest of all open tabs",
        "context_audit": "which tabs to close",
        "handoff_card": "keep named values for other apps",
    }),
    AppGroup("tables", "Tables", "Work with rows and databases.", {
        "csv_table": "view and filter a CSV file",
        "data_join": "join, unite or dedupe sets of rows",
        "data_profile": "types, gaps and ranges of columns",
        "sqlite_query": "SQL on a local SQLite file",
    }),
    AppGroup("documents", "Documents", "Read what is not plain text.", {
        "pdf_reader": "text of PDF pages",
        "html_to_text": "text and links of an HTML page",
        "image_describe": "format, size and metadata of an image",
        "feed_reader": "new items of an RSS or Atom feed",
    }),
    AppGroup("agent_messages", "Agent messages", "Talk to other agents.", {
        "agent_chat": "short messages, answered while both are at work",
        "agent_mail": "tasks with a subject, a thread and a receipt",
    }),
    AppGroup("timing", "Timing", "Do something later, or when something changes.", {
        "reminder": "one reminder, in plain words such as 'in: 10m'",
        "cron_job": "a task that repeats",
        "file_watch": "what changed in a file or folder",
        "notify": "send a result to a webhook",
    }),
)

_GROUP_OF = {app_id: group for group in APP_GROUPS for app_id in group.apps}


def group_apps(app_ids: Iterable[str]) -> list[tuple[AppGroup | None, list[str]]]:
    """The entries of a list: single apps, and groups at the place of their first app.

    A group with one app in the list would only hide what that app does, so
    that app stays on its own.
    """
    ids = list(app_ids)
    members: dict[str, list[str]] = {}
    for app_id in ids:
        if group := _GROUP_OF.get(app_id):
            members.setdefault(group.id, []).append(app_id)
    entries: list[tuple[AppGroup | None, list[str]]] = []
    for app_id in ids:
        group = _GROUP_OF.get(app_id)
        if group is None or len(members[group.id]) < 2:
            entries.append((None, [app_id]))
        elif members[group.id][0] == app_id:
            entries.append((group, members[group.id]))
    return entries

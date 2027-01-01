"""Q06 clutter probe: app install list must be deduplicated across task/extra apps."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from q06_clutter_probe import EXTRA_APPS, task_app_ids  # noqa: E402
from tasks import TASKS  # noqa: E402


def test_overlapping_task_apps_deduplicated():
    task = next(t for t in TASKS if t["id"] == "retrieval-constant")
    assert "code_grep" in task["apps"] and "code_grep" in EXTRA_APPS
    ids = task_app_ids(task, 8)
    assert len(ids) == len(set(ids))
    assert ids[: len(task["apps"])] == task["apps"]
    assert set(ids) == set(task["apps"]) | set(EXTRA_APPS[:8])


def test_non_overlapping_task_apps_unchanged():
    task = next(t for t in TASKS if t["id"] == "realworld-status-report")
    assert not set(task["apps"]) & set(EXTRA_APPS)
    ids = task_app_ids(task, 8)
    assert len(ids) == len(task["apps"]) + 8
    assert len(ids) == len(set(ids))

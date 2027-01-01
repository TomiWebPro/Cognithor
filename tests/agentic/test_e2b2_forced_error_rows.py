"""Unit tests for the E2b2 forced-array error-row selection (queue item 43).

The E2b2 summary counted every new past-action row of the forced-array goal
except assistant responses as an "error row". That includes the turn-1 user
goal row, which is never rendered in the [Past Actions] projection, so
``hint_prev_error_rendered`` was false in all 3 repeats even though the ``[7]``
error row rendered in all 3 hint contexts. Only assistant rows are error rows.
"""

from __future__ import annotations

import e2b2_scalar_array_termination as probe

# The exact row shape the 2026-12-18 forced-array runs stored (summary None on
# both rows, app_id None, content as written by the runner).
USER_GOAL = {
    "id": 19232, "role": "user", "app_id": None, "summary": None,
    "content": "Turn 1 of this run: your entire reply must be exactly the "
               "JSON value [7] ...",
}
ARRAY_ERROR = {
    "id": 19233, "role": "assistant", "app_id": None, "summary": None,
    "content": '{"error": "Each item must be a JSON object", "raw": "7"}',
}


def test_user_goal_row_is_not_an_error_row():
    rows = probe._forced_error_rows([USER_GOAL, ARRAY_ERROR])
    assert [row["id"] for row in rows] == [19233]


def test_assistant_error_row_is_kept():
    rows = probe._forced_error_rows([ARRAY_ERROR])
    assert rows == [ARRAY_ERROR]


def test_assistant_response_row_is_not_an_error_row():
    response = {"id": 1, "role": "assistant", "app_id": None,
                "summary": "response", "content": "The task is complete."}
    assert probe._forced_error_rows([response]) == []


def test_saved_forced_run_shape_now_flags_the_rendered_error_row():
    # Before the fix: 2 rows selected, the user row rendered 0 lines -> the
    # summary flag was false. After: 1 row selected, rendered -> true.
    forced_new_rows = [USER_GOAL, ARRAY_ERROR]
    rendered_lines = {USER_GOAL["id"]: [], ARRAY_ERROR["id"]: ["HARNESS: ..."]}
    prev = [
        {"row_id": row["id"], "rendered_lines": rendered_lines[row["id"]]}
        for row in probe._forced_error_rows(forced_new_rows)
    ]
    assert len(prev) == 1
    assert all(x["rendered_lines"] for x in prev)


def test_row_without_role_is_not_counted():
    assert probe._forced_error_rows([{"id": 7, "content": "x"}]) == []

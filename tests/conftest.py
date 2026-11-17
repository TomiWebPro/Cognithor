"""Pytest collection config for tests/.

test_key_manager.py and test_secure_db.py are script-style machine
validators (print PASS/FAIL and sys.exit() at module level) — pytest
cannot collect them. They are excluded here and meant to be run directly:
    PYTHONPATH=. python tests/test_key_manager.py
    PYTHONPATH=. python tests/test_secure_db.py
"""

collect_ignore = ["test_key_manager.py", "test_secure_db.py"]
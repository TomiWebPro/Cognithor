"""Trust boundary for auto-discovered app source (issue #288).

The extension directory is scanned and every ``handler.py`` / ``manifest.py``
is imported with ``exec_module`` inside the service process.  Issue #288 showed
that the filesystem jail's default root (the process CWD) also contains that
source tree, so a file-writing app could plant ``apps/<id>/handler.py`` and get
arbitrary module-level code executed on the next scan.

Two independent controls close that path:

* the shared service-source deny-list in ``apps/_lib/path_guard.py`` stops the
  writing apps from touching ``apps/**`` at all;
* this module is the import-boundary check: a discovered directory/file must be
  a real (non-symlinked) object that resolves inside the scanned apps root and
  the source must resolve inside its own app directory.  A planted or
  symlink-redirected source is refused with an observable log line instead of
  being executed.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Optional


def source_file_import_error(
    apps_root: Path | str,
    app_dir: Path | str,
    file_name: str,
) -> Optional[str]:
    """Return why ``app_dir/file_name`` must not be imported, else ``None``."""
    try:
        root = Path(os.path.realpath(apps_root))
        raw_dir = Path(app_dir)
        if raw_dir.is_symlink():
            return "app directory is a symlink"
        real_dir = Path(os.path.realpath(raw_dir))
        if real_dir == root or not real_dir.is_relative_to(root):
            return "app directory resolves outside the apps root"

        source = raw_dir / file_name
        if source.is_symlink():
            return "source file is a symlink"
        real_source = Path(os.path.realpath(source))
        if not real_source.is_relative_to(real_dir):
            return "source file resolves outside its app directory"
        if not real_source.is_file():
            return "source file is not a regular file"
    except OSError as exc:
        return f"unreadable source path: {exc}"
    return None

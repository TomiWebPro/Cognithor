"""Server CLI — startup, detection, recovery.

Refactored from api_service/main.py CLI portions.
Handles argument parsing, database detection, and uvicorn launch.
create_app() stays in api_service/main.py for module-level app export.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from typing import Optional

from rich.text import Text
from rich.panel import Panel
from rich import box as rich_box

from cli_service.display import (
    console,
    print_banner,
    print_success,
    print_error,
    print_warning,
    print_info,
    print_status_panel,
    print_empty,
)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

DB_PATH = (Path(os.environ.get("COGNITHOR_DATA_DIR")
                 or PROJECT_ROOT / "data").expanduser().resolve()
           / "cognithor.db")


def _cipher_driver_available() -> bool:
    """Shared driver probe (issue #475): whatever `secure_db_service`
    accepts (`pysqlcipher3` or `sqlcipher3`) counts — the two surfaces must
    not drift apart again."""
    try:
        from secure_db_service.service import _import_cipher_driver
    except ImportError:
        return False
    return _import_cipher_driver() is not None


CIPHER_AVAILABLE = _cipher_driver_available()


def _check_config_encryption(row) -> Optional[bool]:
    if row is not None and isinstance(row["value"], str):
        val = row["value"].strip().lower()
        if val in ("true", "false"):
            return val == "true"
    return None


def detect_db_encryption() -> bool:
    """Authenticate and read the existing database before choosing its mode."""
    import sqlite3
    from contextlib import closing

    from secure_db_service.key_manager import DEFAULT_KEY_ENV_VAR, resolve_key
    from secure_db_service.service import _import_cipher_driver, _sql_escape

    try:
        size = DB_PATH.stat().st_size
    except FileNotFoundError:
        # A dangling symlink is an existing, inaccessible database path.
        if DB_PATH.is_symlink():
            raise RuntimeError(f"Database link target is missing: {DB_PATH}")
        return CIPHER_AVAILABLE or bool(os.environ.get(DEFAULT_KEY_ENV_VAR))
    if not size:
        raise RuntimeError(f"Database file is empty: {DB_PATH}")

    uri = DB_PATH.resolve().as_uri() + "?mode=ro"

    def probe(driver, key=None):
        with closing(driver.connect(uri, uri=True)) as conn:
            conn.row_factory = driver.Row
            if key is not None:
                if not conn.execute("PRAGMA cipher_version").fetchone():
                    raise RuntimeError("The installed database driver does not provide SQLCipher.")
                conn.execute(f"PRAGMA key = '{_sql_escape(key)}'")
            # SELECT 1 never reads a database page and can succeed with a wrong key.
            conn.execute("SELECT name FROM sqlite_master LIMIT 1").fetchone()
            try:
                row = conn.execute(
                    "SELECT value FROM api_config WHERE key = 'database_encryption_enabled'"
                ).fetchone()
            except driver.OperationalError as exc:
                if "no such table: api_config" not in str(exc):
                    raise
                row = None
            return _check_config_encryption(row)

    actual = False
    try:
        flag = probe(sqlite3)
    except sqlite3.DatabaseError:
        cipher = _import_cipher_driver()
        if cipher is None:
            raise RuntimeError(f"Cannot read {DB_PATH} as SQLite. A SQLCipher driver may be required.") from None
        key = resolve_key(use_encryption=True)
        if not key:
            raise RuntimeError(f"Cannot read {DB_PATH} as SQLite. Configure the SQLCipher key.") from None
        try:
            flag = probe(cipher, key)
            actual = True
        except cipher.DatabaseError as exc:
            raise RuntimeError(f"Cannot open {DB_PATH}. Check the SQLCipher key and database integrity.") from exc

    if flag is not None and flag != actual:
        print_warning(
            f"{DB_PATH}: database_encryption_enabled={str(flag).lower()} contradicts "
            f"the database format. Trusting the on-disk format."
        )
    return actual


def _recovery_prompt(degraded_services: list[tuple[str, str]]) -> None:
    lines = []
    for name, reason in degraded_services:
        lines.append(f"[bold]{name}[/bold]")
        lines.append(f"  {reason}")
    lines.append("")
    lines.append("Recovery options:")
    lines.append("  [R] Remove corrupted files and recreate fresh databases")
    lines.append("  [I] Ignore and continue in degraded mode")
    lines.append("  [E] Exit")

    console.print(Panel(
        Text.from_markup("\n".join(lines)),
        title="[bold red]Database Degraded — Recovery Required[/bold red]",
        box=rich_box.HEAVY,
        border_style="red",
        padding=(1, 2),
    ))

    if not sys.stdin.isatty():
        print_info("No interactive terminal. Continuing in degraded mode.")
        return

    while True:
        try:
            choice = input("  Choice (R/I/E): ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            print_warning("Continuing in degraded mode.")
            return
        if choice == "r":
            for f in list(DB_PATH.parent.glob("cognithor*")):
                p = Path(f)
                print_info(f"Removing {p}...")
                p.unlink()
            print_success("Corrupted files removed. Restart to recreate them.")
            sys.exit(0)
        elif choice == "i":
            print_warning("Continuing in degraded mode.")
            return
        elif choice == "e":
            print_info("Exiting.")
            sys.exit(0)
        console.print(Text("Invalid choice. Enter R, I, or E.", style="red"))


def resolve_bind(config_host: str, config_port, cli_host: str | None = None,
                 cli_port: int | None = None) -> tuple[str, int]:
    """Effective (host, port) for this run: CLI flags win over stored config.

    A second instance on the same box dies with ``address already in use``
    unless the port can be overridden for one run; the TUI can change the
    stored value but the headless entry point had no per-run override.
    """
    host = (cli_host or "").strip() or str(config_host or "0.0.0.0")
    port = cli_port if cli_port is not None else int(config_port or 4464)
    if not 1 <= port <= 65535:
        raise ValueError(f"port must be 1-65535, got {port}")
    return host, port


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="Cognithor",
        description="Cognithor Backend - API Server or Interactive CLI",
    )
    parser.add_argument(
        "-i", "--interactive", "--cli",
        action="store_true",
        help="Launch interactive menu-driven CLI",
    )
    parser.add_argument(
        "--no-encrypt",
        action="store_true",
        help="Force plain-text SQLite (no SQLCipher encryption)",
    )
    parser.add_argument(
        "--encrypt",
        action="store_true",
        help="Force encrypted SQLite (requires a SQLCipher driver)",
    )
    parser.add_argument(
        "-s", "--simulate",
        action="store_true",
        help="Launch agent simulation CLI (test context coherence)",
    )
    parser.add_argument(
        "--doctor",
        action="store_true",
        help="Run read-only environment/deployment checks and exit",
    )
    parser.add_argument(
        "--init",
        action="store_true",
        help="Initialise data directories and databases (same as "
             "`python -m cli_service.onboarding init`) and exit",
    )
    parser.add_argument(
        "--version",
        action="store_true",
        help="Print the Cognithor version and exit",
    )
    parser.add_argument(
        "--host",
        default=None,
        help="Override the API bind host for this run (the DB api_host is the default)",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=None,
        help="Override the API bind port for this run (the DB api_port is the default)",
    )

    args = parser.parse_args()

    if args.version:
        from cli_service.doctor import package_version
        print(package_version())
        return

    if args.doctor:
        from cli_service.doctor import cmd_doctor
        if args.no_encrypt:
            use_encryption = False
        elif args.encrypt:
            use_encryption = True
        else:
            try:
                use_encryption = detect_db_encryption()
            except Exception:  # noqa: BLE001 - the doctor reports the error itself
                use_encryption = None
        sys.exit(cmd_doctor(use_encryption=use_encryption))

    if args.simulate:
        from sim_agent_service import simulation_main
        simulation_main()
        return

    if args.encrypt and args.no_encrypt:
        print_error("Cannot specify both --encrypt and --no-encrypt.")
        sys.exit(1)

    if args.init:
        # One entry point for install + init + doctor + serve: the docs used to
        # send newcomers to `python -m cli_service.onboarding init` while
        # `cognithor --doctor` already lived here (Q24/Q27).
        from cli_service.onboarding import cmd_init

        if args.no_encrypt:
            use_encryption = False
        elif args.encrypt:
            use_encryption = True
        else:
            use_encryption = detect_db_encryption()
        cmd_init(use_encryption, verbose=True)
        return

    if args.interactive:
        from cli_service.interactive import interactive_main

        if not interactive_main():
            return

    if args.no_encrypt:
        use_encryption = False
    elif args.encrypt:
        use_encryption = True
    else:
        use_encryption = detect_db_encryption()

    if use_encryption and not CIPHER_AVAILABLE:
        # Issue #475: fail closed. Silently serving plaintext after the
        # operator explicitly asked for encryption is the exact downgrade
        # #219 removed from the service layer.
        print_error(
            "Encryption requested but no SQLCipher driver is installed "
            "(neither pysqlcipher3 nor sqlcipher3). Refusing to fall back "
            "to plain-text SQLite."
        )
        sys.exit(2)

    print_banner(subtitle=f"API Server ({'encrypted' if use_encryption else 'plain-text'} DB)")

    from api_service.database import ApiConfigManager

    config_mgr = ApiConfigManager(use_encryption=use_encryption, key_name="db_key")

    degraded = []
    if config_mgr._svc.is_degraded():
        degraded.append(("ApiConfig", config_mgr._svc.degraded_reason))
    if degraded:
        _recovery_prompt(degraded)

    config = config_mgr.get_all_config()
    try:
        host, port = resolve_bind(config.get("api_host", "0.0.0.0"),
                                  config.get("api_port", "4464"),
                                  args.host, args.port)
    except ValueError as exc:
        print_error(str(exc))
        sys.exit(2)

    print_empty()
    print_status_panel([
        ("Status", "Starting server"),
        ("Host", host),
        ("Port", str(port)),
        ("Database", str(DB_PATH)),
        ("Encryption", "ENCRYPTED" if use_encryption else "plain-text"),
    ])
    print_empty()

    from api_service.main import create_app
    _app = create_app(use_encryption=use_encryption)

    import uvicorn
    uvicorn.run(
        _app,
        host=host,
        port=port,
    )


if __name__ == "__main__":
    main()

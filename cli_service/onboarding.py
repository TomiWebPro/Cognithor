#!/usr/bin/env python3
"""Cognithor onboarding — initialise all three services.

Usage (standalone):
    python -m cli_service.onboarding init          # create DBs, tables, seed data
    python -m cli_service.onboarding init --no-encrypt
    python -m cli_service.onboarding clear         # remove all DB files
    python -m cli_service.onboarding reset         # clear + init
    python -m cli_service.onboarding reset --no-encrypt
    python -m cli_service.onboarding status        # show what exists

Importable:
    from cli_service.onboarding import cmd_init, cmd_clear, cmd_status
"""

from __future__ import annotations

import argparse
import os
import shutil
import sys
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parent.parent

sys.path.insert(0, str(PROJECT_ROOT))

DATA_DIR = Path(os.environ.get("COGNITHOR_DATA_DIR")
                or PROJECT_ROOT / "data").expanduser().resolve()

DB_FILES: list[Path] = [
    DATA_DIR / "cognithor.db",
    DATA_DIR / "cognithor_logs.db",
]


DEFAULT_ADMIN_USER = "admin"


def _log(msg: str) -> None:
    print(f"  [{msg}]")


def _key_status_line(use_encryption: bool, svc_key: str | None) -> None:
    """One accurate line about the at-rest key - never claims keyring storage."""
    if not use_encryption:
        _log("plain-text mode - no keyring key needed")
    elif svc_key:
        _log("SecureDbService key ready")
    else:
        _log("no SecureDbService key (set COGNITHOR_DB_KEY or unlock the keyring)")


def _resolve_init_key(use_encryption: bool) -> str | None:
    """Resolve/store the at-rest key only when encryption is actually used."""
    if not use_encryption:
        return None
    from secure_db_service import get_or_create_key
    return get_or_create_key()


def cmd_init(use_encryption: bool, verbose: bool) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)

    enc_label = "encrypted" if use_encryption else "plain-text"
    print(f"Initialising all services ({enc_label}) …")

    # Plain-text deployments need no at-rest key: touching the keyring here
    # only produced a scary "Failed to unlock the collection!" line on
    # headless boxes (Q25 F5). Encrypted init still resolves/stores the key.
    svc_key = _resolve_init_key(use_encryption)
    if verbose:
        _key_status_line(use_encryption, svc_key)

    from log_service import LogDatabase, LogService

    log_db = LogDatabase(use_encryption=use_encryption)
    log_svc = LogService(database=log_db)
    if verbose:
        _log(f"LogService ready → {log_db.db_path} (table: log_entries)")

    from endpoint import Tracker

    tracker = Tracker(use_encryption=use_encryption, log_service=log_svc)
    provider_count = len(tracker.list_providers())
    if verbose:
        _log(f"Endpoint Tracker ready → {tracker.db_path} (tables: providers, usage_log, health_checks)")
        _log(f"Seeded {provider_count} default provider(s)")

    from api_service.database import ApiConfigManager

    config_mgr = ApiConfigManager(use_encryption=use_encryption, key_name="db_key")
    # Issue #152: ApiConfigManager seeds a RANDOM admin password on fresh DBs
    # and exposes it once via _bootstrap_admin_password — never fall back to
    # creating the documented admin/admin credential here.
    bootstrap_pw = getattr(config_mgr, "_bootstrap_admin_password", None)
    bootstrap_file = getattr(config_mgr, "_bootstrap_password_file", None)
    if bootstrap_pw:
        _log(f"Created admin user: {DEFAULT_ADMIN_USER} (random password in one-time file)")
        _log("  Store it securely, then rotate via PUT /settings/users/me/password")
        # Issue #306: stdout carries the file path, never the credential.
        print(f"  admin one-time credential file: {bootstrap_file or '(write failed — see server log)'}\n"
              "  Read it, store the password securely, then DELETE the file.")

    print(f"Done — {len(DB_FILES)} database(s) created in {DATA_DIR}/")


def cmd_clear(force: bool) -> None:
    if not force:
        print("Are you sure? This will delete all Cognithor database files.")
        print("Use --force (or -f) to confirm.")
        return

    removed = 0
    for fp in DB_FILES:
        if fp.exists():
            fp.unlink()
            removed += 1
            _log(f"Deleted {fp}")
        for suffix in ("-wal", "-shm"):
            sidecar = fp.with_suffix(fp.suffix + suffix)
            if sidecar.exists():
                sidecar.unlink()
                _log(f"Deleted {sidecar}")

    if DATA_DIR.exists() and not any(DATA_DIR.iterdir()):
        DATA_DIR.rmdir()
        _log(f"Removed empty {DATA_DIR}/")

    print(f"Done — removed {removed} database file(s)")


def cmd_status() -> None:
    import logging
    logging.getLogger("secure_db_service").setLevel(logging.CRITICAL)
    logging.getLogger("secure_db_service.service").setLevel(logging.CRITICAL)

    print("Cognithor — service status")
    print()

    for fp in DB_FILES:
        exists = fp.exists()
        size = fp.stat().st_size if exists else 0
        status = "present" if exists else "missing"
        label = fp.relative_to(PROJECT_ROOT)
        print(f"  {label}  [{status}]  {size} bytes")

    print()

    if not any(f.exists() for f in DB_FILES):
        print("No databases found — run `python -m cli_service.onboarding init` to create them.")
        return

    sys.path.insert(0, str(PROJECT_ROOT))

    def _log_db_is_encrypted(path) -> bool:
        # Issue #300: never probe with a plaintext LogDatabase first — its
        # _init_db unlinks ("recovers") an encrypted file on "not a
        # database". SQLCipher files lack the SQLite magic header.
        try:
            with open(path, "rb") as fh:
                return fh.read(16) != b"SQLite format 3\x00"
        except OSError:
            return False

    def _check_log_db(use_encryption: bool) -> int:
        from log_service import LogDatabase
        log_db = LogDatabase(use_encryption=use_encryption)
        row = log_db._svc.query_one("SELECT COUNT(*) AS cnt FROM log_entries")
        return row["cnt"]

    def _check_endpoint_db(use_encryption: bool) -> tuple[int, list]:
        from log_service import LogDatabase, LogService
        from endpoint import Tracker
        log_db = LogDatabase(use_encryption=use_encryption)
        log_svc = LogService(database=log_db)
        tracker = Tracker(use_encryption=use_encryption, log_service=log_svc)
        providers = tracker.list_providers()
        return len(providers), providers

    log_db_file = DATA_DIR / "cognithor_logs.db"
    log_encrypted = _log_db_is_encrypted(log_db_file) if log_db_file.exists() else False
    for try_enc in [log_encrypted]:
        print(f"  (trying {'encrypted' if try_enc else 'plain-text'} access …)")
        try:
            cnt = _check_log_db(try_enc)
            print(f"  log_entries table: {cnt} row(s)")
            break
        except Exception as exc:
            print(f"  log_entries table: error — {exc}")

    main_db_file = DATA_DIR / "cognithor.db"
    main_encrypted = _log_db_is_encrypted(main_db_file) if main_db_file.exists() else False
    for try_enc in [main_encrypted]:
        print(f"  (trying {'encrypted' if try_enc else 'plain-text'} endpoint access …)")
        try:
            n, providers = _check_endpoint_db(try_enc)
            print(f"  providers table: {n} row(s)")
            for p in providers:
                print(f"    · {p.name}  (active={p.is_active}, models={p.models})")
            break
        except Exception as exc:
            print(f"  providers table: error — {exc}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Cognithor onboarding — initialise or reset all services")
    parser.add_argument(
        "command",
        choices=["init", "clear", "reset", "status"],
        help="init = create DBs & seed data | clear = remove all DB files | reset = clear then init | status = show current state",
    )
    parser.add_argument(
        "--no-encrypt",
        action="store_true",
        help="Use plain-text (non-encrypted) SQLite databases instead of SQLCipher",
    )
    parser.add_argument(
        "--verbose", "-v",
        action="store_true",
        help="Print detailed initialisation logs",
    )
    parser.add_argument(
        "--force", "-f",
        action="store_true",
        help="Skip confirmation prompts (clear / reset)",
    )

    args = parser.parse_args()

    if args.command == "clear":
        cmd_clear(force=args.force)
    elif args.command == "init":
        cmd_init(use_encryption=not args.no_encrypt, verbose=args.verbose)
    elif args.command == "reset":
        cmd_clear(force=args.force)
        if args.force or not any(f.exists() for f in DB_FILES):
            cmd_init(use_encryption=not args.no_encrypt, verbose=args.verbose)
        else:
            print("Skipping init — use --force to confirm reset.")
    elif args.command == "status":
        cmd_status()


if __name__ == "__main__":
    main()

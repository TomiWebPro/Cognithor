#!/usr/bin/env python3
"""Cognithor ``doctor`` - read-only environment & deployment checks.

Usage:
    cognithor --doctor                  # installed entry point
    python -m cli_service.server --doctor
    python -m cli_service.onboarding status   # the older DB status view

Every check prints one line: ``[OK]``, ``[WARN]`` or ``[FAIL]`` with a short
detail and, when it fails, the exact command or menu that fixes it.  Nothing is
written to the databases and no secret value is ever printed (a provider key is
reported as set/not set only).

Exit code: 0 when there is no FAIL, 1 when at least one check failed.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

DATA_DIR = Path(os.environ.get("COGNITHOR_DATA_DIR")
                or PROJECT_ROOT / "data").expanduser().resolve()
DB_PATH = DATA_DIR / "cognithor.db"
LOG_DB_PATH = DATA_DIR / "cognithor_logs.db"
DB_FILES = [DB_PATH, LOG_DB_PATH]
APPS_DIR = PROJECT_ROOT / "apps"
BOOTSTRAP_FILE = Path(
    os.environ.get("COGNITHOR_BOOTSTRAP_FILE")
    or Path.home() / ".config" / "cognithor" / "bootstrap-admin-password"
).expanduser()

OK, WARN, FAIL = "OK", "WARN", "FAIL"

_results: list[tuple[str, str, str, str]] = []


def package_version() -> str:
    """Installed package version, with the /health constant as fallback."""
    try:
        from importlib.metadata import version
        return version("cognithor")
    except Exception:  # noqa: BLE001 - running from a bare checkout
        return "0.1.0"  # keep in sync with api_service/routers/base.py


def _add(level: str, name: str, detail: str, hint: str = "") -> None:
    _results.append((level, name, detail, hint))
    line = f"  [{level}] {name}: {detail}"
    print(line)
    if hint and level != OK:
        print(f"         -> {hint}")


def _is_encrypted_file(path: Path) -> bool:
    """SQLCipher files do not start with the SQLite magic header (issue #300)."""
    with open(path, "rb") as fh:
        return fh.read(16) != b"SQLite format 3\x00"


def check_python() -> None:
    v = sys.version_info
    ok = v >= (3, 11)
    _add(OK if ok else FAIL, "python", f"{v.major}.{v.minor}.{v.micro} (needs >= 3.11)",
         "" if ok else "install Python 3.11 or newer and recreate the venv")


def check_data_dir() -> None:
    if not DATA_DIR.exists():
        _add(FAIL, "data dir", f"{DATA_DIR} does not exist",
             "cognithor --init (or python -m cli_service.server --init)")
    elif not DATA_DIR.is_dir():
        _add(FAIL, "data dir", f"{DATA_DIR} is not a directory",
             "set COGNITHOR_DATA_DIR to a writable directory path")
    elif not os.access(DATA_DIR, os.R_OK | os.W_OK | os.X_OK):
        _add(FAIL, "data dir", f"{DATA_DIR} is not readable/writable/accessible",
             f"fix permissions: chmod u+rwx {DATA_DIR}")
    else:
        _add(OK, "data dir", str(DATA_DIR))


def check_databases() -> bool:
    """Validate that required DB files exist and have a readable SQLite/cipher header."""
    missing = [p.name for p in DB_FILES if not p.exists()]
    if missing:
        _add(FAIL, "databases", "missing " + ", ".join(missing),
             "cognithor --init (or python -m cli_service.server --init)")
        return False
    parts = []
    problems = []
    kinds: dict[str, list[str]] = {}
    for p in DB_FILES:
        if not p.is_file():
            problems.append(f"{p.name} is not a regular file")
            continue
        try:
            size = p.stat().st_size
        except OSError as exc:
            problems.append(f"{p.name} unreadable ({type(exc).__name__})")
            continue
        if size == 0:
            problems.append(f"{p.name} is empty (0 B)")
            continue
        if size < 16:
            problems.append(f"{p.name} is truncated ({size} B < 16 B header)")
            continue
        try:
            kind = "encrypted" if _is_encrypted_file(p) else "plain-text"
        except OSError as exc:
            problems.append(f"{p.name} unreadable ({type(exc).__name__})")
            continue
        parts.append(f"{p.name} {size} B {kind}")
        kinds.setdefault(kind, []).append(p.name)
    if len(kinds) > 1:
        mixed = ", ".join(f"{name} {kind}" for kind, names in kinds.items() for name in names)
        problems.append(f"mixed encryption modes ({mixed})")
        detail = "; ".join(parts + problems)
        _add(FAIL, "databases", detail,
             "both databases must use the same mode; with the server stopped, convert them "
             "together with python -m secure_db_service.encrypt or .decrypt")
        return False
    if problems:
        detail = "; ".join(parts + problems)
        _add(FAIL, "databases", detail,
             "check file permissions or re-initialize the corrupt/empty DB with cognithor --init")
        return False
    _add(OK, "databases", "; ".join(parts))
    return True


def check_encryption_driver() -> bool:
    """Returns True when the DBs are encrypted and a driver is available."""
    try:
        from secure_db_service.service import _import_cipher_driver
    except ImportError as exc:  # a broken install, not just a missing driver
        _add(FAIL, "sqlcipher", f"secure_db_service not importable: {exc}",
             "reinstall: pip install .")
        return False
    driver = _import_cipher_driver()
    if driver is not None:
        _add(OK, "sqlcipher", f"driver available ({driver.__name__})")
        return True
    _add(WARN, "sqlcipher", "no SQLCipher driver (plain-text DBs still work)",
         "for encrypted DBs: pip install .[encryption] on Python 3.12 + libsqlcipher-dev")
    return False


def _credential_shape(path: Path) -> str:
    """Describe the file's lines by name only - values are never read out."""
    try:
        lines = [line.strip() for line in
                 path.read_text(encoding="utf-8", errors="replace").splitlines()
                 if line.strip()]
    except OSError:
        return "unreadable"
    kv: dict[str, bool] = {}
    bare_lines = 0
    for line in lines:
        if "=" in line:
            k, v = line.split("=", 1)
            kv[k.strip()] = bool(v.strip())
        else:
            bare_lines += 1
    if bare_lines and {"username", "password"} <= kv.keys():
        return "unexpected bare line alongside key=value lines"
    if {"username", "password"} <= kv.keys():
        if not kv["username"] and not kv["password"]:
            return "empty username= + empty password= lines"
        if not kv["username"]:
            return "empty username= + password= lines"
        if not kv["password"]:
            return "username= + empty password= line"
        return "username= + password= lines"
    if bare_lines and "password" not in kv:
        if "username" in kv:
            return "username= + bare password line"
        return "bare password line"
    if "username" in kv and "password" not in kv:
        return "username= only (missing password= line)"
    if "password" in kv and "username" not in kv:
        return "password= only (missing username= line)"
    if bare_lines and kv:
        return "unexpected bare line alongside key=value lines"
    if kv:
        return "missing username= and password= lines"
    if any("=" not in line for line in lines) and not kv:
        return "bare password line"
    return f"{len(lines)} lines"


def check_bootstrap_credential() -> None:
    import hashlib

    suffix = hashlib.sha256(str(DATA_DIR).encode("utf-8")).hexdigest()[:8]
    namespaced = BOOTSTRAP_FILE.with_name(f"{BOOTSTRAP_FILE.name}.{suffix}")
    target = namespaced if namespaced.exists() else BOOTSTRAP_FILE
    if target.exists():
        if not target.is_file():
            _add(WARN, "admin credential",
                 f"{target} is not a regular file",
                 "set COGNITHOR_BOOTSTRAP_FILE to a file path or remove the conflicting directory")
            return
        mode_bits = target.stat().st_mode & 0o777
        mode = oct(mode_bits)
        note = "per-install" if target == namespaced else ""
        shape = _credential_shape(target)
        parts = [mode, shape]
        if note:
            parts.append(note)
        if shape in ("unreadable", "0 lines"):
            _add(WARN, "admin credential",
                 f"{target} ({', '.join(parts)}) - file is {shape}",
                 "regenerate it with cognithor --init or fix file permissions")
        elif shape in (
            "username= + empty password= line",
            "empty username= + password= lines",
            "empty username= + empty password= lines",
            "username= + bare password line",
            "bare password line",
            "username= only (missing password= line)",
            "password= only (missing username= line)",
            "unexpected bare line alongside key=value lines",
            "missing username= and password= lines",
        ):
            _add(WARN, "admin credential",
                 f"{target} ({', '.join(parts)}) - incomplete credential ({shape})",
                 "regenerate it with cognithor --init or set non-empty username= and password= lines "
                 "(a bare password line cannot be read with the documented password= extraction)")
        elif mode_bits & 0o077:
            _add(WARN, "admin credential",
                 f"{target} ({', '.join(parts)}) - readable by group/others",
                 f"restrict permissions: chmod 600 {target}")
        else:
            _add(OK, "admin credential", f"{target} ({', '.join(parts)})")
    else:
        _add(WARN, "admin credential", f"no file at {BOOTSTRAP_FILE}",
             "run cognithor --init (or start the server) to generate it; set "
             "COGNITHOR_BOOTSTRAP_FILE to keep it per-install")


def _open_services(use_encryption: bool):
    from secure_db_service import SecureDbService
    from log_service import LogDatabase, LogService
    from endpoint import Tracker
    from api_service.database import ApiConfigManager
    from agents_service.database import AgentManager
    from apps_service.database import AgentAppManager

    svc = SecureDbService(
        db_path=DB_PATH, use_encryption=use_encryption, wal_mode=True,
        retry_attempts=3, retry_delay_seconds=0.1,
        service_name="Cognithor", key_name="db_key",
    )
    log_db = LogDatabase(db_path=LOG_DB_PATH, use_encryption=use_encryption)
    log_svc = LogService(database=log_db)
    config_mgr = ApiConfigManager(db_path=DB_PATH, svc=svc, key_name="db_key")
    tracker = Tracker(db_path=DB_PATH, svc=svc, log_service=log_svc)
    agent_mgr = AgentManager(svc=svc)
    agent_app_mgr = AgentAppManager(svc=svc)
    return svc, config_mgr, tracker, agent_mgr, agent_app_mgr


def _invalid_api_host_reason(host: str) -> str | None:
    """Return a short reason when api_host is malformed, or None when acceptable."""
    if any(ch.isspace() for ch in host):
        return "contains whitespace"
    if "://" in host or "/" in host:
        return "expected host or IP, not a URL/path"
    if "?" in host or "#" in host:
        return "expected host or IP, not a URL query/fragment"
    if "[" in host or "]" in host:
        import ipaddress
        if not (host.startswith("[") and host.endswith("]")):
            return "malformed IPv6 brackets in api_host"
        try:
            addr = ipaddress.ip_address(host[1:-1])
        except ValueError:
            return "invalid bracketed IPv6 literal in api_host"
        if addr.version != 6:
            return "brackets are only valid for IPv6 literals in api_host"
        return None
    if ":" in host:
        import ipaddress
        try:
            ipaddress.ip_address(host)
        except ValueError:
            return "expected host or IP without port; set the port in api_port"
    return None


def _parse_valid_port(port: str) -> int | None:
    """Return port int in 1..65535 for bare ASCII decimal digits, else None."""
    port_str = str(port).strip()
    if not port_str.isascii() or not port_str.isdigit():
        return None
    port_num = int(port_str)
    return port_num if 1 <= port_num <= 65535 else None


def check_api_config(config_mgr) -> tuple[str, str]:
    cfg = config_mgr.get_all_config()
    raw_host = cfg.get("api_host")
    if raw_host is not None and not isinstance(raw_host, str):
        host = str(raw_host)
        host_err: str | None = f"expected string host or IP, got {type(raw_host).__name__}"
    else:
        host = (raw_host or "").strip() or "0.0.0.0"
        host_err = _invalid_api_host_reason(host)
    raw_port = cfg.get("api_port")
    if raw_port is None or (isinstance(raw_port, str) and not raw_port.strip()):
        port = "4464"
    else:
        port = str(raw_port).strip()
    valid_port = _parse_valid_port(port) is not None
    if not valid_port and host_err:
        _add(WARN, "api config",
             f"{host!r}:{port} - invalid api_host ({host_err}) and invalid api_port",
             "set a bare host or IP (e.g. 127.0.0.1 or 0.0.0.0) and a port between 1 and 65535 in cognithor -i -> Connection Info")
    elif not valid_port:
        _add(WARN, "api config", f"{host}:{port} - invalid api_port",
             "set a port between 1 and 65535 in cognithor -i -> Connection Info")
    elif host_err:
        _add(WARN, "api config", f"{host!r}:{port} - invalid api_host ({host_err})",
             "set a bare host or IP (e.g. 127.0.0.1 or 0.0.0.0) in cognithor -i -> Connection Info")
    else:
        _add(OK, "api config", f"{host}:{port}")
    return host, port


def _valid_model_names(models) -> list[str]:
    """Model names from ProviderRecord.models (dict) or the documented list form.

    The console stores the canonical ``dict[str, str]`` shape
    (``{'hy4-flash': 'hy4-flash'}``), while the API walkthrough also accepts a
    list of names; both must read as registered models. Any other shape is
    corrupt and reports no models.
    """
    if isinstance(models, dict):
        items = models.keys()
    elif isinstance(models, (list, tuple, set)):
        items = models
    else:
        return []
    return [m.strip() for m in items if isinstance(m, str) and m.strip()]


def _valid_auth_header_name(name: str) -> bool:
    """RFC 7230 header-field token (endpoint/providers.py sets this header verbatim)."""
    import re
    return bool(re.fullmatch(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+", name))


HEADERS_ENTRY_HINT = (
    "fix headers_template in cognithor -i -> Provider Management: every key must be an "
    "RFC 7230 header name and every value an ASCII string without CR/LF/control characters "
    "(endpoint/providers.py passes dict(headers_template) straight to httpx on every chat)"
)


def _headers_template_entry_problem(
    raw,
    auth_type: str = "bearer",
    auth_header_name: str | None = None,
) -> str | None:
    """Catch bad header names/values inside a dict headers_template.

    endpoint/providers.py:289 does ``headers = dict(self.record.headers_template)``
    and hands it to httpx on every request. httpx rejects names with spaces
    (``LocalProtocolError: Illegal header name``), values with CR/LF
    (``Illegal header value``), non-ASCII str values (``UnicodeEncodeError``),
    and non-str values (``TypeError``) before any HTTP call — all while doctor
    previously reported [OK]. It also sends duplicate headers on the wire if
    headers_template contains a differently-cased ``authorization``,
    ``content-type``, or ``auth_header_name`` key because ``dict`` assignment
    is case-sensitive.
    """
    if not isinstance(raw, dict):
        return None
    managed: set[str] = {"content-type"}
    if auth_type == "bearer":
        managed.add("authorization")
    elif auth_type == "header":
        if isinstance(auth_header_name, str) and auth_header_name:
            managed.add(auth_header_name.lower())
        elif auth_header_name is None or auth_header_name == "":
            managed.add("x-api-key")
    seen_lower: dict[str, str] = {}
    for name, value in raw.items():
        if not isinstance(name, str) or not _valid_auth_header_name(name):
            return f"invalid header name {name!r} in headers_template"
        low = name.lower()
        if low in managed:
            return (
                f"headers_template header {name!r} conflicts with managed header "
                f"(endpoint/providers.py sets it on every request; mixed case sends duplicates)"
            )
        if low in seen_lower:
            return (
                f"duplicate headers_template header {name!r} conflicts with {seen_lower[low]!r} "
                f"(case-insensitive; httpx sends both headers on the wire)"
            )
        seen_lower[low] = name
        if not isinstance(value, (str, bytes)):
            return (f"invalid value for headers_template header {name!r} "
                    f"(expected str, got {type(value).__name__})")
        chars = value if isinstance(value, bytes) else (ord(ch) for ch in value)
        if any(c < 0x20 or c == 0x7F for c in chars):
            return (f"invalid value for headers_template header {name!r} "
                    "(CR/LF/control character in header value)")
        if isinstance(value, str) and any(ord(ch) > 0x7F for ch in value):
            return (f"invalid value for headers_template header {name!r} "
                    "(non-ASCII character in header value)")
        if (isinstance(value, str) and value != value.strip()) or (
            isinstance(value, bytes) and value != value.strip()
        ):
            return (f"invalid value for headers_template header {name!r} "
                    "(leading/trailing whitespace in header value)")
    return None


API_KEY_HINT = (
    "re-enter the API key in cognithor -i -> Provider Management without "
    "leading/trailing whitespace, CR/LF/control characters, non-ASCII characters, "
    "or a redundant 'Bearer ' prefix "
    "(endpoint/providers.py sends api_key verbatim in HTTP auth headers and prepends 'Bearer ')"
)


def _api_key_problem(raw_key, auth_type: str = "bearer") -> str | None:
    """Catch api_key strings with control chars, non-ASCII chars, or surrounding whitespace.

    Never includes the key value in the returned message.
    """
    if auth_type == "none" or not isinstance(raw_key, str) or not raw_key:
        return None
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in raw_key):
        return "invalid api_key (contains CR/LF/control character)"
    if any(ord(ch) > 0x7F for ch in raw_key):
        return "invalid api_key (contains non-ASCII character)"
    stripped = raw_key.strip()
    if stripped and raw_key != stripped:
        return "invalid api_key (contains leading/trailing whitespace)"
    if auth_type == "bearer" and stripped.lower().startswith("bearer "):
        return "invalid api_key (includes redundant 'Bearer ' prefix; endpoint/providers.py adds it)"
    return None


def _provider_auth_problem(record) -> str | None:
    """Catch auth_type / auth_header_name values that silently drop auth headers.

    endpoint/providers.py only branches on exact ``bearer`` and ``header``
    without stripping whitespace; any other auth_type (e.g. ``basic``,
    ``'bearer '``, or a non-string) sends no Authorization header at all, so
    every chat 401s even though a key is set and doctor reports [OK].
    """
    raw_type = getattr(record, "auth_type", "bearer")
    if raw_type not in ("bearer", "header", "none"):
        return (f"invalid auth_type {raw_type!r} "
                "(expected 'bearer', 'header' or 'none')")
    if raw_type == "header":
        raw_name = getattr(record, "auth_header_name", None)
        if raw_name is not None and (
            not isinstance(raw_name, str) or not _valid_auth_header_name(raw_name)
        ):
            return f"invalid auth_header_name {raw_name!r} (expected an HTTP header name)"
    return None


AUTH_FIX_HINT = (
    "set auth_type to 'bearer' (or 'header' with a valid auth_header_name) "
    "in cognithor -i -> Provider Management; otherwise no Authorization header is sent"
)

BODY_TEMPLATE_HINT = (
    "fix body_template in cognithor -i -> Provider Management: it must be a JSON string "
    "using only ${model}, ${messages_json}, ${temperature}, ${max_tokens}, ${system_prompt} "
    "(endpoint/providers.py calls string.Template(...).substitute then json.loads on every chat)"
)

_BODY_PROBE_VALUES = {
    "model": "probe-model",
    "messages_json": '[{"role": "user", "content": "ping"}]',
    "temperature": "0.0",
    "max_tokens": "16",
    "system_prompt": "probe",
}

_MISSING = object()

RESPONSE_CONTENT_PATH_HINT = (
    "set response_content_path to a dot-notation path such as "
    "'choices.0.message.content' (or 'content.0.text' / 'message.content') "
    "in cognithor -i -> Provider Management; otherwise every chat fails or "
    "returns empty content"
)

RESPONSE_USAGE_PATH_HINT = (
    "set response_usage_input_path / response_usage_output_path / "
    "response_usage_cost_path to valid dot-notation paths (e.g. "
    "'usage.prompt_tokens', 'usage.completion_tokens') or leave them empty "
    "in cognithor -i -> Provider Management; otherwise token/cost accounting "
    "crashes or silently records 0"
)

TIMEOUT_SECONDS_HINT = (
    "set timeout_seconds to an integer between 1 and 120 in cognithor -i -> "
    "Provider Management (endpoint/providers.py silently falls back to 60 on "
    "invalid values and clamps to 1..120)"
)


IS_STREAMING_HINT = (
    "set is_streaming to a boolean (true/false, or 0/1 in SQLite) in "
    "cognithor -i -> Provider Management (endpoint/providers.py checks "
    "`if self.record.is_streaming:`, and bool('false') silently enables NDJSON streaming)"
)

IS_ACTIVE_HINT = (
    "set is_active to a boolean (true/false, or 0/1 in SQLite) in "
    "cognithor -i -> Provider Management (Tracker._row_to_record() coerces "
    "`bool(row['is_active'])`, so non-empty strings like 'false' silently activate the provider)"
)

TARGET_FIX_HINT = (
    "fix the Endpoint path in cognithor -i -> Provider Management "
    "(endpoint/providers.py:validate_provider_target rejects it on every chat)"
)


def _is_streaming_problem(record) -> str | None:
    """Catch non-boolean provider is_streaming values.

    endpoint/providers.py tests ``if self.record.is_streaming:`` directly, so
    a string like ``"false"`` or non-0/1 int silently enables the NDJSON
    streaming parser on a normal JSON endpoint. None / missing is valid (False).
    """
    raw = getattr(record, "is_streaming", _MISSING)
    if raw is _MISSING or raw is None or isinstance(raw, bool):
        return None
    return (
        f"invalid is_streaming {raw!r} "
        f"(expected bool, got {type(raw).__name__}; truthy values silently enable NDJSON streaming)"
    )


def _timeout_seconds_problem(record) -> str | None:
    """Catch invalid or silently clamped provider timeout_seconds values.

    endpoint/providers.py:_resolved_timeout_seconds() swallows any conversion
    error and falls back to 60, and clamps values outside 1..MAX_TIMEOUT_SECONDS
    (120) without logging a warning. None / missing is valid (defaults to 60).
    """
    from endpoint.providers import MAX_TIMEOUT_SECONDS

    raw = getattr(record, "timeout_seconds", _MISSING)
    if raw is _MISSING or raw is None:
        return None
    if isinstance(raw, bool) or not isinstance(raw, int):
        return (
            f"invalid timeout_seconds {raw!r} "
            f"(expected int, got {type(raw).__name__}; silently falls back to 60)"
        )
    if raw < 1:
        return f"invalid timeout_seconds {raw} (must be >= 1; silently clamped to 1)"
    if raw > MAX_TIMEOUT_SECONDS:
        return (
            f"timeout_seconds {raw} exceeds max {MAX_TIMEOUT_SECONDS} "
            f"(silently clamped to {MAX_TIMEOUT_SECONDS})"
        )
    return None

_USAGE_PATH_FIELDS = (
    "response_usage_input_path",
    "response_usage_output_path",
    "response_usage_cost_path",
)


def _response_usage_paths_problem(record) -> str | None:
    """Catch invalid optional response_usage_*_path values.

    endpoint/providers.py passes each configured usage path to _navigate() (and
    _set_nested() for streaming): non-strings raise AttributeError on .split('.'),
    and whitespace-only or empty-segment paths silently return None (0 tokens/cost).
    None or "" is valid and simply omits that field.
    """
    problems: list[str] = []
    for field in _USAGE_PATH_FIELDS:
        raw = getattr(record, field, _MISSING)
        if raw is _MISSING or raw is None or raw == "":
            continue
        if not isinstance(raw, str):
            problems.append(f"invalid {field} (expected str, got {type(raw).__name__})")
            continue
        stripped = raw.strip()
        if not stripped:
            problems.append(f"empty {field} (whitespace-only)")
        elif stripped != raw or any(not part for part in raw.split(".")):
            problems.append(
                f"malformed {field} {raw!r} (empty segment or surrounding whitespace)"
            )
    return "; ".join(problems) if problems else None


def _response_content_path_problem(record) -> str | None:
    """Catch a response_content_path that silently yields empty content or crashes.

    endpoint/providers.py calls _navigate(data, response_content_path) on every
    JSON and streaming response: non-strings raise AttributeError on .split('.'),
    and blank or empty-segment paths (e.g. 'choices..message') always return None.
    """
    raw = getattr(record, "response_content_path", _MISSING)
    if raw is _MISSING:
        return None
    if raw is None:
        return "missing response_content_path (expected a dot-notation path)"
    if not isinstance(raw, str):
        return f"invalid response_content_path (expected str, got {type(raw).__name__})"
    stripped = raw.strip()
    if not stripped:
        return "empty response_content_path (expected a dot-notation path)"
    if stripped != raw or any(not part for part in raw.split(".")):
        return f"malformed response_content_path {raw!r} (empty segment or surrounding whitespace)"
    return None


def _body_template_problem(raw) -> str | None:
    """Catch a body_template that raises or renders non-JSON on every chat.

    endpoint/providers.py:262 always calls string.Template(body_template).substitute(...)
    and json.loads() on the rendered body before issuing any HTTP request, so an
    unknown placeholder, bad '$' syntax or non-JSON template fails every chat
    even when doctor reports [OK] on key/base_url/models.
    """
    import json
    from string import Template

    if raw is None:
        return None
    if not isinstance(raw, str):
        return f"invalid body_template (expected string, got {type(raw).__name__})"
    if not raw.strip():
        return "empty body_template (expected a JSON template)"
    try:
        rendered = Template(raw).substitute(_BODY_PROBE_VALUES)
    except KeyError as exc:
        return f"unknown body_template placeholder {str(exc)}"
    except ValueError as exc:
        return f"invalid body_template syntax ({exc})"
    try:
        parsed = json.loads(rendered)
    except json.JSONDecodeError:
        return "body_template does not render to valid JSON"
    if not isinstance(parsed, dict):
        return f"body_template must render to a JSON object, got {type(parsed).__name__}"
    return None


def check_providers(tracker) -> None:
    providers = tracker.list_providers()
    if not providers:
        _add(WARN, "providers", "none configured",
             "cognithor -i -> Provider Management -> Add provider (e.g. opencode-go), then Test model")
        return
    for p in providers:
        models = getattr(p, "models", None)
        valid_models = _valid_model_names(models)
        raw_key = getattr(p, "api_key", None)
        is_invalid_key_type = raw_key is not None and not isinstance(raw_key, str)
        key_str = raw_key.strip() if isinstance(raw_key, str) else ""
        is_placeholder_key = bool(
            key_str and key_str.startswith("<") and key_str.endswith(">")
        )
        has_key = bool(key_str) and not is_placeholder_key
        key_state = (
            "INVALID"
            if is_invalid_key_type
            else ("set" if has_key else ("PLACEHOLDER" if is_placeholder_key else "MISSING"))
        )
        raw_base_url = getattr(p, "base_url", None)
        is_invalid_url_type = raw_base_url is not None and not isinstance(raw_base_url, str)
        base_url = raw_base_url.strip().lower() if isinstance(raw_base_url, str) else ""
        raw_hdrs = getattr(p, "headers_template", None)
        invalid_headers_template_type: str | None = (
            type(raw_hdrs).__name__
            if raw_hdrs is not None and not isinstance(raw_hdrs, dict)
            else None
        )
        hdrs = raw_hdrs if isinstance(raw_hdrs, dict) else {}
        has_opencode_session = False
        invalid_opencode_session_type: str | None = None
        if isinstance(hdrs, dict):
            for k, v in hdrs.items():
                if isinstance(k, str) and k.strip().lower() == "x-opencode-session":
                    if v is not None and not isinstance(v, str):
                        invalid_opencode_session_type = type(v).__name__
                    else:
                        val = (v or "").strip()
                        if val and not (val.startswith("<") and val.endswith(">")):
                            has_opencode_session = True
                    break
        invalid_models_type: str | None = (
            type(models).__name__
            if models is not None and not isinstance(models, (dict, list, tuple, set))
            else None
        )
        detail = f"{p.name}: models {len(valid_models)}, key {key_state}"
        if invalid_models_type:
            detail += f" - malformed models (expected dict or list, got {invalid_models_type})"
        auth_problem = _provider_auth_problem(p)
        if auth_problem:
            detail += f" - {auth_problem}"
        api_key_problem = _api_key_problem(raw_key, getattr(p, "auth_type", "bearer"))
        if api_key_problem:
            detail += f" - {api_key_problem}"
        body_problem = _body_template_problem(getattr(p, "body_template", None))
        if body_problem:
            detail += f" - {body_problem}"
        rcp_problem = _response_content_path_problem(p)
        if rcp_problem:
            detail += f" - {rcp_problem}"
        usage_path_problem = _response_usage_paths_problem(p)
        if usage_path_problem:
            detail += f" - {usage_path_problem}"
        timeout_problem = _timeout_seconds_problem(p)
        if timeout_problem:
            detail += f" - {timeout_problem}"
        streaming_problem = _is_streaming_problem(p)
        if streaming_problem:
            detail += f" - {streaming_problem}"
        if is_invalid_url_type:
            valid_url = False
        elif raw_base_url is not None:
            from urllib.parse import urlparse
            has_ctrl = any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in raw_base_url)
            has_ws = any(ch.isspace() for ch in raw_base_url)
            try:
                parsed_url = urlparse(base_url)
                parsed_port = parsed_url.port
                valid_port = parsed_port is None or 1 <= parsed_port <= 65535
            except ValueError:
                parsed_url = None
                valid_port = False
            has_query_or_frag = "?" in raw_base_url or "#" in raw_base_url
            has_backslash = "\\" in raw_base_url
            has_userinfo = parsed_url is not None and (
                parsed_url.username is not None
                or parsed_url.password is not None
                or "@" in parsed_url.netloc
            )
            from urllib.parse import unquote as _base_unquote
            has_dotdot = (
                parsed_url is not None
                and ".." in _base_unquote(parsed_url.path).split("/")
            )
            valid_url = (
                not has_ctrl
                and not has_ws
                and not has_query_or_frag
                and not has_backslash
                and not has_userinfo
                and not has_dotdot
                and parsed_url is not None
                and parsed_url.scheme in ("http", "https")
                and bool(parsed_url.hostname)
                and not any(ch.isspace() for ch in parsed_url.netloc)
                and valid_port
            )
        else:
            has_dotdot = False
            valid_url = True
        target_problem: str | None = None
        if valid_url:
            raw_endpoint_path = getattr(p, "endpoint_path", None)
            if raw_endpoint_path is not None and not isinstance(raw_endpoint_path, str):
                target_problem = (
                    f"invalid endpoint_path (expected str, got {type(raw_endpoint_path).__name__})"
                )
            elif isinstance(raw_endpoint_path, str) and any(
                ord(ch) < 0x20 or ord(ch) == 0x7F for ch in raw_endpoint_path
            ):
                target_problem = (
                    "invalid endpoint_path (contains CR/LF/control character)"
                )
            elif isinstance(raw_endpoint_path, str) and any(
                ch.isspace() for ch in raw_endpoint_path
            ):
                target_problem = (
                    "invalid endpoint_path (contains whitespace; httpx percent-encodes it to %20)"
                )
            elif isinstance(raw_endpoint_path, str) and (
                "#" in raw_endpoint_path or "\\" in raw_endpoint_path
            ):
                target_problem = (
                    "invalid endpoint_path (contains '#' fragment or '\\' backslash; "
                    "fragments are stripped from HTTP requests)"
                )
            elif isinstance(raw_endpoint_path, str) and raw_endpoint_path.startswith("//"):
                target_problem = (
                    "invalid endpoint_path (protocol-relative '//' overrides base_url host)"
                )
            elif isinstance(raw_endpoint_path, str) and (
                raw_endpoint_path.lower().startswith(("http://", "https://"))
                and "@" in raw_endpoint_path.split("://", 1)[1].split("/", 1)[0]
            ):
                target_problem = (
                    "invalid endpoint_path (contains embedded userinfo; remove credentials before '@' and use api_key instead)"
                )
            elif isinstance(raw_endpoint_path, str) and (
                ".." in __import__("urllib.parse", fromlist=["unquote"]).unquote(
                    raw_endpoint_path.split("?", 1)[0].split("#", 1)[0]
                ).split("/")
            ):
                target_problem = (
                    "invalid endpoint_path (contains '..' path-traversal segment; "
                    "HTTP clients normalize it past the base_url path prefix)"
                )
            elif isinstance(raw_endpoint_path, str) and (
                "://" in raw_endpoint_path
                and not raw_endpoint_path.lower().startswith(("http://", "https://"))
            ):
                target_problem = (
                    "invalid endpoint_path (unsupported URL scheme; use a relative path or http(s):// matching base_url)"
                )
            elif isinstance(raw_endpoint_path, str) and raw_endpoint_path.lower().startswith(
                ("http://", "https://")
            ):
                from urllib.parse import urlparse as _ep_urlparse
                try:
                    _ep_port = _ep_urlparse(raw_endpoint_path).port
                    _ep_port_ok = _ep_port is None or 1 <= _ep_port <= 65535
                except ValueError:
                    _ep_port_ok = False
                if not _ep_port_ok:
                    target_problem = (
                        "invalid endpoint_path (invalid port in absolute URL; expected 1-65535)"
                    )
                else:
                    from endpoint.providers import validate_provider_target
                    try:
                        validate_provider_target(base_url, raw_endpoint_path)
                    except (ValueError, TypeError) as exc:
                        target_problem = str(exc)
            else:
                from endpoint.providers import validate_provider_target
                try:
                    validate_provider_target(base_url, raw_endpoint_path)
                except (ValueError, TypeError) as exc:
                    target_problem = str(exc)
        session_problem: str | None = None
        headers_problem: str | None = None
        entry_problem = _headers_template_entry_problem(
            hdrs,
            auth_type=getattr(p, "auth_type", "bearer"),
            auth_header_name=getattr(p, "auth_header_name", None),
        )
        if "opencode.ai" in base_url:
            if invalid_headers_template_type is not None:
                session_problem = (
                    f"invalid headers_template (expected dict, got {invalid_headers_template_type})"
                )
            elif invalid_opencode_session_type is not None:
                session_problem = (
                    "invalid x-opencode-session header "
                    f"(expected string, got {invalid_opencode_session_type})"
                )
            elif not has_opencode_session:
                session_problem = "missing x-opencode-session header"
        elif invalid_headers_template_type is not None:
            # endpoint/providers.py calls dict(headers_template) on every request;
            # a non-dict JSON value makes every chat 500 even on custom endpoints.
            headers_problem = (
                f"invalid headers_template (expected dict, got {invalid_headers_template_type})"
            )
        auth_hint_suffix = ("; " + AUTH_FIX_HINT) if auth_problem else ""
        api_key_hint_suffix = ("; " + API_KEY_HINT) if api_key_problem else ""
        body_hint_suffix = ("; " + BODY_TEMPLATE_HINT) if body_problem else ""
        entry_hint_suffix = ("; " + HEADERS_ENTRY_HINT) if entry_problem else ""
        rcp_hint_suffix = ("; " + RESPONSE_CONTENT_PATH_HINT) if rcp_problem else ""
        usage_hint_suffix = ("; " + RESPONSE_USAGE_PATH_HINT) if usage_path_problem else ""
        timeout_hint_suffix = ("; " + TIMEOUT_SECONDS_HINT) if timeout_problem else ""
        streaming_hint_suffix = ("; " + IS_STREAMING_HINT) if streaming_problem else ""
        target_hint_suffix = ("; " + TARGET_FIX_HINT) if target_problem else ""
        session_hint_suffix = (
            "; set headers_template {'x-opencode-session': '<uuid>'} "
            "(opencode.ai endpoints reject requests without it)"
            if session_problem
            else ""
        )
        headers_hint_suffix = (
            "; set headers_template to a JSON object of header name/value "
            "strings (endpoint/providers.py calls dict(headers_template) on every request)"
            if headers_problem
            else ""
        )
        extra_problems = [q for q in (session_problem, headers_problem,
                                      target_problem, entry_problem) if q]
        extra_detail = (" - " + "; ".join(extra_problems)) if extra_problems else ""
        if is_invalid_url_type:
            has_userinfo = False
        elif raw_base_url is None:
            has_userinfo = False
        elif parsed_url is None and "@" in raw_base_url:
            authority = raw_base_url.split("://", 1)[-1].split("/", 1)[0]
            has_userinfo = "@" in authority
        if is_invalid_url_type:
            _add(WARN, "provider",
                 detail + f" - invalid base_url {raw_base_url!r} (expected string, got {type(raw_base_url).__name__})"
                 + extra_detail,
                 "set an http:// or https:// base_url with a host in cognithor -i -> Provider Management"
                 + session_hint_suffix + headers_hint_suffix
                 + target_hint_suffix + auth_hint_suffix + api_key_hint_suffix + body_hint_suffix + entry_hint_suffix + rcp_hint_suffix + usage_hint_suffix + timeout_hint_suffix + streaming_hint_suffix)
        elif not valid_url:
            if has_userinfo:
                bad_url_desc = (
                    "invalid base_url (contains embedded userinfo; remove credentials before '@' and use api_key instead)"
                )
            elif has_query_or_frag:
                bad_url_desc = (
                    "invalid base_url (contains '?' query or '#' fragment; remove query/fragment from base_url)"
                )
            elif has_dotdot:
                bad_url_desc = (
                    "invalid base_url (contains '..' path-traversal segment; "
                    "HTTP clients normalize it past the base_url path prefix)"
                )
            else:
                bad_url_desc = f"invalid base_url {raw_base_url!r}"
            _add(WARN, "provider", detail + f" - {bad_url_desc}" + extra_detail,
                 "set an http:// or https:// base_url with a host in cognithor -i -> Provider Management"
                 + session_hint_suffix + headers_hint_suffix
                 + target_hint_suffix + auth_hint_suffix + api_key_hint_suffix + body_hint_suffix + entry_hint_suffix + rcp_hint_suffix + usage_hint_suffix + timeout_hint_suffix + streaming_hint_suffix)
        elif not has_key:
            hint = ("cognithor -i -> Provider Management -> set the API key"
                    + (" and headers_template {'x-opencode-session': '<uuid>'}"
                       if session_problem else "")
                    + (f" and fix {headers_problem}" if headers_problem else "")
                    + ", then Test model")
            _add(WARN, "provider", detail + extra_detail,
                 hint + target_hint_suffix + auth_hint_suffix + api_key_hint_suffix + body_hint_suffix + entry_hint_suffix + rcp_hint_suffix + usage_hint_suffix + timeout_hint_suffix + streaming_hint_suffix)
        elif not valid_models:
            if invalid_models_type:
                hint = ("fix the provider's models field to a dict or list of model names "
                        "(cognithor -i -> Provider Management -> Models)")
            else:
                hint = ("register at least one model on the provider "
                        "(cognithor -i -> Provider Management -> Models)")
            if session_problem:
                hint += (" and set headers_template {'x-opencode-session': '<uuid>'} "
                         "(opencode.ai endpoints reject requests without it)")
            if headers_problem:
                hint += ("; set headers_template to a JSON object of header name/value "
                         "strings (endpoint/providers.py calls dict(headers_template) on every request)")
            _add(WARN, "provider", detail + extra_detail,
                 hint + target_hint_suffix + auth_hint_suffix + api_key_hint_suffix + body_hint_suffix + entry_hint_suffix + rcp_hint_suffix + usage_hint_suffix + timeout_hint_suffix + streaming_hint_suffix)
        elif session_problem is not None:
            if session_problem.startswith("invalid headers_template"):
                hint = ("opencode.ai endpoints require a dict headers_template "
                        "{'x-opencode-session': '<uuid>'}")
            elif session_problem.startswith("invalid x-opencode-session"):
                hint = ("opencode.ai endpoints require a string UUID in headers_template "
                        "{'x-opencode-session': '<uuid>'}")
            else:
                hint = ("opencode.ai endpoints return HTTP 400 without headers_template "
                        "{'x-opencode-session': '<uuid>'}")
            _add(WARN, "provider", detail + extra_detail,
                 hint + target_hint_suffix + auth_hint_suffix + api_key_hint_suffix + body_hint_suffix + entry_hint_suffix + rcp_hint_suffix + usage_hint_suffix + timeout_hint_suffix + streaming_hint_suffix)
        elif headers_problem is not None:
            _add(WARN, "provider", detail + extra_detail,
                 "set headers_template to a JSON object of header name/value strings "
                 "in cognithor -i -> Provider Management (endpoint/providers.py calls "
                 "dict(headers_template) on every request)"
                 + target_hint_suffix + auth_hint_suffix + api_key_hint_suffix + body_hint_suffix + entry_hint_suffix + rcp_hint_suffix + usage_hint_suffix + timeout_hint_suffix + streaming_hint_suffix)
        elif target_problem is not None:
            _add(WARN, "provider", detail + extra_detail,
                 TARGET_FIX_HINT
                 + auth_hint_suffix + api_key_hint_suffix + body_hint_suffix + entry_hint_suffix + rcp_hint_suffix + usage_hint_suffix + timeout_hint_suffix + streaming_hint_suffix)
        elif entry_problem is not None:
            _add(WARN, "provider", detail + extra_detail,
                 HEADERS_ENTRY_HINT + auth_hint_suffix + api_key_hint_suffix + body_hint_suffix + rcp_hint_suffix + usage_hint_suffix + timeout_hint_suffix + streaming_hint_suffix)
        elif auth_problem is not None:
            _add(WARN, "provider", detail + extra_detail,
                 AUTH_FIX_HINT + api_key_hint_suffix + body_hint_suffix + entry_hint_suffix + rcp_hint_suffix + usage_hint_suffix + timeout_hint_suffix + streaming_hint_suffix)
        elif api_key_problem is not None:
            _add(WARN, "provider", detail + extra_detail,
                 API_KEY_HINT + body_hint_suffix + entry_hint_suffix + rcp_hint_suffix + usage_hint_suffix + timeout_hint_suffix + streaming_hint_suffix)
        elif body_problem is not None:
            _add(WARN, "provider", detail + extra_detail,
                 BODY_TEMPLATE_HINT + entry_hint_suffix + rcp_hint_suffix + usage_hint_suffix + timeout_hint_suffix + streaming_hint_suffix)
        elif rcp_problem is not None:
            _add(WARN, "provider", detail + extra_detail,
                 RESPONSE_CONTENT_PATH_HINT + usage_hint_suffix + timeout_hint_suffix + streaming_hint_suffix)
        elif usage_path_problem is not None:
            _add(WARN, "provider", detail + extra_detail,
                 RESPONSE_USAGE_PATH_HINT + timeout_hint_suffix + streaming_hint_suffix)
        elif timeout_problem is not None:
            _add(WARN, "provider", detail + extra_detail,
                 TIMEOUT_SECONDS_HINT + streaming_hint_suffix)
        elif streaming_problem is not None:
            _add(WARN, "provider", detail + extra_detail,
                 IS_STREAMING_HINT)
        else:
            _add(OK, "provider", detail)


def check_provider_models_column(svc) -> None:
    """Check raw providers JSON columns before Tracker coerces or crashes on bad rows.

    Tracker._row_to_record() silently turns a JSON scalar into {} and raises
    JSONDecodeError on a bare string for ``models`` or ``headers_template``; it
    also coerces any bad ``active_models`` JSON to {}, which makes
    get_active_provider() skip the provider even when doctor's provider summary
    reports [OK].
    """
    import json

    rows = None
    for sql in (
        "SELECT name, models, active_models, is_streaming, headers_template, is_active FROM providers",
        "SELECT name, models, active_models, is_streaming, headers_template FROM providers",
        "SELECT name, models, active_models, is_streaming FROM providers",
        "SELECT name, models, active_models FROM providers",
    ):
        try:
            rows = svc.query(sql)
            break
        except Exception:  # noqa: BLE001 - older schemas may omit newer columns
            continue
    if rows is None:
        _add(FAIL, "provider data", "cannot inspect provider rows",
             "check the providers table or re-initialize with cognithor --init")
        return
    problems = []
    active_problems = []
    streaming_problems = []
    headers_problems = []
    is_active_problems = []
    for row in rows:
        try:
            name = row["name"]
            raw_models = row["models"]
        except (KeyError, IndexError, TypeError):
            continue
        if raw_models is None or (isinstance(raw_models, str) and not raw_models.strip()):
            pass
        else:
            try:
                parsed = json.loads(raw_models) if isinstance(raw_models, str) else raw_models
            except (json.JSONDecodeError, TypeError):
                problems.append(f"{name}: malformed models JSON (expected a dict or list)")
            else:
                if not isinstance(parsed, (dict, list)):
                    problems.append(
                        f"{name}: models must be a JSON dict or list, got {type(parsed).__name__}")
        try:
            raw_active = row["active_models"]
        except (KeyError, IndexError, TypeError):
            raw_active = None
        if raw_active is not None and not (isinstance(raw_active, str) and not raw_active.strip()):
            try:
                parsed_active = json.loads(raw_active) if isinstance(raw_active, str) else raw_active
            except (json.JSONDecodeError, TypeError):
                active_problems.append(
                    f"{name}: malformed active_models JSON (expected a JSON object)")
            else:
                if not isinstance(parsed_active, dict):
                    active_problems.append(
                        f"{name}: active_models must be a JSON object, got {type(parsed_active).__name__}")
                else:
                    bad = [(k, type(v).__name__) for k, v in parsed_active.items()
                           if not isinstance(v, bool)]
                    if bad:
                        k, kind = bad[0]
                        active_problems.append(
                            f"{name}: active_models values must be booleans "
                            f"({k!r} is {kind})")
        try:
            raw_streaming = row["is_streaming"]
        except (KeyError, IndexError, TypeError):
            raw_streaming = None
        if raw_streaming is not None and not (
            isinstance(raw_streaming, bool)
            or (isinstance(raw_streaming, int) and raw_streaming in (0, 1))
        ):
            streaming_problems.append(
                f"{name}: invalid is_streaming {raw_streaming!r} "
                f"(expected 0/1 or boolean, got {type(raw_streaming).__name__}; "
                "bool() coerces non-empty strings like 'false' to True)"
            )
        try:
            raw_headers = row["headers_template"]
        except (KeyError, IndexError, TypeError):
            raw_headers = None
        if raw_headers is not None and not (isinstance(raw_headers, str) and not raw_headers.strip()):
            try:
                parsed_headers = json.loads(raw_headers) if isinstance(raw_headers, str) else raw_headers
            except (json.JSONDecodeError, TypeError):
                headers_problems.append(
                    f"{name}: malformed headers_template JSON (expected a JSON object)"
                )
            else:
                if not isinstance(parsed_headers, dict):
                    headers_problems.append(
                        f"{name}: headers_template must be a JSON object, "
                        f"got {type(parsed_headers).__name__}"
                    )
        try:
            raw_is_active = row["is_active"]
        except (KeyError, IndexError, TypeError):
            raw_is_active = None
        if raw_is_active is not None and not (
            isinstance(raw_is_active, bool)
            or (isinstance(raw_is_active, int) and raw_is_active in (0, 1))
        ):
            is_active_problems.append(
                f"{name}: invalid is_active {raw_is_active!r} "
                f"(expected 0/1 or boolean, got {type(raw_is_active).__name__}; "
                "bool() coerces non-empty strings like 'false' to True)"
            )
    all_problems = problems + active_problems + streaming_problems + headers_problems + is_active_problems
    if all_problems:
        hints = []
        if problems:
            hints.append("fix the provider's models field in cognithor -i -> Provider Management -> Models "
                         "(or repair the JSON in the providers table)")
        if active_problems:
            hints.append("fix the provider's active_models JSON object "
                         "(e.g. {\"model-name\": true}) in cognithor -i -> Provider Management -> Models "
                         "or reactivate the provider, otherwise get_active_provider() skips it")
        if streaming_problems:
            hints.append(IS_STREAMING_HINT)
        if headers_problems:
            hints.append(HEADERS_ENTRY_HINT)
        if is_active_problems:
            hints.append(IS_ACTIVE_HINT)
        _add(WARN, "provider data", "; ".join(all_problems), "; ".join(hints))


def check_agents(agent_mgr, agent_app_mgr, tracker=None) -> None:
    agents = agent_mgr.list_agents()
    if not agents:
        _add(WARN, "agents", "none created",
             "cognithor -i -> Get started (guided setup) (creates an agent, links a model, enables basic apps)")
        return
    providers_by_name = None
    if tracker is not None:
        try:
            providers_by_name = {p.name: p for p in tracker.list_providers()}
        except Exception:  # noqa: BLE001 - best-effort cross-check
            providers_by_name = None
    for a in agents:
        apps = agent_app_mgr.list_enabled_agent_apps(a.agent_id) or []
        problems = []
        model_ref = getattr(a, "model_ref", None)
        model_ref_str = model_ref.strip() if isinstance(model_ref, str) else ""
        if model_ref is not None and not isinstance(model_ref, str):
            problems.append(f"malformed model_ref {model_ref!r} (expected provider::model)")
        elif not model_ref_str:
            problems.append("no model linked")
        elif model_ref != model_ref_str:
            problems.append(f"malformed model_ref {model_ref!r} (expected provider::model)")
        elif "::" not in model_ref_str:
            problems.append(f"malformed model_ref {model_ref!r} (expected provider::model)")
        else:
            prov_name, model_name = model_ref_str.split("::", 1)
            if (
                not prov_name.strip()
                or not model_name.strip()
                or prov_name != prov_name.strip()
                or model_name != model_name.strip()
            ):
                problems.append(f"malformed model_ref {model_ref!r} (expected provider::model)")
            elif providers_by_name is not None:
                prov = providers_by_name.get(prov_name)
                if prov is None:
                    problems.append(f"provider {prov_name!r} not found")
                else:
                    if getattr(prov, "is_active", True) is False:
                        problems.append(f"provider {prov_name!r} is inactive")
                    raw_models = getattr(prov, "models", None)
                    prov_models = _valid_model_names(raw_models)
                    if model_name not in prov_models:
                        problems.append(f"model {model_name!r} not registered on {prov_name!r}")
                    else:
                        active_models = getattr(prov, "active_models", None)
                        if isinstance(active_models, dict) and active_models.get(model_name) is False:
                            problems.append(f"model {model_name!r} is disabled on {prov_name!r}")
        ctx_win = getattr(a, "context_window", None)
        if isinstance(ctx_win, bool) or not isinstance(ctx_win, int):
            problems.append(f"invalid context_window {ctx_win!r}")
        elif ctx_win < 100_000:
            problems.append(f"small context_window {ctx_win}")
        max_past = getattr(a, "max_past_actions", None)
        if isinstance(max_past, bool) or not isinstance(max_past, int):
            problems.append(f"invalid max_past_actions {max_past!r}")
        elif max_past < 64:
            problems.append(f"small max_past_actions {max_past}")
        if not apps:
            problems.append("no apps enabled")
        installed = _installed_app_ids()
        if installed:
            app_ids = [getattr(item, "app_id", item) for item in apps]
            unknown = sorted({str(app_id) for app_id in app_ids
                              if isinstance(app_id, str) and app_id.strip()
                              and app_id.strip() not in installed})
            if unknown:
                problems.append("unknown app(s) " + ", ".join(unknown)
                                + " (not installed in apps/)")
        detail = (f"{a.name} ({a.agent_id}): ctx {ctx_win}, "
                  f"past {max_past}, apps {len(apps)}, "
                  f"model {model_ref_str or '-'}")
        if problems:
            hint = ("cognithor -i -> Agent Management -> edit the agent "
                    "(model, apps, 1M context, 128 past actions)")
            if any(p.startswith("unknown app(s)") for p in problems):
                hint += ("; disable/remove stale apps or reinstall to restore missing apps")
            _add(WARN, "agent", detail + " - " + ", ".join(problems), hint)
        else:
            _add(OK, "agent", detail)


def check_server(host: str, port: str) -> None:
    import json
    from urllib.error import HTTPError
    from urllib.request import urlopen

    port_num = _parse_valid_port(port)
    if port_num is None:
        _add(WARN, "server", f"skipped health check - invalid api_port {port!r}",
             "set a port between 1 and 65535 in cognithor -i -> Connection Info")
        return

    if host is not None and not isinstance(host, str):
        _add(WARN, "server",
             f"skipped health check - invalid api_host {host!r} (expected string host or IP, got {type(host).__name__})",
             "set a bare host or IP (e.g. 127.0.0.1 or 0.0.0.0) in cognithor -i -> Connection Info")
        return

    host_clean = str(host or "").strip()
    host_err = _invalid_api_host_reason(host_clean)
    if host_err:
        _add(WARN, "server", f"skipped health check - invalid api_host {host!r} ({host_err})",
             "set a bare host or IP (e.g. 127.0.0.1 or 0.0.0.0) in cognithor -i -> Connection Info")
        return
    connect_host = (
        "127.0.0.1" if host_clean in ("", "0.0.0.0", "::", "[::]") else host_clean
    )
    if ":" in connect_host and not (connect_host.startswith("[") and connect_host.endswith("]")):
        connect_host = f"[{connect_host}]"
    url = f"http://{connect_host}:{port_num}/health"
    try:
        with urlopen(url, timeout=2) as resp:  # noqa: S310 - local health endpoint
            raw_body = resp.read()
        try:
            body = json.loads(raw_body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            _add(WARN, "server", f"{url} returned non-JSON health payload",
                 "verify another service is not bound to this port")
            return
        if not isinstance(body, dict) or "status" not in body:
            _add(WARN, "server", f"{url} returned unexpected health payload",
                 "verify another service is not bound to this port")
            return
        status = body.get("status")
        if not isinstance(status, str) or status.strip().lower() != "healthy":
            _add(WARN, "server", f"{url} reported non-healthy status {status!r}",
                 "check the server logs or verify another service is not bound to this port")
            return
        version = body.get("version")
        ver_clean = version.strip() if isinstance(version, str) else ""
        ver_str = f" (v{ver_clean})" if ver_clean else ""
        _add(OK, "server", f"{url} -> {status.strip()}{ver_str}")
    except HTTPError as exc:
        _add(WARN, "server", f"{url} returned HTTP {exc.code}",
             "check the server logs or verify another service is not bound to this port")
    except Exception as exc:  # noqa: BLE001 - any failure means not reachable
        _add(WARN, "server", f"not reachable at {url} ({type(exc).__name__})",
             "start it: cognithor (or python -m cli_service.server); not needed for offline setup")


def _installed_app_ids() -> set[str]:
    """App ids with a handler in APPS_DIR (empty when the directory is unusable)."""
    try:
        entries = list(APPS_DIR.iterdir())
    except OSError:
        return set()
    return {d.name for d in entries
            if d.is_dir() and (d / "handler.py").exists()}


def check_apps() -> None:
    if not APPS_DIR.exists():
        _add(WARN, "apps", f"apps directory missing: {APPS_DIR}",
             "run from a checkout or reinstall the package")
        return
    if not APPS_DIR.is_dir():
        _add(WARN, "apps", f"apps path is not a directory: {APPS_DIR}",
             "remove the conflicting file or reinstall the package")
        return
    try:
        entries = list(APPS_DIR.iterdir())
    except OSError as exc:
        _add(WARN, "apps", f"apps directory unreadable ({type(exc).__name__}): {APPS_DIR}",
             "check directory permissions (e.g. chmod u+rx)")
        return
    n = len([d for d in entries
             if d.is_dir() and (d / "handler.py").exists()])
    _add(OK if n else WARN, "apps", f"{n} app(s) in {APPS_DIR}")


def cmd_doctor(use_encryption: bool | None = None) -> int:
    _results.clear()
    print("Cognithor doctor - read-only checks")
    print(f"  checkout: {PROJECT_ROOT}")
    print(f"  python:   {sys.executable}")
    print()

    check_python()
    check_data_dir()
    db_ok = check_databases()
    check_encryption_driver()
    check_bootstrap_credential()
    check_apps()

    if db_ok and DB_PATH.exists():
        if use_encryption is None:
            try:
                from cli_service.server import detect_db_encryption
                use_encryption = detect_db_encryption()
            except Exception as exc:  # noqa: BLE001 - report, never crash
                _add(FAIL, "encryption", f"cannot determine the DB mode: {exc}",
                     "check the data dir / COGNITHOR_DB_KEY")
                use_encryption = False
        _add(OK, "db mode", "encrypted" if use_encryption else "plain-text")
        try:
            _svc, config_mgr, tracker, agent_mgr, agent_app_mgr = _open_services(use_encryption)
        except Exception as exc:  # noqa: BLE001 - a doctor must not crash
            _add(FAIL, "database", f"cannot open the databases: {exc}",
                 "check the bootstrap credential / COGNITHOR_DB_KEY / file permissions")
        else:
            host, port = check_api_config(config_mgr)
            raw_host = config_mgr.get_all_config().get("api_host")
            server_host = raw_host if raw_host is not None and not isinstance(raw_host, str) else host
            check_provider_models_column(_svc)
            try:
                check_providers(tracker)
            except Exception as exc:  # noqa: BLE001
                _add(FAIL, "providers", f"cannot read providers: {exc}")
            try:
                check_agents(agent_mgr, agent_app_mgr, tracker=tracker)
            except Exception as exc:  # noqa: BLE001
                _add(FAIL, "agents", f"cannot read agents: {exc}")
            check_server(server_host, port)
    else:
        if any(p.exists() for p in DB_FILES):
            print("  (DB-backed checks skipped - database failed validation; "
                  "fix the [FAIL] databases line above)")
        else:
            print("  (DB-backed checks skipped - no database yet; "
                  "run: cognithor --init)")

    counts = {lvl: sum(1 for r in _results if r[0] == lvl) for lvl in (OK, WARN, FAIL)}
    print()
    print(f"Summary: {counts[OK]} ok, {counts[WARN]} warning(s), {counts[FAIL]} failure(s)")
    if counts[FAIL]:
        print("Doctor found failures - fix the [FAIL] lines above, then re-run.")
        return 1
    if counts[WARN]:
        print("No failures. Warnings are optional improvements or a server that is simply not running.")
    else:
        print("Everything looks good.")
    return 0

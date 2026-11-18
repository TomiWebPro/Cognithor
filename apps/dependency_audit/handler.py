"""dependency_audit — deterministic offline advisory dependency-hygiene gate.

Parses a capped manifest/lockfile (requirements.txt, ``[project.dependencies]``
or a package.json ``dependencies`` map) or a structured ``deps_json`` list and
applies fixed high-signal heuristics: unpinned/wildcard versions, missing upper
bounds, direct VCS/URL/file refs, prereleases, duplicate normalized names with
conflicting versions, license allow/deny policy and caller-supplied risky names.

Emits capped severity findings, counts, a ``clean`` flag and ready-to-paste
``web_search``/``fetch_url`` verification + ``change_scorecard`` params. It is
strictly advisory: it never fabricates a CVE, compromise claim or advisory —
real verification is handed to the existing network apps.

Named manifests are tab-authoritative (stored in this app's own tab via
``_update_tabs``); ``state_json`` seeds/transplants. Deterministic, stdlib-only,
no file/shell/network I/O, no execution, no new shared helper. Only
core.app.app_manager.AppHandler and apps._lib.* are imported.
"""
from __future__ import annotations

import json
import re
from typing import Optional

from apps._lib.interface import build_interface
from apps._lib.output import truncate_lines
from core.app.app_manager import AppHandler

_APP_ID = "dependency_audit"

_DEFAULT_MAX_DEPS = 60
_MAX_DEPS = 120
_DEFAULT_MAX_FINDINGS = 30
_MAX_FINDINGS = 60
_DEFAULT_MAX_CHARS = 200
_MAX_CHARS = 500
_INTERFACE_MAX_LINES = 50
_INTERFACE_MAX_CHARS = 6_000
_MAX_MANIFESTS = 20
_MAX_TEXT_LINES = 600
_MAX_TABS = 200  # late-opened self-tabs must survive a busy agent's tab list

_SEVERITY_ORDER = {"high": 0, "medium": 1, "low": 2}

# Narrow, honest built-in typosquat heuristic: a common package name whose
# letters were replaced by look-alike digits/symbols. No CVE/advisory data.
_CONFUSABLES = str.maketrans({"0": "o", "1": "l", "3": "e", "5": "s", "@": "a"})
_POPULAR = {
    "requests", "django", "flask", "numpy", "pandas", "selenium", "pytest",
    "urllib3", "setuptools", "cryptography", "pillow", "scipy", "boto3",
    "react", "express", "lodash", "axios", "beautifulsoup4", "click",
}

_LINE_RE = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)(?:\[[^\]]*\])?\s*(.*)$")
_QUOTED_RE = re.compile(r'^["\'](.+?)["\']\s*,?$')
_NODE_PAIR_RE = re.compile(r'"([^"]+)"\s*:\s*"([^"]*)"')
_PRERELEASE_RE = re.compile(r"(?:a|b|rc|alpha|beta|dev)\d+\b", re.I)
_NO_UPPER_RE = re.compile(r"^\s*(?:>=|~=|~|>)\s*[^,;<\s]+")
_DIRECT_RE = re.compile(r"^(?:git\+|git@|https?://|file:|svn\+|hg\+)", re.I)


def _coerce_int(value, default: int, lo: int, hi: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = default
    return max(lo, min(hi, n))


def _cap(text, max_chars: int) -> tuple[str, bool]:
    s = "" if text is None else str(text)
    if len(s) <= max_chars:
        return s, False
    return s[:max_chars], True


def _as_bool(value, default: bool = True) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "on")
    return bool(value)


def _app_config_from(params: dict, handler: Optional[AppHandler] = None) -> dict:
    cfg = params.get("_app_config")
    if isinstance(cfg, dict):
        return cfg
    if handler is not None:
        try:
            loaded = handler.ctx.get_app_config(params.get("agent_id", ""), _APP_ID)
            if isinstance(loaded, dict):
                return loaded
        except Exception:
            pass
    return {}


def _json_hint(obj: dict, max_chars: int) -> str:
    return _cap(json.dumps(obj, ensure_ascii=False, separators=(",", ":")), max_chars)[0]


def _norm_name(name) -> str:
    return re.sub(r"[-_.]+", "-", str(name or "").strip().lower()).strip("-")


def _parse_json_obj(raw) -> dict:
    if not raw:
        return {}
    try:
        data = json.loads(raw) if isinstance(raw, str) else raw
    except (ValueError, TypeError):
        raise ValueError("invalid JSON object")
    if not isinstance(data, dict):
        raise ValueError("expected a JSON object")
    return data


# ---------------------------------------------------------------------------
# Dependency decoding (deterministic, bounded)
# ---------------------------------------------------------------------------

def _dep(name, version="", license_name="", ecosystem="") -> dict:
    return {"name": str(name or "").strip(), "version": str(version or "").strip(),
            "license": str(license_name or "").strip(), "ecosystem": str(ecosystem or "")}


def _decode_deps_json(raw, max_deps: int, max_chars: int) -> tuple[list[dict], bool]:
    """Accept a JSON string/list of dep objects, a name->version map or strings."""
    if raw in (None, ""):
        data = []
    elif isinstance(raw, str):
        try:
            data = json.loads(raw)
        except (ValueError, TypeError) as e:
            raise ValueError(f"invalid deps_json: {e}")
    elif isinstance(raw, (list, tuple, dict)):
        data = raw
    else:
        raise ValueError("deps_json must be a list, object, or JSON string")

    rows: list[tuple] = []
    if isinstance(data, dict) and isinstance(data.get("deps"), list):
        data = data.get("deps")
    if isinstance(data, dict):
        for key, value in data.items():
            if isinstance(value, dict):
                rows.append((key, value.get("version", ""), value.get("license", ""),
                             value.get("ecosystem", "")))
            else:
                rows.append((key, value, "", ""))
    elif isinstance(data, (list, tuple)):
        for item in data:
            if isinstance(item, dict):
                rows.append((item.get("name", ""), item.get("version", ""),
                             item.get("license", ""), item.get("ecosystem", "")))
            elif isinstance(item, (list, tuple)) and len(item) >= 2:
                rows.append((item[0], item[1], "", ""))
            elif isinstance(item, str):
                m = _LINE_RE.match(item.strip())
                if m:
                    rows.append((m.group(1), m.group(2), "", ""))
                else:
                    rows.append((item, "", "", ""))
            else:
                raise ValueError("every deps_json row must be an object or string")
    else:
        raise ValueError("deps_json must be a list or object")

    char_capped = False
    out: list[dict] = []
    for name, version, license_name, eco in rows:
        name, c1 = _cap(name, max_chars)
        version, c2 = _cap(version, max_chars)
        license_name, c3 = _cap(license_name, max_chars)
        char_capped = char_capped or c1 or c2 or c3
        if not str(name).strip():
            raise ValueError("every dependency needs a name")
        out.append(_dep(name, version, license_name, eco))
        if len(out) >= max_deps:
            break
    return out, bool(char_capped or len(rows) > max_deps)


def _extract_block(text: str, key: str) -> str:
    """Return the balanced {...} body of a `"<key>": {...}` JSON block."""
    m = re.search(r'"' + re.escape(key) + r'"\s*:\s*\{', text)
    if not m:
        return ""
    start = m.end() - 1
    depth = 0
    in_str = False
    escaped = False
    for idx in range(start, min(len(text), start + 40_000)):
        ch = text[idx]
        if in_str:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return text[start + 1:idx]
    return text[start + 1:start + 40_000]


def _parse_python_text(text: str, max_deps: int, max_chars: int) -> tuple[list[dict], bool]:
    out: list[dict] = []
    char_capped = False
    lines = text.splitlines()[:_MAX_TEXT_LINES]
    line_capped = len(text.splitlines()) > _MAX_TEXT_LINES
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith(("-r", "-c", "-e", "-f", "-i", "--")):
            continue
        line = re.split(r"\s+#", line, 1)[0].strip()
        quoted = _QUOTED_RE.match(line)
        if quoted:
            line = quoted.group(1).strip()
        spec = line.split(";", 1)[0].strip()
        # Bare PEP 508 direct reference ("git+https://.../pkg.git", "file:...")
        # with no leading package name: keep the whole ref and derive a name.
        if _DIRECT_RE.match(spec):
            egg = re.search(r"[#&]egg=([A-Za-z0-9._-]+)", spec)
            if egg:
                ref_name = egg.group(1)
            else:
                tail = re.split(r"[?#]", spec)[0].rstrip("/").split("/")[-1]
                ref_name = re.sub(r"\.git$", "", tail, flags=re.I)
            name, c1 = _cap(ref_name or "direct-ref", max_chars)
            version, c2 = _cap(spec, max_chars)
        else:
            m = _LINE_RE.match(spec)
            if not m:
                continue
            name = m.group(1)
            version = m.group(2).strip()
            if version.startswith("@"):
                version = version[1:].strip()
            name, c1 = _cap(name, max_chars)
            version, c2 = _cap(version, max_chars)
        char_capped = char_capped or c1 or c2
        out.append(_dep(name, version, "", "python"))
        if len(out) >= max_deps:
            break
    return out, bool(char_capped or line_capped or len(out) >= max_deps)


def _parse_node_text(text: str, max_deps: int, max_chars: int) -> tuple[list[dict], bool]:
    out: list[dict] = []
    char_capped = False
    for key in ("dependencies", "devDependencies"):
        for raw_name, raw_version in _NODE_PAIR_RE.findall(_extract_block(text, key)):
            name, c1 = _cap(raw_name, max_chars)
            version, c2 = _cap(raw_version, max_chars)
            char_capped = char_capped or c1 or c2
            out.append(_dep(name, version, "", "node"))
            if len(out) >= max_deps:
                return out, bool(char_capped or len(out) >= max_deps)
    return out, char_capped


def _parse_deps_text(text: str, ecosystem: str, max_deps: int,
                     max_chars: int) -> tuple[list[dict], bool]:
    if ecosystem not in ("auto", "python", "node"):
        raise ValueError("ecosystem must be auto|python|node")
    if ecosystem == "python":
        return _parse_python_text(text, max_deps, max_chars)
    if ecosystem == "node":
        return _parse_node_text(text, max_deps, max_chars)
    py, py_cap = _parse_python_text(text, max_deps, max_chars)
    node, node_cap = _parse_node_text(text, max_deps, max_chars)
    # auto: the table with more matches wins (ties -> python).
    chosen, capped = (node, node_cap) if len(node) > len(py) else (py, py_cap or bool(node))
    return chosen, bool(capped or py_cap or node_cap)


# ---------------------------------------------------------------------------
# Hygiene checks (fixed, advisory — never a fabricated advisory)
# ---------------------------------------------------------------------------

def _verify_params(name: str, version: str, max_chars: int) -> str:
    query = f"{name} {version} security advisory".strip()
    return _json_hint(
        {"command": "execute", "app_id": "web_search",
         "action": {"query": query, "max_results": 5}},
        max_chars,
    )


def _check(deps: list[dict], policy: dict, advisory: dict,
           max_findings: int, max_chars: int) -> dict:
    require_pinned = _as_bool(policy.get("require_pinned"), False)
    ban_direct = _as_bool(policy.get("ban_direct_refs"), False)
    allow = {str(x).strip().lower() for x in (policy.get("licenses_allow") or []) if str(x).strip()}
    deny = {str(x).strip().lower() for x in (policy.get("licenses_deny") or []) if str(x).strip()}

    risky_names = {_norm_name(x) for x in (advisory.get("risky_names") or [])}
    risky_prefixes = tuple(_norm_name(x) for x in (advisory.get("risky_prefixes") or []) if str(x).strip())
    notes = advisory.get("notes") if isinstance(advisory.get("notes"), dict) else {}

    findings: list[dict] = []
    unpinned: list[str] = []
    direct_refs: list[str] = []
    risky: list[str] = []
    license_issues: list[dict] = []
    char_capped = False

    def add(name, version, issue, severity, reason):
        nonlocal char_capped
        name, c1 = _cap(name, max_chars)
        version, c2 = _cap(version, max_chars)
        reason, c3 = _cap(reason, max_chars)
        char_capped = char_capped or c1 or c2 or c3
        findings.append({
            "name": name, "version": version, "issue": issue,
            "severity": severity, "reason": reason,
            "verify_hint": _verify_params(name, version, max_chars),
        })

    # Duplicate / aliased names with conflicting versions (one finding per name).
    by_name: dict[str, list[str]] = {}
    for dep in deps:
        by_name.setdefault(_norm_name(dep["name"]), []).append(dep["version"])
    for norm, versions in by_name.items():
        distinct = sorted(set(v for v in versions if v))
        if len(distinct) > 1:
            add(norm, ", ".join(distinct), "duplicate_version", "medium",
                "duplicate/aliased names resolve to conflicting versions")

    for dep in deps:
        name = dep["name"]
        version = dep["version"]
        license_name = dep["license"]
        norm = _norm_name(name)

        # Direct VCS/URL/file reference (checked before version hygiene).
        if _DIRECT_RE.match(version) or version.lower().endswith(".git"):
            add(name, version, "direct_ref",
                "high" if ban_direct else "medium",
                "direct VCS/URL/file reference — not reproducible"
                + (" (banned by policy)" if ban_direct else ""))
            direct_refs.append(name)
        elif (not version or version in ("*", "latest", "x", "X", "*.*")
              or _NO_UPPER_RE.match(version)):
            why = ("no version pinned" if not version else
                   f"version '{version}' has no upper bound / is a wildcard")
            add(name, version, "unpinned", "high" if require_pinned else "medium",
                why + (" (require_pinned)" if require_pinned else ""))
            unpinned.append(name)
        elif _PRERELEASE_RE.search(version):
            add(name, version, "prerelease", "low",
                "prerelease pin — unstable for production")

        # Caller-supplied risky list / prefix, or narrow built-in typo heuristic.
        note = ""
        matched = norm in risky_names
        if matched and isinstance(notes.get(name), str):
            note = notes[name]
        if not matched and risky_prefixes:
            matched = norm.startswith(risky_prefixes)
            if matched and isinstance(notes.get(name), str):
                note = notes[name]
        builtin = ""
        if not matched:
            substituted = norm.translate(_CONFUSABLES)
            if substituted != norm and substituted in _POPULAR:
                matched = True
                builtin = f"resembles '{substituted}' — verify spelling online"
        if matched:
            add(name, version, "risky_name", "high",
                (note or builtin or "name matches caller advisory list")
                + " (advisory — verify, not a verdict)")
            risky.append(name)

        # License policy.
        lic = str(license_name).strip().lower()
        if lic and lic in deny:
            add(name, version, "license_denied", "high",
                f"license '{license_name}' is deny-listed")
            license_issues.append({"name": name, "license": license_name,
                                   "reason": "deny-listed"})
        elif allow and not lic:
            add(name, version, "license_missing", "medium",
                "license not declared while an allow-list is configured")
            license_issues.append({"name": name, "license": "",
                                   "reason": "license not declared"})
        elif allow and lic not in allow:
            add(name, version, "license_not_allowed", "high",
                f"license '{license_name}' not in allow-list")
            license_issues.append({"name": name, "license": license_name,
                                   "reason": "not in allow-list"})

    findings.sort(key=lambda r: (_SEVERITY_ORDER.get(r["severity"], 9), r["name"]))
    counts = {"high": 0, "medium": 0, "low": 0}
    for row in findings:
        counts[row["severity"]] = counts.get(row["severity"], 0) + 1
    rows_trunc = len(findings) > max_findings
    capped_rows = findings[:max_findings]
    return {
        "findings": capped_rows,
        "unpinned": unpinned[:max_findings],
        "direct_refs": direct_refs[:max_findings],
        "risky_names": risky[:max_findings],
        "license_issues": license_issues[:max_findings],
        "counts": counts,
        "total_findings": len(findings),
        "truncated": bool(rows_trunc or char_capped),
    }


def _scorecard_hint(clean: bool, findings: list[dict], max_chars: int) -> str:
    blockers = [f"{r['name']} ({r['issue']})" for r in findings
                if r.get("severity") == "high"][:8]
    return _json_hint({
        "command": "execute", "app_id": "change_scorecard",
        "action": {"op": "score", "results": {
            "dependency_audit": {"ok": clean, "clean": clean, "detail": {
                "finding_count": len(findings),
                "blockers": blockers,
            }},
        }},
    }, max_chars * 3)


# ---------------------------------------------------------------------------
# Tab-authoritative state
# ---------------------------------------------------------------------------

def _field(rec, name: str, default=None):
    if isinstance(rec, dict):
        return rec.get(name, default)
    try:
        if name in rec.keys():
            return rec[name]
    except Exception:
        pass
    return getattr(rec, name, default)


def _normalise_tab(rec) -> dict:
    params = {}
    raw_params = _field(rec, "params")
    if raw_params:
        try:
            params = json.loads(raw_params) or {}
        except (ValueError, TypeError):
            params = {}
    if not isinstance(params, dict):
        params = {}
    return {
        "app_id": str(_field(rec, "app_id") or ""),
        "tab_label": str(_field(rec, "tab_label") or "") or None,
        "params": params,
    }


def _live_tabs(ctx, agent_id: str, max_tabs: int = _MAX_TABS) -> list[dict]:
    if not agent_id:
        return []
    list_tabs = getattr(ctx, "list_open_tabs", None)
    if callable(list_tabs):
        try:
            rows = list_tabs(agent_id, max_tabs=max_tabs)
            if isinstance(rows, list):
                return [_normalise_tab(r) for r in rows]
        except Exception:
            pass
    mgr = getattr(ctx, "_agent_app_mgr", None)
    finder = getattr(mgr, "list_open_apps", None)
    records = None
    if callable(finder):
        try:
            records = finder(agent_id)
        except Exception:
            records = None
    if records is None:
        query = getattr(getattr(mgr, "_svc", None), "query", None)
        if callable(query):
            try:
                records = query(
                    "SELECT app_id, tab_label, params FROM agent_open_apps "
                    "WHERE agent_id = ? ORDER BY opened_at LIMIT ?",
                    (agent_id, max_tabs),
                )
            except Exception:
                records = None
    return [_normalise_tab(r) for r in (records or [])]


def _parse_state(raw) -> Optional[dict]:
    if not raw:
        return None
    try:
        data = json.loads(raw) if isinstance(raw, str) else raw
    except (ValueError, TypeError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get("manifests"), dict):
        return None
    return data


def _state_from(params: dict, handler: Optional[AppHandler]) -> dict:
    seeded = _parse_state(params.get("state_json"))
    if seeded is not None:
        return seeded
    agent_id = str(params.get("agent_id") or "")
    tab_label = params.get("_tab_label") or params.get("tab_label")
    for tab in _live_tabs(getattr(handler, "ctx", None) if handler else None, agent_id):
        if tab.get("app_id") == _APP_ID and (not tab_label or tab.get("tab_label") == tab_label):
            found = _parse_state(tab["params"].get("state_json"))
            if found is not None:
                return found
    return {"manifests": {}, "current": ""}


def _state_json(state: dict) -> str:
    return json.dumps(state, ensure_ascii=False, separators=(",", ":"))


def _empty_result(op: str, name: str = "") -> dict:
    return {
        "success": True, "op": op, "manifest_name": name,
        "dep_count": 0, "finding_count": 0,
        "high": 0, "medium": 0, "low": 0, "clean": True,
        "findings": [], "unpinned": [], "direct_refs": [], "risky_names": [],
        "license_issues": [], "verify_hint": "", "scorecard_hint": "",
        "manifest_names": [], "truncated": False,
    }


def _fail(error: str, op: str = "audit", name: str = "") -> dict:
    result = _empty_result(op, name)
    result["success"] = False
    result["clean"] = False
    result["error"] = str(error)
    result["past_action_summary"] = f"dependency_audit failed: {error}"
    return result


# ---------------------------------------------------------------------------
# Scoring
# ---------------------------------------------------------------------------

def _score_deps(deps: list[dict], dep_capped: bool, policy: dict, advisory: dict,
                max_findings: int, max_chars: int, manifest_name: str = "") -> dict:
    scored = _check(deps, policy, advisory, max_findings, max_chars)
    findings = scored["findings"]
    counts = scored["counts"]
    clean = scored["total_findings"] == 0
    top = findings[0] if findings else None
    out = _empty_result("audit", manifest_name)
    out.update({
        "op": "audit",
        "dep_count": len(deps),
        "finding_count": len(findings),
        "high": counts["high"], "medium": counts["medium"], "low": counts["low"],
        "clean": clean,
        "findings": findings,
        "unpinned": scored["unpinned"],
        "direct_refs": scored["direct_refs"],
        "risky_names": scored["risky_names"],
        "license_issues": scored["license_issues"],
        "verify_hint": _verify_params(top["name"], top["version"], max_chars) if top else "",
        "scorecard_hint": _scorecard_hint(clean, findings, max_chars),
        "truncated": bool(dep_capped or scored["truncated"]),
    })
    if clean:
        out["next_action"] = _cap(
            "no hygiene findings; verify versions online with web_search before shipping.",
            max_chars * 2,
        )[0]
    else:
        out["next_action"] = _cap(
            f"{scored['total_findings']} finding(s) — paste verify_hint into "
            f"web_search/fetch_url to confirm the top item, then scorecard_hint.",
            max_chars * 2,
        )[0]
    out["past_action_summary"] = (
        f"dependency_audit: audit -> deps={len(deps)} findings={scored['total_findings']} "
        f"high={counts['high']} clean={str(clean).lower()}"
        + (" (truncated)" if out["truncated"] else "")
    )
    return out


def _build_result(params: dict, cfg: dict, handler: Optional[AppHandler]) -> tuple[dict, dict]:
    """Return (result, state_to_store). Raises ValueError on bad input."""
    eco_cfg = str(cfg.get("ecosystem") or "auto").strip().lower()
    ecosystem = str(params.get("ecosystem") or eco_cfg).strip().lower()
    max_deps = _coerce_int(params.get("max_deps", cfg.get("max_deps", _DEFAULT_MAX_DEPS)),
                           _DEFAULT_MAX_DEPS, 1, _MAX_DEPS)
    max_findings = _coerce_int(params.get("max_findings", cfg.get("max_findings", _DEFAULT_MAX_FINDINGS)),
                               _DEFAULT_MAX_FINDINGS, 1, _MAX_FINDINGS)
    max_chars = _coerce_int(params.get("max_chars", cfg.get("max_chars", _DEFAULT_MAX_CHARS)),
                            _DEFAULT_MAX_CHARS, 1, _MAX_CHARS)

    policy = _parse_json_obj(params.get("policy_json") or "{}")
    advisory = _parse_json_obj(params.get("advisory_json") or "{}")
    state = _state_from(params, handler)
    name = str(params.get("name") or state.get("current") or "").strip()[:64]
    op = str(params.get("op") or "audit").strip().lower()
    state_to_store = state

    if op == "clear":
        result = _empty_result("clear")
        result["past_action_summary"] = "dependency_audit: cleared manifest registry"
        state_to_store = {"manifests": {}, "current": ""}
        return result, state_to_store

    if op == "list":
        result = _empty_result("list")
        result["manifest_names"] = sorted(state["manifests"])
        result["manifest_name"] = str(state.get("current") or "")
        result["next_action"] = "set a manifest, then run to score it."
        result["past_action_summary"] = (
            f"dependency_audit: list -> {len(state['manifests'])} manifest(s)"
        )
        return result, state_to_store

    if op == "set":
        manifest = _parse_json_obj(params.get("manifest"))
        mname = str(manifest.get("name") or name or "default").strip()[:64] or "default"
        raw_deps = manifest.get("deps", [])
        text = manifest.get("text", "")
        deps, _ = _decode_deps_json(raw_deps, max_deps, max_chars)
        if not deps and text:
            deps, _ = _parse_deps_text(str(text), ecosystem, max_deps, max_chars)
        if not deps:
            raise ValueError("set needs manifest.deps or manifest.text with at least one dependency")
        manifests = dict(state["manifests"])
        manifests[mname] = {"name": mname, "deps": deps, "text": _cap(str(text), max_chars * 10)[0]}
        if len(manifests) > _MAX_MANIFESTS:
            manifests = dict(sorted(manifests.items())[-_MAX_MANIFESTS:])
        state_to_store = {"manifests": manifests, "current": mname}
        result = _empty_result("set", mname)
        result["dep_count"] = len(deps)
        result["manifest_names"] = sorted(manifests)
        result["next_action"] = "manifest stored — execute run with no inputs to score it."
        result["past_action_summary"] = f"dependency_audit: set '{mname}' deps={len(deps)}"
        return result, state_to_store

    if op == "run":
        target = name or str(state.get("current") or "")
        record = state["manifests"].get(target)
        if record is None:
            raise ValueError(f"no stored manifest '{target}' — set one first")
        deps, dep_capped = _decode_deps_json(record.get("deps", []), max_deps, max_chars)
        if not deps and record.get("text"):
            deps, dep_capped = _parse_deps_text(str(record["text"]), ecosystem, max_deps, max_chars)
        if not deps:
            raise ValueError(f"stored manifest '{target}' has no dependencies")
        result = _score_deps(deps, dep_capped, policy, advisory, max_findings, max_chars, target)
        result["op"] = "run"
        result["manifest_names"] = sorted(state["manifests"])
        result["past_action_summary"] = result["past_action_summary"].replace(
            "dependency_audit: audit", f"dependency_audit: run '{target}'", 1)
        return result, state_to_store

    if op != "audit":
        raise ValueError("unknown op (want audit|set|run|list|clear)")

    # audit: score supplied deps_json / deps_text (no state mutation).
    deps = []
    dep_capped = False
    has_json = params.get("deps_json") not in (None, "")
    has_text = bool(params.get("deps_text"))
    if has_json:
        deps, dep_capped = _decode_deps_json(params.get("deps_json"), max_deps, max_chars)
    if has_text:
        text_deps, text_capped = _parse_deps_text(
            str(params.get("deps_text")), ecosystem, max_deps, max_chars)
        if has_json and text_deps and not deps:
            deps = text_deps
        elif has_json and text_deps:
            # Both supplied: treat as a union, deduped by normalized name.
            seen = {_norm_name(d["name"]) for d in deps}
            for d in text_deps:
                if _norm_name(d["name"]) not in seen:
                    deps.append(d)
                    seen.add(_norm_name(d["name"]))
        elif text_deps:
            deps = text_deps
        dep_capped = dep_capped or text_capped
    deps = deps[:max_deps]
    if not deps:
        raise ValueError("no dependencies parsed — supply deps_text or deps_json")
    return _score_deps(deps, dep_capped or len(deps) >= max_deps,
                       policy, advisory, max_findings, max_chars), state_to_store


# ---------------------------------------------------------------------------
# Interface / handler
# ---------------------------------------------------------------------------

def generate_dependency_audit_interface(
    params: dict, tab_label: Optional[str] = None, result: Optional[dict] = None,
) -> str:
    if result is None:
        result = params.get("result") or params.get("last_result")

    def success_lines(res: dict):
        lines = [
            f"  Deps: {res.get('dep_count', 0)}  Findings: {res.get('finding_count', 0)}  "
            f"High: {res.get('high', 0)}  Med: {res.get('medium', 0)}  "
            f"Low: {res.get('low', 0)}  Clean: {'yes' if res.get('clean') else 'no'}",
        ]
        if res.get("manifest_name"):
            lines.append(f"  Manifest: {res.get('manifest_name')}")
        for row in res.get("findings", [])[:8]:
            lines.append(
                f"  {row.get('severity', '')} {row.get('name', '')} "
                f"{row.get('version', '')} — {row.get('issue', '')} "
                f"({row.get('reason', '')})"
            )
        if res.get("op") in ("set", "list", "clear"):
            lines.append(f"  Manifests: {', '.join(res.get('manifest_names', [])) or '(none)'}")
        hint = res.get("verify_hint") or res.get("next_action")
        if hint:
            lines.append(f"  Next: {str(hint)[:220]}")
        if res.get("truncated"):
            lines.append("  (capped: deps/findings/rows/chars)")
        return lines

    interface = build_interface(
        _APP_ID,
        tab_label,
        [],
        result,
        success_lines,
        'Not executed yet. Execute with {"deps_text":"..."} or {"deps_json":[{...}]}.',
    )
    capped, _, _, _ = truncate_lines(
        interface, max_lines=_INTERFACE_MAX_LINES, max_chars=_INTERFACE_MAX_CHARS,
    )
    return capped


class DependencyAuditHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_dependency_audit_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        cfg = _app_config_from(params, self)
        op = str(params.get("op") or "audit").strip().lower()
        name = str(params.get("name") or "").strip()[:64]
        try:
            result, state = _build_result(params, cfg, self)
        except Exception as e:
            result = _fail(str(e), op, name)
            state = _state_from(params, self)

        result["agent_id"] = str(params.get("agent_id") or "")
        result["state_json"] = _state_json(state)

        tab_label = params.get("_tab_label") or params.get("tab_label")
        if tab_label:
            stored = {k: v for k, v in result.items() if not k.startswith("_")}
            tab_params = {
                "result": stored,
                "name": result.get("manifest_name") or name,
                "agent_id": params.get("agent_id", ""),
                "state_json": _state_json(state),
            }
            result["_update_tabs"] = [{
                "app_id": _APP_ID,
                "tab_label": tab_label,
                "params": tab_params,
            }]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        if result.get("past_action_summary"):
            return result["past_action_summary"]
        if not result.get("success"):
            return f"dependency_audit failed: {result.get('error', 'unknown error')}"
        return (
            f"dependency_audit: {result.get('op', 'audit')} -> "
            f"deps={result.get('dep_count', 0)} findings={result.get('finding_count', 0)} "
            f"high={result.get('high', 0)} clean={str(result.get('clean', False)).lower()}"
        )

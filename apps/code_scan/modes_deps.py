from __future__ import annotations
"""code_scan modes_deps: _norm_name
_parse_requirements
run_deps (split from handler.py, issue #349)."""
import ast, fnmatch, glob, json, math, os, re, sys, time
from collections import Counter
from typing import Optional
from apps._lib.output import truncate_text, truncate_lines
from apps._lib.path_guard import path_error_result, resolve_fs_path

from apps.code_scan._shared import *  # noqa: F401,F403

def _norm_name(n): return re.sub(r"[-_.]+", "-", str(n)).strip().lower()
def _parse_requirements(text, max_deps):
    out = []
    for raw in text.splitlines()[:MAX_LINES]:
        line = raw.strip()
        if not line or line.startswith(("#", "-r", "-c", "-e", "-f", "-i", "--")): continue
        line = re.split(r"\s+#", line, 1)[0].strip().strip("'\"")
        spec = line.split(";", 1)[0].strip()
        if _RE_DIRECT.match(spec):
            egg = re.search(r"[#&]egg=([A-Za-z0-9._-]+)", spec)
            name = egg.group(1) if egg else re.sub(r"\.git$", "", re.split(r"[?#]", spec)[0].rstrip("/").split("/")[-1], flags=re.I) or "direct-ref"
            out.append({"name": name, "version": spec, "license": ""})
        else:
            m = _RE_DEP_LINE.match(spec)
            if not m: continue
            ver = m.group(2).strip()
            if ver.startswith("@"): ver = ver[1:].strip()
            out.append({"name": m.group(1), "version": ver, "license": ""})
        if len(out) >= max_deps: break
    return out
def run_deps(params, cfg, mfiles, mf, mc, floor, fail_on):
    rules = _parse_obj(params.get("rules")) or {}
    cfgm = rules if isinstance(rules, dict) else {}
    deps = [d for d in _parse_list(cfgm.get("deps")) if isinstance(d, dict)]
    for d in _parse_list(params.get("sources_json")):
        if isinstance(d, dict) and d.get("name"): deps.append(d)
    if params.get("text"):
        deps.extend(_parse_requirements(str(params["text"]), HARD_MAX_FIND))
    if not deps:
        return _fail("no dependencies supplied (pass text, sources_json or rules.deps)", "deps")
    policy = cfgm.get("policy") if isinstance(cfgm.get("policy"), dict) else {}
    advisory = cfgm.get("advisory") if isinstance(cfgm.get("advisory"), dict) else {}
    require_pin = _as_bool(policy.get("require_pinned"), False)
    ban_direct = _as_bool(policy.get("ban_direct_refs"), False)
    allow = {str(x).lower() for x in (policy.get("licenses_allow") or [])}
    deny = {str(x).lower() for x in (policy.get("licenses_deny") or [])}
    risky = {_norm_name(x) for x in (advisory.get("risky_names") or [])}
    risky_pre = tuple(_norm_name(x) for x in (advisory.get("risky_prefixes") or []))
    notes = advisory.get("notes") if isinstance(advisory.get("notes"), dict) else {}
    findings, by_name = [], {}
    for d in deps:
        name = _capstr(d.get("name", ""), mc); ver = _capstr(d.get("version", ""), mc)
        lic = str(d.get("license", "")).strip()
        by_name.setdefault(_norm_name(name), []).append(ver)
        if _RE_DIRECT.match(ver) or ver.lower().endswith(".git"):
            sev, issue = ("high" if ban_direct else "medium"), "direct_ref"
            reason = "direct VCS/URL/file reference - not reproducible"
        elif not ver or ver in ("*", "latest", "x", "X", "*.*") or _RE_NO_UPPER.match(ver):
            sev, issue = ("high" if require_pin else "medium"), "unpinned"
            reason = "no version pinned" if not ver else f"version '{ver}' has no upper bound / is a wildcard"
        elif _RE_PRERELEASE.search(ver):
            sev, issue, reason = "low", "prerelease", "prerelease pin - unstable for production"
        else:
            sev = issue = reason = ""
        if issue:
            findings.append(_finding(severity=sev, rule=issue, file="", line=0, symbol=name,
                                     version=ver, message=f"{name} {ver}: {reason}", reason=reason))
        if _norm_name(name) in risky or (risky_pre and _norm_name(name).startswith(risky_pre)):
            note = notes.get(name, "name matches caller advisory list")
            findings.append(_finding(severity="high", rule="risky_name", file="", line=0, symbol=name,
                                     message=f"{name}: {note}", reason=note + " (advisory - verify)"))
        else:
            sub = _norm_name(name).translate(_CONFUSABLES)
            if sub != _norm_name(name) and sub in _POPULAR:
                findings.append(_finding(severity="high", rule="risky_name", file="", line=0, symbol=name,
                                         message=f"{name} resembles '{sub}' - verify spelling",
                                         reason="confusable-name typo heuristic (advisory - verify)"))
        low = lic.lower()
        if low and low in deny:
            findings.append(_finding(severity="high", rule="license_denied", file="", line=0, symbol=name,
                                     message=f"license '{lic}' is deny-listed", reason="deny-listed license"))
        elif allow and not low:
            findings.append(_finding(severity="medium", rule="license_missing", file="", line=0, symbol=name,
                                     message="license not declared while allow-list configured", reason="license not declared"))
        elif allow and low not in allow:
            findings.append(_finding(severity="high", rule="license_not_allowed", file="", line=0, symbol=name,
                                     message=f"license '{lic}' not in allow-list", reason="license not in allow-list"))
    for norm, vers in by_name.items():
        distinct = sorted(set(v for v in vers if v))
        if len(distinct) > 1:
            findings.append(_finding(severity="medium", rule="duplicate_version", file="", line=0, symbol=norm,
                                     message=f"{norm} resolves to conflicting versions {', '.join(distinct)}",
                                     reason="duplicate/aliased names with conflicting versions"))
    res = _finish("deps", findings, 0, [], fail_on, floor, mf, mc, False)
    if res["findings"]:
        top = res["findings"][0]
        res["verify_hint"] = _verify(top.get("symbol", ""), top.get("version", ""), mc)
    return res

# --------------------------------------------------------------------------- #
# dispatch / interface / handler
# --------------------------------------------------------------------------- #

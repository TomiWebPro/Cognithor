#!/usr/bin/env python3
"""Deterministic per-app audit scanner for Cognithor.

The scan is the cheap half of the app audit: it measures what can be measured
(manifest shape, config declared/used, empty-tab interface, context tokens,
state/cap markers, overlap, references) and writes one compact dossier per
app.  The LLM auditor then judges only the qualitative questions (benefit,
state fit, prompt quality) for ONE app per run, using the dossier instead of
re-reading the whole repository.

Usage:
    python3 scripts/app_audit.py scan [--json]       # refresh audits/apps/_metrics.*
    python3 scripts/app_audit.py next [--json]       # write dossier for the next app
    python3 scripts/app_audit.py dossier <app_id>    # write one dossier on demand
    python3 scripts/app_audit.py mark <app_id> [--verdict VERDICT]
    python3 scripts/app_audit.py status [--json]

The scanner boots the real AppTabManager on a throwaway DB and opens every app
with empty params, so the token figures are the actual rendered interface, not
an estimate.  No network, no writes outside audits/apps/.
"""
from __future__ import annotations

import ast
import contextlib
import hashlib
import importlib.util
import io
import json
import os
import re
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
APPS_DIR = ROOT / "apps"
ISSUES_DIR = ROOT / "issues"
PROPOSALS_DIR = ROOT / "proposals" / "merge"
AUDIT_DIR = ROOT / "audits" / "apps"
DOSSIER_DIR = AUDIT_DIR / "_dossiers"
METRICS_PATH = AUDIT_DIR / "_metrics.json"
REVIEWS_PATH = AUDIT_DIR / "_reviews.json"

CATALOG_HEAD = 24
CATALOG_DESC = 80
REVIEW_MAX_AGE_DAYS = 180

# Apps whose job is reachable only by the agent's own initiative.  They are
# not "unused" when nothing references them.
CORE_APPS = {
    "terminal", "list_directory", "read_from_file", "write_to_file",
    "edit_file", "file_search", "file_watch", "web_search", "fetch_url",
    "memory_search", "python_sandbox", "git", "notify", "reminder",
    "cron_job", "workflow",
}
STRONG_STATE_MARKERS = ("_STATE", "_CACHE", "_DOCS", "_REGISTRY", "_STORE", "_CARDS", "_POOL", "_QUEUE")
CONFIG_VAR_NAMES = {"app_config", "_app_config"}
HELPER_CONFIG_KEYS = {"fs_allow_roots", "allowed_roots"}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _sha(text: str | bytes) -> str:
    if isinstance(text, str):
        text = text.encode("utf-8", "replace")
    return hashlib.sha256(text).hexdigest()[:16]


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _tokens(text: str) -> int:
    try:
        import tiktoken
        return len(tiktoken.get_encoding("cl100k_base").encode(text))
    except Exception:
        return len(text) // 4


def _app_ids() -> list[str]:
    return sorted(
        d.name for d in APPS_DIR.iterdir()
        if d.is_dir() and (d / "manifest.py").is_file()
    )


def _load_manifest(app_id: str) -> dict:
    path = APPS_DIR / app_id / "manifest.py"
    spec = importlib.util.spec_from_file_location(f"_audit_{app_id}", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return dict(getattr(module, "MANIFEST", {}) or {})


def _core_hash() -> str:
    parts = []
    for path in sorted(APPS_DIR.glob("_lib/*.py")):
        parts.append(f"{path.name}:{_sha(_read(path))}")
    for rel in ("core/app/app_manager.py", "core/app/list_apps.py"):
        path = ROOT / rel
        if path.exists():
            parts.append(f"{rel}:{_sha(_read(path))}")
    return _sha("\n".join(parts))


# --------------------------------------------------------------------------
# Static inspection
# --------------------------------------------------------------------------

def _is_config_expr(node: ast.AST | None) -> bool:
    """True when an expression is a direct source of per-agent app config."""
    if node is None:
        return False
    if isinstance(node, ast.Name):
        return node.id in ("app_config", "_app_config")
    if isinstance(node, ast.IfExp):
        return _is_config_expr(node.body) or _is_config_expr(node.orelse)
    if isinstance(node, ast.BoolOp):
        return any(_is_config_expr(v) for v in node.values)
    if isinstance(node, ast.Call):
        name = getattr(node.func, "id", None) or getattr(node.func, "attr", None)
        if name in ("_app_config_from", "get_app_config"):
            return True
        if (
            name == "get"
            and isinstance(node.func, ast.Attribute)
            and node.args
            and isinstance(node.args[0], ast.Constant)
            and node.args[0].value == "_app_config"
        ):
            return True
        return False
    if isinstance(node, ast.Subscript):
        return isinstance(node.slice, ast.Constant) and node.slice.value == "_app_config"
    if isinstance(node, ast.Attribute):
        return node.attr == "_app_config"
    return False


class _ConfigVisitor(ast.NodeVisitor):
    """Collect config keys/state markers without cross-function name leaks."""

    def __init__(self) -> None:
        self.scopes: list[set[str]] = [set(CONFIG_VAR_NAMES)]
        self.used: set[str] = set()
        self.module_state: set[str] = set()
        self.state_keys: set[str] = set()
        self.depth = 0

    def _known(self, name: str) -> bool:
        return any(name in scope for scope in self.scopes)

    def _visit_function(self, node) -> None:
        scope: set[str] = set()
        args = list(getattr(node.args, "args", [])) + list(getattr(node.args, "kwonlyargs", []))
        for arg in args:
            # Helper functions commonly receive the resolved config as
            # `cfg`/`config`; a local variable with that name is NOT trusted
            # (many handlers also use cfg for a params/policy dict).
            if arg.arg in ("cfg", "config", "app_config", "_app_config"):
                scope.add(arg.arg)
        self.scopes.append(scope)
        self.depth += 1
        for stmt in node.body:
            self.visit(stmt)
        self.depth -= 1
        self.scopes.pop()

    def visit_FunctionDef(self, node) -> None:  # noqa: N802
        self._visit_function(node)

    def visit_AsyncFunctionDef(self, node) -> None:  # noqa: N802
        self._visit_function(node)

    def visit_Assign(self, node) -> None:  # noqa: N802
        if _is_config_expr(node.value):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    self.scopes[-1].add(target.id)
        if self.depth == 0 and isinstance(node.value, (ast.Dict, ast.List, ast.Set)):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id in STRONG_STATE_MARKERS:
                    self.module_state.add(target.id)
        self.generic_visit(node)

    def visit_AnnAssign(self, node) -> None:  # noqa: N802
        if _is_config_expr(node.value) and isinstance(node.target, ast.Name):
            self.scopes[-1].add(node.target.id)
        self.generic_visit(node)

    def visit_Global(self, node) -> None:  # noqa: N802
        self.module_state.update(node.names)

    def visit_Call(self, node) -> None:  # noqa: N802
        func = node.func
        if (
            isinstance(func, ast.Attribute)
            and func.attr == "get"
            and isinstance(func.value, ast.Name)
            and self._known(func.value.id)
            and node.args
            and isinstance(node.args[0], ast.Constant)
            and isinstance(node.args[0].value, str)
        ):
            self.used.add(node.args[0].value)
        self.generic_visit(node)

    def visit_Constant(self, node) -> None:  # noqa: N802
        if isinstance(node.value, str):
            key = node.value
            if key in ("state_json", "loop_state", "answer_state"):
                self.state_keys.add(key)
            elif key.endswith("_state") and len(key) <= 32:
                self.state_keys.add(key)


def _config_usage(src: str) -> tuple[set[str], set[str], set[str]]:
    """Return (config_keys_used, module_state_names, result_state_keys).

    Heuristic but conservative: a key counts as used if it is read through a
    variable that was assigned from _app_config / get_app_config, or through
    a parameter named app_config.  The dossier tells the LLM to verify, so a
    false negative is cheaper than a false "phantom" claim.
    """
    try:
        tree = ast.parse(src)
    except SyntaxError:
        return set(), set(), set()
    visitor = _ConfigVisitor()
    visitor.visit(tree)
    return visitor.used, visitor.module_state, visitor.state_keys


def _handler_outline(src: str) -> list[str]:
    try:
        tree = ast.parse(src)
    except SyntaxError:
        return []
    lines: list[str] = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            doc = (ast.get_docstring(node) or "").strip().splitlines()
            first = doc[0][:160] if doc else ""
            kind = "class" if isinstance(node, ast.ClassDef) else "def"
            lines.append(f"{node.lineno:4d} {kind} {node.name}{': ' + first if first else ''}")
            if isinstance(node, ast.ClassDef):
                for child in node.body:
                    if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        cdoc = (ast.get_docstring(child) or "").strip().splitlines()
                        cfirst = cdoc[0][:120] if cdoc else ""
                        lines.append(f"{child.lineno:4d}   def {child.name}{': ' + cfirst if cfirst else ''}")
    return lines


def _function_excerpt(src: str, name: str, limit: int = 5000) -> str:
    try:
        tree = ast.parse(src)
    except SyntaxError:
        return ""
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name:
            text = ast.get_source_segment(src, node) or ""
            if len(text) > limit:
                text = text[:limit].rstrip() + "\n    ... [excerpt capped]"
            return text
    return ""


def _grep_hits(src: str, patterns: list[str], limit: int = 40) -> list[str]:
    regex = re.compile("|".join(f"({re.escape(p)})" for p in patterns))
    hits = []
    for i, line in enumerate(src.splitlines(), 1):
        if regex.search(line):
            hits.append(f"{i:4d}: {line.strip()[:180]}")
            if len(hits) >= limit:
                break
    return hits


def _similarity(apps: dict[str, dict]) -> dict[str, list[tuple[str, float]]]:
    def words(m: dict) -> set[str]:
        text = f"{m.get('name', '')} {m.get('description', '')}".lower()
        return {w for w in re.findall(r"[a-z][a-z0-9_]+", text) if len(w) > 3}
    sets = {a: words(m) for a, m in apps.items()}
    out: dict[str, list[tuple[str, float]]] = {}
    for a, sa in sets.items():
        scores = []
        for b, sb in sets.items():
            if a == b or not sa or not sb:
                continue
            j = len(sa & sb) / len(sa | sb)
            if j >= 0.22:
                scores.append((b, round(j, 3)))
        out[a] = sorted(scores, key=lambda x: -x[1])[:3]
    return out


def _references(app_ids: list[str]) -> dict[str, int]:
    counts = {a: 0 for a in app_ids}
    for base in ("apps", "tests", "core", "cli_service"):
        for dirpath, dirnames, filenames in os.walk(ROOT / base):
            dirnames[:] = [d for d in dirnames if d not in ("__pycache__", ".git", "build")]
            for name in filenames:
                if not name.endswith((".py", ".md", ".json")):
                    continue
                path = Path(dirpath) / name
                text = _read(path)
                for app in app_ids:
                    # avoid counting an app's own files as a reference
                    if path.parts[-2] == app:
                        continue
                    if f'"{app}"' in text or f"'{app}'" in text:
                        counts[app] += 1
    return counts


def _issues_for(app_id: str) -> list[str]:
    hits = []
    for path in sorted(ISSUES_DIR.glob("*.md")):
        text = _read(path)
        head = "\n".join(text.splitlines()[:12])
        if f"apps/{app_id}/" in text or f"`{app_id}`" in text or f" {app_id} " in head:
            status = ""
            m = re.search(r"^- Status:\s*(\w+)", text, re.MULTILINE)
            if m:
                status = m.group(1)
            first = next((ln for ln in text.splitlines() if ln.startswith("# ")), path.name)
            hits.append(f"{path.name} [{status}] {first[2:][:120]}")
    return hits[:20]


def _merge_spec(app_id: str) -> str:
    path = PROPOSALS_DIR / f"{app_id}.md"
    if not path.exists():
        return ""
    text = _read(path)
    first = next((ln for ln in text.splitlines() if ln.lower().startswith("status:")), "")
    return first[:200]


# --------------------------------------------------------------------------
# Runtime interface rendering
# --------------------------------------------------------------------------

def _render_interfaces(app_ids: list[str], only: set[str] | None = None) -> dict[str, dict]:
    """Boot a throwaway stack and open each app with empty params."""
    sys.path.insert(0, str(ROOT))
    out: dict[str, dict] = {}
    tmp = Path(tempfile.mkdtemp(prefix="cognithor_app_audit_"))
    services = None
    try:
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            from sim_agent_service.simulator import _init_services
            services = _init_services(
                use_encryption=False,
                db_path=tmp / "cognithor.db",
                apps_dir=APPS_DIR,
                log_db_path=tmp / "cognithor_logs.db",
            )
            agent = services["agent_mgr"].create_agent(name="app-auditor")
            agent_id = agent.agent_id
            mgr = services["app_tab_mgr"]
            for app_id in app_ids:
                try:
                    services["agent_app_mgr"].install_app(agent_id=agent_id, app_id=app_id)
                    services["agent_app_mgr"].enable_app(agent_id, app_id)
                except Exception:
                    pass
        # Rendering outside the redirect so a handler's own print is visible
        # in the scan log if it ever misbehaves; failures are captured anyway.
        for app_id in app_ids:
            if only is not None and app_id not in only:
                continue
            try:
                _tab_id, text = mgr.open_app(agent_id, app_id, params={})
                out[app_id] = {
                    "chars": len(text or ""),
                    "tokens": _tokens(text or ""),
                    "lines": (text or "").count("\n") + 1 if text else 0,
                    "interface": text or "",
                    "error": "",
                }
            except Exception as exc:  # noqa: BLE001 - report, never abort the scan
                out[app_id] = {"chars": 0, "tokens": 0, "lines": 0,
                               "interface": "", "error": f"{type(exc).__name__}: {exc}"}
    finally:
        if services is not None:
            try:
                services["alarm_scheduler"].stop()
            except Exception:
                pass
        try:
            import shutil
            shutil.rmtree(tmp, ignore_errors=True)
        except Exception:
            pass
    return out


# --------------------------------------------------------------------------
# Scan
# --------------------------------------------------------------------------

def scan(force_render: bool = False) -> dict:
    app_ids = _app_ids()
    manifests = {a: _load_manifest(a) for a in app_ids}
    core_hash = _core_hash()
    previous = {}
    try:
        previous = json.loads(METRICS_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        previous = {}
    prev_apps = previous.get("apps", {}) if isinstance(previous, dict) else {}

    src_hashes = {}
    for a in app_ids:
        src = _read(APPS_DIR / a / "manifest.py") + "\n" + _read(APPS_DIR / a / "handler.py")
        src_hashes[a] = _sha(src)

    changed = {
        a for a in app_ids
        if force_render
        or previous.get("core_hash") != core_hash
        or prev_apps.get(a, {}).get("src_hash") != src_hashes[a]
        or not prev_apps.get(a, {}).get("iface_present")
    }
    rendered = {} if not changed else _render_interfaces(
        app_ids, only=None if force_render else changed,
    )

    refs = _references(app_ids)
    overlaps = _similarity(manifests)

    apps: dict[str, dict] = {}
    for app_id in app_ids:
        manifest = manifests[app_id]
        handler_src = _read(APPS_DIR / app_id / "handler.py")
        declared = [c.get("name", "") for c in (manifest.get("config_schema") or []) if c.get("name")]
        used, module_state, state_keys = _config_usage(handler_src)
        helper_used = set()
        if "resolve_fs_path(" in handler_src or "path_guard" in handler_src:
            helper_used |= HELPER_CONFIG_KEYS

        previous_iface = prev_apps.get(app_id, {}) if not force_render else {}
        iface = rendered.get(app_id)
        if iface is None:
            iface = {
                "chars": previous_iface.get("iface_chars", 0),
                "tokens": previous_iface.get("iface_tokens", 0),
                "lines": previous_iface.get("iface_lines", 0),
                "interface": previous_iface.get("iface_text", ""),
                "error": previous_iface.get("iface_error", ""),
            }

        phantom = [k for k in declared if k not in used and k not in helper_used and k not in handler_src]
        undeclared = sorted(used - set(declared) - HELPER_CONFIG_KEYS)

        flags: list[dict] = []
        def flag(code: str, severity: str, note: str) -> None:
            flags.append({"code": code, "severity": severity, "note": note})

        if not declared:
            sev = "high" if app_id in {
                "edit_file", "write_to_file", "file_search", "list_directory",
                "read_from_file", "file_watch", "web_search", "html_to_text",
            } else "medium"
            flag("no_config", sev, "manifest exposes no config_schema")
        if phantom:
            flag("phantom_config", "high", f"declared but never read: {', '.join(phantom)}")
        if undeclared:
            flag("undeclared_config", "medium", f"read but not exposed: {', '.join(undeclared)}")
        if module_state:
            flag("module_state", "high" if not ("_tab_state" in handler_src or "list_open_tabs" in handler_src) else "medium",
                 f"process-global state: {', '.join(sorted(module_state))}")
        if state_keys:
            flag("state_echo", "low", f"result carries state keys: {', '.join(sorted(state_keys))}")
        if iface.get("tokens", 0) > 150:
            flag("heavy_interface", "medium", f"empty tab is {iface['tokens']} tokens")
        low_iface = iface.get("interface", "").lower()
        if not any(k in low_iface for k in ("execute", "run ", "example", "mode:", "{")):
            flag("no_help_hint", "medium", "empty interface has no execute example or mode hint")
        if refs.get(app_id, 0) == 0 and app_id not in CORE_APPS:
            flag("no_references", "low", "no other app/test references this app id")
        if len(manifest.get("parameters") or []) > 12:
            flag("many_params", "low", f"{len(manifest.get('parameters') or [])} parameters")
        if len(manifest.get("outputs") or []) > 20:
            flag("many_outputs", "low", f"{len(manifest.get('outputs') or [])} outputs")
        if not (ROOT / "tests" / f"test_apps_{app_id}.py").exists():
            flag("no_test", "low", "no tests/test_apps_<id>.py")
        spec = _merge_spec(app_id)
        if spec:
            if "implemented" in spec.lower():
                flag("merge_survivor", "low", spec)
            else:
                flag("merge_spec_open", "medium", spec)
        top_overlap = overlaps.get(app_id, [])
        if top_overlap and top_overlap[0][1] >= 0.45:
            flag("overlap", "medium", ", ".join(f"{b} {s:.2f}" for b, s in top_overlap))

        severity_score = sum({"high": 3, "medium": 2, "low": 1}.get(f["severity"], 0) for f in flags)
        priority = "high" if severity_score >= 7 else "medium" if severity_score >= 4 else "low"

        apps[app_id] = {
            "app_id": app_id,
            "name": manifest.get("name", ""),
            "description": manifest.get("description", ""),
            "desc_chars": len(str(manifest.get("description", ""))),
            "src_hash": src_hashes[app_id],
            "manifest": manifest,
            "handler_loc": handler_src.count("\n") + 1,
            "params": len(manifest.get("parameters") or []),
            "outputs": len(manifest.get("outputs") or []),
            "config_declared": declared,
            "config_used": sorted(used),
            "config_phantom": phantom,
            "config_undeclared": undeclared,
            "module_state": sorted(module_state),
            "state_keys": sorted(state_keys),
            "uses_update_tabs": "_update_tabs" in handler_src,
            "uses_app_store": "app_store" in handler_src,
            "uses_path_guard": "resolve_fs_path(" in handler_src or "path_guard" in handler_src,
            "uses_truncation": any(k in handler_src for k in ("truncate_text", "truncate_lines", "_cap(", "_bounded")),
            "iface_chars": iface.get("chars", 0),
            "iface_tokens": iface.get("tokens", 0),
            "iface_lines": iface.get("lines", 0),
            "iface_present": iface.get("error") == "",
            "iface_error": iface.get("error", ""),
            "refs": refs.get(app_id, 0),
            "overlaps": top_overlap,
            "flags": flags,
            "priority": priority,
            "severity_score": severity_score,
        }
        # Persist the rendered interface so an unchanged app's dossier can be
        # produced without booting the stack again. ~500 chars/app is cheap.
        apps[app_id]["iface_text"] = iface.get("interface", "")

    # Catalog cost under the current list_apps policy (head 24, desc 80).
    catalog_lines = [
        f'  {{open_app:"{a}"}} - {apps[a]["name"]}: {apps[a]["description"][:CATALOG_DESC - 1].rstrip()}…'
        for a in app_ids[:CATALOG_HEAD]
    ]
    catalog_text = "\n".join(
        ['[Available Apps] open: {open_app:"<id>"}; batch: [{open_app:"<id>"}, {close_tab:"<id>"}]'] + catalog_lines
    )
    id_text = "\n".join(["[Available Apps]"] + [f'  {{open_app:"{a}"}}' for a in app_ids[:CATALOG_HEAD]])
    all_id_text = "\n".join(["[Available Apps]"] + [f'  {{open_app:"{a}"}}' for a in app_ids])

    payload = {
        "generated_at": _now(),
        "core_hash": core_hash,
        "app_count": len(app_ids),
        "catalog": {
            "head": CATALOG_HEAD,
            "desc_chars": CATALOG_DESC,
            "current_tokens": _tokens(catalog_text),
            "ids_only_head_tokens": _tokens(id_text),
            "ids_only_all_tokens": _tokens(all_id_text),
            "all_apps_full_desc_tokens": _tokens("\n".join(
                f'  {{open_app:"{a}"}} - {apps[a]["name"]}: {apps[a]["description"]}'
                for a in app_ids
            )),
        },
        "apps": apps,
    }
    AUDIT_DIR.mkdir(parents=True, exist_ok=True)
    METRICS_PATH.write_text(json.dumps(payload, indent=1, sort_keys=True), encoding="utf-8")

    # Human-readable table.
    rows = sorted(apps.values(), key=lambda x: (-x["severity_score"], -x["iface_tokens"], x["app_id"]))
    lines = [
        f"# App metrics ({payload['generated_at']})",
        "",
        f"Apps: {len(app_ids)}  core_hash: {core_hash}  "
        f"catalog: {payload['catalog']['current_tokens']} tok (head {CATALOG_HEAD}) / "
        f"{payload['catalog']['ids_only_head_tokens']} ids-only / "
        f"{payload['catalog']['all_apps_full_desc_tokens']} all-full",
        "",
        "| app | ifT | par | out | cfg | state | caps | refs | pri | flags |",
        "|---|---:|---:|---:|---:|---|---|---:|---|---|",
    ]
    for r in rows:
        state = "tab" if r["uses_update_tabs"] else ("store" if r["uses_app_store"] else "-")
        if r["module_state"]:
            state += "+g"
        caps = "y" if r["uses_truncation"] else "-"
        flags = ", ".join(f["code"] for f in r["flags"])
        lines.append(
            f"| `{r['app_id']}` | {r['iface_tokens']} | {r['params']} | {r['outputs']} | "
            f"{len(r['config_declared'])} | {state} | {caps} | {r['refs']} | {r['priority']} | {flags} |"
        )
    (AUDIT_DIR / "_metrics.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return payload


# --------------------------------------------------------------------------
# Reviews and dossiers
# --------------------------------------------------------------------------

def _reviews() -> dict:
    try:
        data = json.loads(REVIEWS_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError, TypeError):
        return {}


def _write_reviews(data: dict) -> None:
    AUDIT_DIR.mkdir(parents=True, exist_ok=True)
    REVIEWS_PATH.write_text(json.dumps(data, indent=1, sort_keys=True), encoding="utf-8")


def _review_path(app_id: str) -> Path:
    return AUDIT_DIR / f"{app_id}.md"


def _parse_review_header(path: Path) -> dict:
    text = _read(path)
    if not text.startswith("---"):
        return {}
    end = text.find("\n---", 3)
    if end == -1:
        return {}
    header = {}
    for line in text[3:end].splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            header[k.strip()] = v.strip()
    return header


def _stale(app_id: str, metrics: dict, reviews: dict, core_hash: str = "") -> bool:
    entry = reviews.get(app_id) or {}
    if entry.get("src_hash") != metrics["src_hash"]:
        return True
    if core_hash and entry.get("core_hash") not in ("", core_hash):
        return True
    reviewed = entry.get("reviewed_at", "")
    try:
        then = datetime.fromisoformat(reviewed.replace("Z", "+00:00"))
        if (datetime.now(timezone.utc) - then).days > REVIEW_MAX_AGE_DAYS:
            return True
    except (ValueError, TypeError):
        return True
    return False


def write_dossier(app_id: str, metrics_payload: dict) -> Path:
    app = metrics_payload["apps"][app_id]
    handler_src = _read(APPS_DIR / app_id / "handler.py")
    manifest = app["manifest"]
    config_lines = []
    for field in (manifest.get("config_schema") or []):
        config_lines.append(
            f"- `{field.get('name')}` ({field.get('type')}, required={field.get('required', False)}, "
            f"default={field.get('default')!r}): {field.get('description', '')}"
        )
    param_lines = []
    for p in (manifest.get("parameters") or []):
        extra = []
        if p.get("enum"):
            extra.append("enum=" + ",".join(map(str, p["enum"])))
        if p.get("default") is not None:
            extra.append(f"default={p['default']!r}")
        param_lines.append(
            f"- `{p.get('name')}` ({p.get('type')}, required={p.get('required', False)}"
            + (", " + ", ".join(extra) if extra else "") + f"): {p.get('description', '')}"
        )
    output_lines = [
        f"- `{o.get('name')}` ({o.get('type')}): {o.get('description', '')}"
        for o in (manifest.get("outputs") or [])
    ]
    flags = "\n".join(f"- **{f['severity']}** `{f['code']}`: {f['note']}" for f in app["flags"]) or "- none"
    overlap = ", ".join(f"{b} ({s:.2f})" for b, s in app["overlaps"]) or "none"
    issues = "\n".join(f"- {line}" for line in _issues_for(app_id)) or "- none"
    outline = "\n".join(_handler_outline(handler_src)) or "- unparsed"
    grep = "\n".join(_grep_hits(handler_src, [
        "_app_config", "get_app_config", "_update_tabs", "_tab_state", "list_open_tabs",
        "app_store", "truncate_", "_cap(", "_bounded", "max_chars", "max_rows",
        "resolve_fs_path", "_STATE", "state_json", "past_action_summary",
    ])) or "- none"
    iface = app.get("iface_text", "")
    gen = _function_excerpt(handler_src, "generate_interface", 4500)
    exe = _function_excerpt(handler_src, "execute", 6000)

    text = f"""---
app_id: {app_id}
src_hash: {app['src_hash']}
generated_at: {_now()}
priority: {app['priority']}
iface_tokens: {app['iface_tokens']}
---

# App dossier: `{app_id}`

## What the agent sees today (empty tab, exactly {app['iface_tokens']} tok)

```text
{iface or '(empty interface)'}
```

## Manifest

- name: {manifest.get('name', '')}
- description ({app['desc_chars']} chars): {manifest.get('description', '')}
- version: {manifest.get('version', '')}
- params ({app['params']}):
{chr(10).join(param_lines) or '- none'}
- outputs ({app['outputs']}):
{chr(10).join(output_lines) or '- none'}
- config_schema:
{chr(10).join(config_lines) or '- none'}

## Deterministic flags

{flags}

- declared settings: {', '.join(app['config_declared']) or 'none'}
- settings actually read (heuristic): {', '.join(app['config_used']) or 'none'}
- phantom (declared, not read): {', '.join(app['config_phantom']) or 'none'}
- undeclared (read, not declared): {', '.join(app['config_undeclared']) or 'none'}
- module state: {', '.join(app['module_state']) or 'none'}
- result state keys: {', '.join(app['state_keys']) or 'none'}
- writes tabs: {app['uses_update_tabs']}  app_store: {app['uses_app_store']}  path_guard: {app['uses_path_guard']}
- handler LOC: {app['handler_loc']}  truncation markers: {app['uses_truncation']}
- references from other files: {app['refs']}
- overlap candidates: {overlap}

## Handler outline

```text
{outline}
```

## Key lines

```text
{grep}
```

## generate_interface()

```python
{gen or '(not found)'}
```

## execute()

```python
{exe or '(not found)'}
```

## Existing issues mentioning this app

{issues}

## Rubric (answer every line in the review)

1. Benefit: what unique agent job does this do? What would the agent do without it (turns/tokens/errors)?
2. Overlap: is it a duplicate of another app or a core command? Keep / merge / retire?
3. State: what does it hold (tab params, module map, app-owned DB, caller-passed JSON)? Is that the right amount? Should it hold more (e.g. baseline/next-step state) or less (avoid echoing state in every result)?
4. Settings: are the exposed settings useful and actually read? Which one or two should be added/removed? (Settings are admin-only and cost zero context tokens.)
5. Token cost: empty tab, post-execute tab, execute result, past-action summary. Is any of it excessive or paid every turn? If so, what exactly should be cut?
6. Prompt/guide: can a small model discover the available commands, modes, defaults and next step from the tab + error messages? If not, what is the cheapest missing hint?
7. Observability: can a human see the same state in the simulator? Any hidden state?
8. Safety: path/network/write/shell defaults and caps. Any unsafe default?
9. Highest-leverage change: one concrete change (or "none").
10. Verdict: KEEP / KEEP+FIX / MERGE / RETIRE, with estimated per-turn token delta and effort.
"""
    DOSSIER_DIR.mkdir(parents=True, exist_ok=True)
    path = DOSSIER_DIR / f"{app_id}.md"
    path.write_text(text, encoding="utf-8")
    return path


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------

def cmd_scan(args) -> int:
    payload = scan(force_render="--force" in args)
    if "--json" in args:
        print(json.dumps({k: v for k, v in payload.items() if k != "apps"}, indent=1))
        return 0
    print((AUDIT_DIR / "_metrics.md").read_text(encoding="utf-8"))
    print(f"metrics: {METRICS_PATH}")
    return 0


def cmd_next(args) -> int:
    payload = scan()
    reviews = _reviews()
    candidates = [a for a in payload["apps"] if _stale(a, payload["apps"][a], reviews, payload["core_hash"])]
    candidates.sort(key=lambda a: (-payload["apps"][a]["severity_score"], a))
    if not candidates:
        if "--json" in args:
            print(json.dumps({"done": True, "pending": 0}))
        else:
            print(f"DONE: all {len(payload['apps'])} apps reviewed at their current hash.")
        return 0
    app_id = candidates[0]
    path = write_dossier(app_id, payload)
    app = payload["apps"][app_id]
    out = {
        "done": False,
        "pending": len(candidates),
        "app": app_id,
        "priority": app["priority"],
        "iface_tokens": app["iface_tokens"],
        "settings": len(app["config_declared"]),
        "flags": [f["code"] for f in app["flags"]],
        "dossier": str(path.relative_to(ROOT)),
    }
    if "--json" in args:
        print(json.dumps(out))
    else:
        print(f"NEXT: {app_id} ({app['priority']}) pending={len(candidates)}")
        for k, v in out.items():
            if k not in ("done", "app", "priority"):
                print(f"  {k}: {v}")
    return 0


def cmd_dossier(args) -> int:
    if not args or args[0].startswith("-"):
        print("usage: app_audit.py dossier <app_id>")
        return 2
    app_id = args[0]
    payload = scan()
    if app_id not in payload["apps"]:
        print(f"unknown app: {app_id}")
        return 2
    path = write_dossier(app_id, payload)
    print(path)
    return 0


def cmd_mark(args) -> int:
    if not args or args[0].startswith("-"):
        print("usage: app_audit.py mark <app_id> [--verdict VERDICT]")
        return 2
    app_id = args[0]
    payload = scan()
    if app_id not in payload["apps"]:
        print(f"unknown app: {app_id}")
        return 2
    verdict = ""
    if "--verdict" in args:
        idx = args.index("--verdict")
        if idx + 1 < len(args):
            verdict = args[idx + 1]
    review = _review_path(app_id)
    header = _parse_review_header(review)
    reviews = _reviews()
    reviews[app_id] = {
        "src_hash": payload["apps"][app_id]["src_hash"],
        "core_hash": payload["core_hash"],
        "reviewed_at": _now(),
        "verdict": verdict or header.get("verdict", ""),
        "review_file": str(review.relative_to(ROOT)) if review.exists() else "",
    }
    _write_reviews(reviews)
    print(f"marked {app_id} reviewed at {reviews[app_id]['src_hash']}")
    return 0


def cmd_status(args) -> int:
    payload = scan()
    reviews = _reviews()
    stale = [a for a in payload["apps"] if _stale(a, payload["apps"][a], reviews, payload["core_hash"])]
    reviewed = len(payload["apps"]) - len(stale)
    out = {
        "apps": len(payload["apps"]),
        "reviewed_current": reviewed,
        "pending": len(stale),
        "catalog_current_tokens": payload["catalog"]["current_tokens"],
        "catalog_ids_only_tokens": payload["catalog"]["ids_only_head_tokens"],
        "catalog_all_full_tokens": payload["catalog"]["all_apps_full_desc_tokens"],
        "next": sorted(stale, key=lambda a: (-payload["apps"][a]["severity_score"], a))[:5],
    }
    if "--json" in args:
        print(json.dumps(out, indent=1))
    else:
        for k, v in out.items():
            print(f"{k}: {v}")
    return 0


def main() -> int:
    args = sys.argv[1:]
    cmd = args[0] if args else "status"
    if cmd == "scan":
        return cmd_scan(args[1:])
    if cmd == "next":
        return cmd_next(args[1:])
    if cmd == "dossier":
        return cmd_dossier(args[1:])
    if cmd == "mark":
        return cmd_mark(args[1:])
    if cmd == "status":
        return cmd_status(args[1:])
    print(__doc__)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())

"""Per-agent recipe library held entirely in tab state.

Extension-only: imports are limited to AppHandler + apps._lib.*. A recipe is a
named list of workflow-compatible steps ({app_id, tab_label?, params?}); `export`
emits a capped ``stepsJson`` string that drops straight into
``workflow(recipe=custom)``. No filesystem/DB/network I/O and no new shared
helper: the labeled tab row is the single source of truth (issue #115). State
is echoed into this tab's params after every op and read back through the
injected context's authoritative ``list_open_tabs`` accessor, so clearing the
process (or restarting it) cannot silently reset a labeled tab. The module
ledger is only a cache for tab-less/offline calls.
"""
from __future__ import annotations

import json
import re
import time
from typing import Optional

from apps._lib.interface import build_interface, tab_result
from apps._lib.output import truncate_text, truncate_lines, mark_truncated, preview_lines, finalize_interface
from core.app.app_manager import AppHandler

_DEFAULT_MAX_RECIPES = 10
_HARD_MAX_RECIPES = 20
_DEFAULT_MAX_STEPS = 8
_HARD_MAX_STEPS = 8
_DEFAULT_MAX_CHARS = 6000
_HARD_MAX_CHARS = 12000
_DEFAULT_TIMEOUT = 5
_HARD_TIMEOUT = 30
_STEP_STR_CHARS = 200
_INTERFACE_LINES = 50
_VALID_OPS = ("save", "list", "load", "export", "delete", "clear")
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_APP_ID = "recipe_book"

# Bounded cache for tab-less/offline calls only (issue #115). A labeled tab's
# persisted params are authoritative and are read through ctx.list_open_tabs.
_LEDGERS: dict[tuple[str, str], dict] = {}
_MAX_LEDGERS = 64


def _ledger_key(agent_id: str, tab_label: str) -> tuple[str, str]:
    return (str(agent_id or ""), str(tab_label or ""))


def _ledger_get(key: tuple[str, str]) -> dict:
    ledger = _LEDGERS.get(key, {})
    return ledger if isinstance(ledger, dict) else {}


def _ledger_set(key: tuple[str, str], state: dict) -> None:
    if key not in _LEDGERS and len(_LEDGERS) >= _MAX_LEDGERS:
        for oldest in list(_LEDGERS)[: max(1, _MAX_LEDGERS // 4)]:
            _LEDGERS.pop(oldest, None)
    _LEDGERS[key] = state


def _tab_recipe_state(ctx, agent_id: str, tab_label: str) -> dict:
    """Read this app's authoritative state from its own persisted tab (issue #115).

    Uses the context's agent-scoped ``list_open_tabs`` accessor — the same
    controlled read path every app uses — so no private service handle or
    hardcoded SQL is needed. Returns {} when there is no matching tab/state.
    """
    if not agent_id or ctx is None:
        return {}
    try:
        rows = ctx.list_open_tabs(agent_id, max_tabs=40) or []
    except Exception:
        return {}
    for row in rows:
        if not isinstance(row, dict) or row.get("app_id") != _APP_ID:
            continue
        label = str(row.get("tab_label") or "")
        if tab_label and label and label != tab_label:
            continue
        raw = row.get("params")
        if isinstance(raw, str):
            try:
                raw = json.loads(raw)
            except (ValueError, TypeError):
                continue
        if not isinstance(raw, dict):
            continue
        state = raw.get("recipe_state")
        if isinstance(state, str) and state.strip():
            try:
                parsed = json.loads(state)
            except (ValueError, TypeError):
                continue
            state = parsed if isinstance(parsed, dict) else None
        if isinstance(state, dict):
            return state
    return {}


def _clamp_int(value, default: int, lo: int, hi: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = default
    return max(lo, min(hi, n))


def _clean_str(value, max_chars: int = _STEP_STR_CHARS) -> str:
    if value is None:
        return ""
    text = str(value).replace("\r\n", " ").replace("\r", " ").replace("\n", " ").replace("\x00", "")
    text = _CONTROL_RE.sub(" ", text)
    text, _, _ = truncate_text(text, max_chars=max_chars, marker="...")
    return text.strip()


def _normalise_steps(raw) -> tuple[list[dict], bool]:
    """Return (steps, valid). Each step is {app_id, tab_label?, params?}."""
    parsed = raw
    if isinstance(raw, str):
        if not raw.strip():
            return [], True
        try:
            parsed = json.loads(raw)
        except (ValueError, TypeError):
            return [], False
    if not isinstance(parsed, (list, tuple)):
        return [], False
    steps = []
    for item in parsed:
        if not isinstance(item, dict):
            return [], False
        app_id = _clean_str(item.get("app_id"), 64)
        if not app_id:
            return [], False
        step = {"app_id": app_id}
        label = _clean_str(item.get("tab_label"), 64)
        if label:
            step["tab_label"] = label
        raw_params = item.get("params", {})
        params = {}
        if isinstance(raw_params, dict):
            for k, v in raw_params.items():
                key = _clean_str(k, 64)
                if key:
                    params[key] = _clean_str(v)
        step["params"] = params
        steps.append(step)
    return steps, True


def _recipe_summaries(recipes: dict) -> list[dict]:
    return [
        {"name": name, "title": rec.get("title", ""), "step_count": len(rec.get("steps", []))}
        for name, rec in sorted(recipes.items())
    ]


def _load_state(recipes, seed) -> dict:
    state: dict[str, dict] = {}
    if isinstance(recipes, dict):
        for name, rec in recipes.items():
            key = _clean_str(name, 64)
            if not key or not isinstance(rec, dict):
                continue
            steps, ok = _normalise_steps(rec.get("steps", []))
            if ok:
                state[key] = {"title": _clean_str(rec.get("title"), 120), "steps": steps}
    if state:
        return state
    if isinstance(seed, str):
        try:
            seed = json.loads(seed)
        except (ValueError, TypeError):
            seed = []
    if isinstance(seed, (list, tuple)):
        for item in seed:
            if not isinstance(item, dict):
                continue
            key = _clean_str(item.get("name"), 64)
            steps, ok = _normalise_steps(item.get("steps", []))
            if key and ok:
                state[key] = {"title": _clean_str(item.get("title"), 120), "steps": steps}
    return state


def execute_recipe_book(
    *,
    recipes=None,
    seed=None,
    op="list",
    name="",
    title="",
    steps=None,
    max_recipes=_DEFAULT_MAX_RECIPES,
    max_steps=_DEFAULT_MAX_STEPS,
    max_chars=_DEFAULT_MAX_CHARS,
    timeout_seconds=_DEFAULT_TIMEOUT,
    agent_id="",
) -> dict:
    max_recipes = _clamp_int(max_recipes, _DEFAULT_MAX_RECIPES, 1, _HARD_MAX_RECIPES)
    max_steps = _clamp_int(max_steps, _DEFAULT_MAX_STEPS, 1, _HARD_MAX_STEPS)
    max_chars = _clamp_int(max_chars, _DEFAULT_MAX_CHARS, 200, _HARD_MAX_CHARS)
    timeout_seconds = _clamp_int(timeout_seconds, _DEFAULT_TIMEOUT, 1, _HARD_TIMEOUT)
    op = op if op in _VALID_OPS else "list"
    name = _clean_str(name, 64)
    title = _clean_str(title, 120)
    agent_id = _clean_str(agent_id, 64)
    deadline = time.monotonic() + timeout_seconds
    truncated = False

    state = _load_state(recipes, seed)
    loaded: list[dict] = []
    steps_json = ""

    def done(ok, err=""):
        return {
            "success": ok,
            "op": op,
            "recipes": _recipe_summaries(state),
            "recipe_count": len(state),
            "loaded": loaded,
            "steps_json": steps_json,
            "truncated": truncated,
            "error": err,
            "agent_id": agent_id,
            "recipe_state": state,
            "past_action_summary": mark_truncated(
                f"recipe_book: {op} {name} -> {len(state)} recipes",
                truncated
            ) if ok else f"recipe_book failed: {err}",
        }

    if op == "save":
        if not name:
            return done(False, "op=save requires a non-empty 'name'.")
        normalised, ok = _normalise_steps(steps)
        if not ok:
            return done(False, "op=save requires steps to be a list of {app_id, tab_label?, params?} dicts.")
        if len(normalised) > max_steps:
            normalised = normalised[:max_steps]
            truncated = True
        if name not in state and len(state) >= max_recipes:
            return done(False, f"Recipe cap reached ({max_recipes}); delete one before saving a new name.")
        state[name] = {"title": title, "steps": normalised}

    elif op in ("load", "export"):
        if not name:
            return done(False, f"op={op} requires a 'name'.")
        if name not in state:
            return done(False, f"Unknown recipe: {name}.")
        loaded = state[name]["steps"]
        if op == "export":
            blob = json.dumps(loaded, ensure_ascii=False, separators=(",", ":"))
            steps_json, was_trunc, _ = truncate_text(blob, max_chars=max_chars, marker="...")
            truncated = truncated or was_trunc

    elif op == "delete":
        if not name:
            return done(False, "op=delete requires a 'name'.")
        if name not in state:
            return done(False, f"Unknown recipe: {name}.")
        del state[name]

    elif op == "clear":
        state = {}

    else:  # list — no mutation
        if time.monotonic() > deadline:
            truncated = True

    return done(True)


def generate_recipe_book_interface(
    params: dict,
    tab_label: Optional[str] = None,
    result: Optional[dict] = None,
) -> str:
    if result is None:
        result = tab_result(params)
    agent = _clean_str(params.get("agent_id") or (result or {}).get("agent_id"), 64)
    request_lines = []
    if agent:
        request_lines.append(f"  Agent: {agent}")

    def success_lines(res: dict):
        lines = [
            f"  Recipes: {res.get('recipe_count', 0)}",
            f"  Op: {res.get('op', 'list')}" + (" (capped)" if res.get("truncated") else ""),
        ]
        for rec in res.get("recipes", [])[:12]:
            # Issue #551: seeded names/titles are model-controlled — cap display.
            lines.append(f"    {truncate_text(str(rec['name']), max_chars=120, marker='...')[0]} — "
                         f"{truncate_text(str(rec['title'] or '(untitled)'), max_chars=200, marker='...')[0]} "
                         f"({rec['step_count']} steps)")
        loaded = res.get("loaded", [])
        if loaded:
            lines.append("  Steps:")
            for idx, step in enumerate(loaded, start=1):
                lines.append(f"    {idx}. {step.get('app_id', '')}  "
                             f"({truncate_text(str(step.get('tab_label', '')), max_chars=200, marker='...')[0]})")
        if res.get("steps_json"):
            lines.append("  stepsJson:")
            lines.extend(preview_lines(res["steps_json"].splitlines(), max_lines=6, max_chars=1200,
                                         blank=False, indent="    ", marker=None))
        return lines

    text = build_interface(
        "recipe_book",
        tab_label,
        request_lines,
        result,
        success_lines,
        'Not executed yet. Run execute with {"op": "save", "name": "...", "steps": [...]}.',
    )
    out, was_truncated, _, _ = truncate_lines(text, max_lines=_INTERFACE_LINES, max_chars=10000)
    out = finalize_interface(out, was_truncated)
    return out


class RecipeBookHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_recipe_book_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        agent_id = params.get("agent_id", "") or ""
        tab_label = params.get("_tab_label") or params.get("tab_label")
        key = _ledger_key(agent_id, tab_label)
        recipes_in = params.get("recipe_state")
        if isinstance(recipes_in, str) and recipes_in.strip():
            try:
                parsed = json.loads(recipes_in)
            except (ValueError, TypeError):
                parsed = None
            recipes_in = parsed if isinstance(parsed, dict) else None
        if not isinstance(recipes_in, dict) or not recipes_in:
            # Tab params are authoritative (issue #115): read the persisted
            # state for THIS labeled tab through the injected context, never a
            # process-global dict that a restart wipes or that another tab of
            # the same app could overwrite.
            recipes_in = _tab_recipe_state(
                getattr(self, "ctx", None), str(agent_id or ""), str(tab_label or "")
            )
        # Only tab-less/offline calls fall back to the in-process cache.
        if not recipes_in and not tab_label:
            recipes_in = _ledger_get(key).get("recipes")
        config = params.get("_app_config") if isinstance(params.get("_app_config"), dict) else {}
        result = execute_recipe_book(
            recipes=recipes_in,
            seed=params.get("recipes", params.get("seed_recipes")),
            op=params.get("op", "list") or "list",
            name=params.get("name", "") or "",
            title=params.get("title", "") or "",
            steps=params.get("steps"),
            max_recipes=params.get("max_recipes", config.get("max_recipes", _DEFAULT_MAX_RECIPES)),
            max_steps=params.get("max_steps", config.get("max_steps", _DEFAULT_MAX_STEPS)),
            max_chars=params.get("max_chars", config.get("max_chars", _DEFAULT_MAX_CHARS)),
            timeout_seconds=params.get("timeout_seconds", _DEFAULT_TIMEOUT),
            agent_id=agent_id,
        )
        state_out = result.get("recipe_state", {})
        # Cache for tab-less calls only; a labeled tab re-reads its own params.
        _ledger_set(key, {"recipes": state_out})
        if tab_label and result.get("success"):
            # Tab is authoritative; tab-less/offline callers still get recipe_state.
            result.pop("recipe_state", None)
            stored = {
                k: v for k, v in result.items()
                if not k.startswith("_") and k != "recipe_state"
            }
            result["_update_tabs"] = [{
                "app_id": _APP_ID,
                "tab_label": tab_label,
                "params": {"result": stored, "recipe_state": state_out},
            }]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        if result.get("success"):
            return result.get("past_action_summary") or "recipe_book ran"
        return f"recipe_book failed: {result.get('error', 'unknown error')}"

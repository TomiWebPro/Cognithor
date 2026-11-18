"""Deterministic, read-only goal -> saved-recipe recommender for the compose loop.

Extension-only: imports are limited to AppHandler + apps._lib.* (plus stdlib).
From a goal string plus a capped recipe_book-shaped list, score each recipe by
weighted token overlap against its title/name/app ids/step labels, emit capped
ranked matches with reasons and goal coverage, a best name, uncovered goal gaps,
a trustworthy flag and ready-to-paste recipe_book.load / plan_validate params.
No I/O, no execution, no recipe loaded or run by this app. The last ranking is
echoed into this app's own tab via `_update_tabs` (tab-authoritative - no new
#115 global).
"""
from __future__ import annotations

import json
import re
import time
from typing import Optional

from apps._lib.interface import build_interface
from apps._lib.output import truncate_text, truncate_lines
from core.app.app_manager import AppHandler

_DEFAULT_MIN_SCORE = 1
_DEFAULT_MAX_RECIPES = 30
_HARD_MAX_RECIPES = 60
_DEFAULT_MAX_ROWS = 20
_HARD_MAX_ROWS = 60
_DEFAULT_MAX_CHARS = 240
_HARD_MAX_CHARS = 1000
_DEFAULT_TIMEOUT = 5
_HARD_TIMEOUT = 30
_INTERFACE_LINES = 50
_VALID_OPS = ("rank", "clear")

_TOKEN_RE = re.compile(r"[a-z0-9_]+")
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_STOPWORDS = frozenset({
    "a", "an", "the", "and", "or", "but", "if", "then", "to", "of", "for", "in",
    "on", "at", "by", "with", "from", "as", "is", "are", "was", "were", "be",
    "been", "being", "it", "its", "this", "that", "these", "those", "i", "you",
    "he", "she", "we", "they", "them", "my", "your", "our", "their", "me", "us",
    "do", "does", "did", "have", "has", "had", "will", "would", "can", "could",
    "should", "may", "might", "must", "not", "no", "so", "up", "out", "about",
    "into", "over", "after", "before", "between", "each", "all", "any", "some",
    "more", "most", "other", "new", "using", "use", "used", "please", "how",
    "what", "which", "who", "when", "where", "why", "goal", "task", "need",
    "want", "a1",
})


def _clamp_int(value, default: int, lo: int, hi: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = default
    return max(lo, min(hi, n))


def _clean_str(value, max_chars: int = 200) -> str:
    if value is None:
        return ""
    text = str(value).replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
    text = _CONTROL_RE.sub(" ", text)
    text, _, _ = truncate_text(text, max_chars=max_chars, marker="...")
    return text.strip()


def _parse_list(raw):
    """Return a list from a native list or a JSON string, else None."""
    if isinstance(raw, list):
        return list(raw)
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
        except (ValueError, TypeError):
            return None
        return list(parsed) if isinstance(parsed, list) else None
    return None


def _tokens(text: str) -> list[str]:
    """Lowercase [a-z0-9_]+ tokens with a fixed stopword set removed."""
    return [
        tok for tok in _TOKEN_RE.findall((text or "").lower())
        if tok not in _STOPWORDS and len(tok) > 1
    ]


def _json_line(obj, max_chars: int) -> str:
    try:
        text = json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
    except (TypeError, ValueError):
        text = str(obj)
    text, _, _ = truncate_text(text, max_chars=max_chars, marker="...")
    return text


def _add_token(bag: dict, text: str, weight: int, source: str) -> None:
    """Add weighted tokens to bag, keeping the max weight per token."""
    for tok in set(_tokens(text)):
        if tok not in bag or weight > bag[tok][0]:
            bag[tok] = (weight, source)


def execute_recipe_match(
    *,
    goal="",
    recipes=None,
    known_apps=None,
    op="rank",
    min_score=_DEFAULT_MIN_SCORE,
    max_recipes=_DEFAULT_MAX_RECIPES,
    max_rows=_DEFAULT_MAX_ROWS,
    max_chars=_DEFAULT_MAX_CHARS,
    timeout_seconds=_DEFAULT_TIMEOUT,
    agent_id="",
) -> dict:
    min_score = _clamp_int(min_score, _DEFAULT_MIN_SCORE, 0, 100)
    max_recipes = _clamp_int(max_recipes, _DEFAULT_MAX_RECIPES, 1, _HARD_MAX_RECIPES)
    max_rows = _clamp_int(max_rows, _DEFAULT_MAX_ROWS, 1, _HARD_MAX_ROWS)
    max_chars = _clamp_int(max_chars, _DEFAULT_MAX_CHARS, 1, _HARD_MAX_CHARS)
    timeout_seconds = _clamp_int(timeout_seconds, _DEFAULT_TIMEOUT, 1, _HARD_TIMEOUT)
    op = op or "rank"
    agent_id = _clean_str(agent_id, 64)
    truncated = False

    def done(ok, err="", *, rows=None, gaps=None, recipe_count=0, best="",
             coverage_pct=0, trustworthy=False, load_params="", validate_params=""):
        rows = rows or []
        gaps = gaps or []
        clean_goal = _clean_str(goal, max_chars)
        return {
            "success": ok,
            "op": op,
            "goal": clean_goal,
            "recipe_count": recipe_count,
            "matches": rows,
            "best": best,
            "coverage_pct": coverage_pct,
            "gaps": gaps,
            "trustworthy": trustworthy,
            "load_params": load_params,
            "validate_params": validate_params,
            "truncated": truncated,
            "error": err,
            "agent_id": agent_id,
            "past_action_summary": (
                f"recipe_match: {op} -> recipes={recipe_count} matches={len(rows)} "
                f"best={best or '-'} coverage={coverage_pct}% trustworthy={trustworthy}"
            ) if ok else f"recipe_match failed: {err}",
        }

    if op not in _VALID_OPS:
        return done(False, f"Invalid op: {op!r}. Use rank|clear.")
    if op == "clear":
        return done(True)

    clean_goal = _clean_str(goal, max_chars)
    if not clean_goal:
        return done(False, "A non-empty 'goal' is required to rank recipes.")

    recipes_raw = _parse_list(recipes)
    if not recipes_raw:
        return done(False, "recipes must be a non-empty list (or JSON string) of recipe descriptors.")
    if len(recipes_raw) > max_recipes:
        recipes_raw = recipes_raw[:max_recipes]
        truncated = True

    known = []
    for app in (_parse_list(known_apps) or []):
        cleaned = _clean_str(app, 80)
        if cleaned and cleaned not in known:
            known.append(cleaned)
    if len(known) > max_rows:
        known = known[:max_rows]
        truncated = True

    deadline = time.monotonic() + timeout_seconds
    goal_tokens = []
    for tok in _tokens(clean_goal):
        if tok not in goal_tokens:
            goal_tokens.append(tok)
    if not goal_tokens:
        return done(False, "The goal has no usable content tokens after stopword filtering.",
                    recipe_count=len(recipes_raw))

    seen_names = set()
    compiled = []  # (name, title, steps, bag, goal-free flag)
    for recipe in recipes_raw:
        if time.monotonic() > deadline:
            truncated = True
            break
        if not isinstance(recipe, dict):
            continue
        name = _clean_str(recipe.get("name"), 80)
        if not name:
            return done(False, "Every recipe needs a non-empty 'name'.", recipe_count=len(recipes_raw))
        if name in seen_names:
            return done(False, f"Duplicate recipe name: {name!r}.", recipe_count=len(recipes_raw))
        seen_names.add(name)
        title = _clean_str(recipe.get("title"), max_chars)
        steps_raw = _parse_list(recipe.get("steps")) or []
        if len(steps_raw) > max_rows:
            steps_raw = steps_raw[:max_rows]
            truncated = True
        steps = []
        for step in steps_raw:
            if time.monotonic() > deadline:
                truncated = True
                break
            if not isinstance(step, dict):
                continue
            steps.append({
                "app_id": _clean_str(step.get("app_id"), 80),
                "tab_label": _clean_str(step.get("tab_label"), max_chars),
                "params": step.get("params") if isinstance(step.get("params"), dict) else {},
            })
        bag: dict[str, tuple[int, str]] = {}
        _add_token(bag, title, 3, "title")
        _add_token(bag, name, 2, "name")
        for step in steps:
            app_id = step["app_id"]
            for part in app_id.split("_"):
                _add_token(bag, part, 2, "app:" + app_id)
            if step["tab_label"]:
                _add_token(bag, step["tab_label"], 1, "label:" + step["tab_label"])
        if len(bag) > max_rows * 4:
            bag = dict(list(bag.items())[:max_rows * 4])
            truncated = True
        compiled.append((name, title, steps, bag))

    if not compiled:
        return done(False, "No usable recipe descriptors found.", recipe_count=len(recipes_raw))

    scored = []
    for name, title, steps, bag in compiled:
        if time.monotonic() > deadline:
            truncated = True
            break
        matched_weight = 0
        matched_count = 0
        reasons = []
        for tok in goal_tokens:
            if tok in bag:
                weight, source = bag[tok]
                matched_weight += weight
                matched_count += 1
                reasons.append(f"{tok} ({source})")
        score = max(0, min(100, round(100 * matched_weight / (3 * max(1, len(goal_tokens))))))
        coverage = round(100 * matched_count / max(1, len(goal_tokens)))
        app_ids = []
        for step in steps:
            if step["app_id"] and step["app_id"] not in app_ids:
                app_ids.append(step["app_id"])
        if len(reasons) > max_rows:
            reasons = reasons[:max_rows]
            truncated = True
        if len(app_ids) > max_rows:
            app_ids = app_ids[:max_rows]
            truncated = True
        scored.append({
            "name": name,
            "title": title,
            "score": score,
            "reasons": reasons,
            "coverage": coverage,
            "app_ids": app_ids,
            "_steps": steps,
            "_bag": bag,
        })

    scored.sort(key=lambda row: (-row["score"], row["name"]))
    matches = []
    for row in scored:
        if row["score"] < min_score:
            continue
        matches.append({
            "name": row["name"],
            "title": row["title"],
            "score": row["score"],
            "reasons": row["reasons"],
            "coverage": row["coverage"],
            "app_ids": row["app_ids"],
        })
        if len(matches) >= max_rows:
            truncated = True
            break

    best = matches[0]["name"] if matches else ""
    coverage_pct = matches[0]["coverage"] if matches else 0
    trustworthy = bool(best and coverage_pct == 100)

    gaps = []
    for tok in goal_tokens:
        if not any(tok in row["_bag"] for row in scored):
            gaps.append(tok)
            if len(gaps) >= max_rows:
                truncated = True
                break

    best_row = next((row for row in scored if row["name"] == best), None)
    if best_row is not None:
        load_params = _json_line({"op": "load", "name": best}, max_chars * 8)
        validate_params = _json_line(
            {"steps": best_row["_steps"], "known_apps": known}, max_chars * 12
        )
    else:
        load_params = _json_line({
            "hint": "no saved recipe covers this goal; author one with capability_match, "
                    "then validate it with plan_validate",
            "goal": clean_goal,
        }, max_chars * 8)
        validate_params = _json_line({"steps": [], "known_apps": known}, max_chars * 8)

    return done(
        True,
        rows=matches,
        gaps=gaps,
        recipe_count=len(recipes_raw),
        best=best,
        coverage_pct=coverage_pct,
        trustworthy=trustworthy,
        load_params=load_params,
        validate_params=validate_params,
    )


def generate_recipe_match_interface(
    params: dict,
    tab_label: Optional[str] = None,
    result: Optional[dict] = None,
) -> str:
    if result is None:
        result = params.get("result") or params.get("last_result")
    res = result if isinstance(result, dict) else {}
    agent = _clean_str(params.get("agent_id") or res.get("agent_id"), 64)
    request_lines = []
    if agent:
        request_lines.append(f"  Agent: {agent}")
    if params.get("op") or res.get("op"):
        request_lines.append(f"  Op: {_clean_str(params.get('op') or res.get('op'), 32)}")
    if params.get("goal") or res.get("goal"):
        request_lines.append(f"  Goal: {_clean_str(params.get('goal') or res.get('goal'), 240)}")

    def success_lines(r: dict):
        matches = r.get("matches", []) or []
        lines = [
            f"  Recipes: {r.get('recipe_count', 0)}  Matches: {len(matches)}  "
            f"Best: {r.get('best') or '-'}  Coverage: {r.get('coverage_pct', 0)}%  "
            f"Trustworthy: {'yes' if r.get('trustworthy') else 'no'}",
        ]
        for row in matches[:16]:
            if not isinstance(row, dict):
                continue
            reason = row["reasons"][0] if row.get("reasons") else ""
            apps = ",".join(row.get("app_ids", [])[:4])
            lines.append(
                f"  {row.get('score', 0):3d} {row.get('name', '?')} - {reason}"
                + (f" [apps: {apps}]" if apps else "")
            )
        for gap in r.get("gaps", [])[:8]:
            lines.append(f"  Gap: {gap}")
        if r.get("load_params"):
            lines.append(f"  Next (recipe_book.load): {r['load_params']}")
        if r.get("validate_params"):
            lines.append(f"  Next (plan_validate): {r['validate_params']}")
        if r.get("truncated"):
            lines.append("  (capped)")
        return lines

    text = build_interface(
        "recipe_match",
        tab_label,
        request_lines,
        res if res else None,
        success_lines,
        'Not executed yet. Run execute with {"op":"rank","goal":"...","recipes":[{name,steps:[...]}]}.',
    )
    out, was_truncated, _, _ = truncate_lines(text, max_lines=_INTERFACE_LINES, max_chars=10000)
    if was_truncated and "[truncated" not in out:
        out += "\n  ... (interface truncated to keep the tab compact)"
    return out


class RecipeMatchHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_recipe_match_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        agent_id = _clean_str(params.get("agent_id"), 64)
        tab_label = params.get("_tab_label") or params.get("tab_label")
        config = params.get("_app_config") if isinstance(params.get("_app_config"), dict) else {}
        ctx = getattr(self, "ctx", None)
        if not config and agent_id and ctx is not None:
            try:
                config = ctx.get_app_config(agent_id, "recipe_match") or {}
            except Exception:
                config = {}

        result = execute_recipe_match(
            goal=params.get("goal", "") or "",
            recipes=params.get("recipes"),
            known_apps=params.get("known_apps"),
            op=params.get("op", "rank") or "rank",
            min_score=params.get("min_score", config.get("min_score", _DEFAULT_MIN_SCORE)),
            max_recipes=params.get("max_recipes", config.get("max_recipes", _DEFAULT_MAX_RECIPES)),
            max_rows=params.get("max_rows", config.get("max_rows", _DEFAULT_MAX_ROWS)),
            max_chars=params.get("max_chars", config.get("max_chars", _DEFAULT_MAX_CHARS)),
            timeout_seconds=params.get("timeout_seconds", _DEFAULT_TIMEOUT),
            agent_id=agent_id,
        )
        if tab_label and result.get("success"):
            stored = {k: v for k, v in result.items() if not k.startswith("_")}
            result["_update_tabs"] = [{
                "app_id": "recipe_match",
                "tab_label": tab_label,
                "params": {"result": stored, "agent_id": agent_id},
            }]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        if result.get("success"):
            return result.get("past_action_summary") or "recipe_match ran"
        return f"recipe_match failed: {result.get('error', 'unknown error')}"

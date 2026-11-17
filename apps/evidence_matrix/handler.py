from __future__ import annotations

from typing import Optional

from apps._lib.interface import build_interface, join_lines
from core.app.app_manager import AppHandler

_APP_ID = "evidence_matrix"
_OPS = {"add_question", "add_evidence", "set_stance", "list", "matrix", "clear"}
_STANCES = {"supports", "contradicts", "neutral"}
_DEFAULT_MAX_QUESTIONS = 8
_MAX_MAX_QUESTIONS = 20
_DEFAULT_MAX_EVIDENCE = 25
_MAX_MAX_EVIDENCE = 50
_DEFAULT_MAX_TEXT = 200
_MAX_MAX_TEXT = 500
_INTERFACE_LINES = 40

_STANCE_MARK = {"supports": "✓", "contradicts": "✗", "neutral": "·"}

# Per-agent canonical matrix state. The harness rebuilds the action dict on
# every execute (both simulator and AgentRunner), so stored tab params are NOT
# fed back into execute() — they are only rendered by generate_interface().
# Keep the canonical state here, keyed by agent_id, and echo it to _update_tabs
# so the human/agent can observe it in the tab. An explicit `questions` param
# always wins (lets a human seed or transplant state via the simulator).
_MATRICES: dict[str, dict] = {}


def _matrix_key(agent_id) -> str:
    return str(agent_id or "")


def _coerce_int(value, default: int, lo: int, hi: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = default
    return max(lo, min(hi, n))


def _cap(value, limit: int) -> str:
    if value is None:
        return ""
    return " ".join(str(value).split())[:limit]


def _normalize_evidence(raw, max_text: int) -> list[dict]:
    if not isinstance(raw, list):
        return []
    rows: list[dict] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        stance = str(item.get("stance") or "supports").strip().lower()
        if stance not in _STANCES:
            stance = "neutral"
        rows.append({
            "claim": _cap(item.get("claim"), max_text),
            "source": _cap(item.get("source"), max_text),
            "stance": stance,
            "confidence": _coerce_int(item.get("confidence"), 1, 0, 3),
        })
    return rows


def _normalize_questions(raw, max_text: int, max_evidence: int) -> list[dict]:
    if not isinstance(raw, list):
        return []
    questions: list[dict] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        text = _cap(item.get("text"), max_text)
        if not text:
            continue
        evidence = _normalize_evidence(item.get("evidence"), max_text)[:max_evidence]
        questions.append({"text": text, "evidence": evidence})
    return questions


def _analyse(questions: list[dict]) -> tuple[list[dict], list[str], str, int]:
    """Return (conflicts, gaps, readiness, answered_count)."""
    conflicts: list[dict] = []
    gaps: list[str] = []
    answered = 0
    for q in questions:
        evidence = q["evidence"]
        if not evidence:
            gaps.append(q["text"])
            continue
        by_claim: dict[str, dict] = {}
        for row in evidence:
            slot = by_claim.setdefault(row["claim"], {"supports": 0, "contradicts": 0})
            if row["stance"] in slot:
                slot[row["stance"]] += 1
        q_conflict = False
        for claim, slot in by_claim.items():
            if slot["supports"] and slot["contradicts"]:
                q_conflict = True
                conflicts.append({
                    "question": q["text"],
                    "claim": claim,
                    "supports": slot["supports"],
                    "contradicts": slot["contradicts"],
                })
        if not q_conflict:
            answered += 1
    readiness = f"{answered}/{len(questions)}, conflicts={len(conflicts)}, gaps={len(gaps)}"
    return conflicts, gaps, readiness, answered


def execute_evidence_matrix(
    params: dict, config: Optional[dict] = None, state: Optional[dict] = None
) -> dict:
    config = config if isinstance(config, dict) else {}
    state = state if isinstance(state, dict) else {}
    op = str(params.get("op") or "matrix").strip().lower()
    max_questions = _coerce_int(
        params.get("max_questions", config.get("max_questions", _DEFAULT_MAX_QUESTIONS)),
        _DEFAULT_MAX_QUESTIONS, 1, _MAX_MAX_QUESTIONS,
    )
    max_evidence = _coerce_int(
        params.get("max_evidence", config.get("max_evidence", _DEFAULT_MAX_EVIDENCE)),
        _DEFAULT_MAX_EVIDENCE, 1, _MAX_MAX_EVIDENCE,
    )
    max_text = _coerce_int(
        config.get("max_text_chars", _DEFAULT_MAX_TEXT),
        _DEFAULT_MAX_TEXT, 1, _MAX_MAX_TEXT,
    )

    incoming = params.get("questions")
    questions = _normalize_questions(
        incoming if isinstance(incoming, list) else state.get("questions"),
        max_text, max_evidence,
    )
    original = [{"text": q["text"], "evidence": [dict(e) for e in q["evidence"]]} for q in questions]
    error = ""

    if op not in _OPS:
        error = f"Unknown op: {op}"
    elif op == "add_question":
        text = _cap(params.get("question"), max_text)
        if not text:
            error = "question text is required for op=add_question"
        elif any(q["text"] == text for q in questions):
            error = f"duplicate question: {text}"
        else:
            questions.append({"text": text, "evidence": []})
            if len(questions) > max_questions:
                questions = questions[-max_questions:]
    elif op == "add_evidence":
        qidx = _coerce_int(params.get("question_index"), 0, 0, 10 ** 9)
        claim = _cap(params.get("claim"), max_text)
        stance = str(params.get("stance") or "supports").strip().lower()
        if not (1 <= qidx <= len(questions)):
            error = f"question_index {qidx} out of range (1..{len(questions)})"
        elif stance not in _STANCES:
            error = f"invalid stance {stance!r} (want supports|contradicts|neutral)"
        elif not claim:
            error = "claim text is required for op=add_evidence"
        else:
            row = {
                "claim": claim,
                "source": _cap(params.get("source"), max_text),
                "stance": stance,
                "confidence": _coerce_int(params.get("confidence"), 1, 0, 3),
            }
            questions[qidx - 1]["evidence"].append(row)
            if len(questions[qidx - 1]["evidence"]) > max_evidence:
                questions[qidx - 1]["evidence"] = questions[qidx - 1]["evidence"][-max_evidence:]
    elif op == "set_stance":
        qidx = _coerce_int(params.get("question_index"), 0, 0, 10 ** 9)
        evidx = _coerce_int(params.get("evidence_index"), 0, 0, 10 ** 9)
        stance = str(params.get("stance") or "supports").strip().lower()
        if not (1 <= qidx <= len(questions)):
            error = f"question_index {qidx} out of range (1..{len(questions)})"
        elif not (1 <= evidx <= len(questions[qidx - 1]["evidence"])):
            error = f"evidence_index {evidx} out of range (1..{len(questions[qidx - 1]['evidence'])})"
        elif stance not in _STANCES:
            error = f"invalid stance {stance!r} (want supports|contradicts|neutral)"
        else:
            row = questions[qidx - 1]["evidence"][evidx - 1]
            row["stance"] = stance
            row["confidence"] = _coerce_int(params.get("confidence"), row["confidence"], 0, 3)
    elif op == "clear":
        questions = []
    # op == "list" / "matrix": no mutation

    if error:
        questions = original  # invalid op/index/text leaves the matrix untouched

    conflicts, gaps, readiness, _answered = _analyse(questions)
    evidence_count = sum(len(q["evidence"]) for q in questions)
    summary = (
        f"evidence_matrix: {op} -> readiness={readiness}, "
        f"conflicts={len(conflicts)}, gaps={len(gaps)}"
        + (f" (error: {error})" if error else "")
    )
    result = {
        "success": not error,
        "op": op,
        "questions": questions,
        "question_count": len(questions),
        "evidence_count": evidence_count,
        "conflicts": conflicts,
        "gaps": gaps,
        "readiness": readiness,
        "past_action_summary": summary,
    }
    if error:
        result["error"] = error
    return result


def _cap_lines(lines: list[str], limit: int = _INTERFACE_LINES) -> list[str]:
    if len(lines) <= limit:
        return lines
    return lines[: limit - 1] + [f"  ... ({len(lines) - limit + 1} more lines omitted)"]


def _render_preview(questions: list[dict]) -> list[str]:
    lines: list[str] = []
    for qidx, q in enumerate(questions, 1):
        _conflicts, gaps, _readiness, _answered = _analyse([q])
        flags = []
        if gaps:
            flags.append("GAP")
        if any(
            e["stance"] == "supports" for e in q["evidence"]
        ) and any(e["stance"] == "contradicts" for e in q["evidence"]):
            flags.append("CONFLICT")
        tag = f" [{'/'.join(flags)}]" if flags else ""
        lines.append(f"  Q{qidx} {q['text']}{tag}")
        for e in q["evidence"]:
            mark = _STANCE_MARK.get(e["stance"], "·")
            src = f" ({e['source']}" if e["source"] else " ("
            lines.append(
                f"    {mark} {e['claim']}{src}, c{e['confidence']})"
            )
    return lines


def generate_evidence_matrix_interface(
    params: dict, tab_label: Optional[str] = None
) -> str:
    max_text = _coerce_int(params.get("max_text_chars"), _DEFAULT_MAX_TEXT, 1, _MAX_MAX_TEXT)
    questions = _normalize_questions(params.get("questions"), max_text, _MAX_MAX_EVIDENCE)
    last_op = str(params.get("last_op") or "")
    last_error = params.get("last_error") or ""
    _conflicts, gaps, readiness, _answered = _analyse(questions)

    result = None
    if questions or last_op:
        # success=True for rendering: success_lines still shows the matrix on error.
        result = {
            "success": True,
            "questions": questions,
            "conflicts": _conflicts,
            "gaps": gaps,
            "readiness": readiness,
            "last_op": last_op,
            "error": last_error,
        }

    def success_lines(res: dict):
        lines: list[str] = []
        if res.get("error"):
            lines.append(f"  Error: {res['error']}")
        lines.extend(_render_preview(res["questions"]))
        return lines

    rendered = build_interface(
        _APP_ID,
        tab_label,
        [f"  Readiness: {readiness}"],
        result,
        success_lines,
        'Not executed yet. Run execute with {"op": "add_question", "question": "..."}.',
    )
    return join_lines(_cap_lines(rendered.splitlines()))


def _app_config_from(params: dict, handler: Optional[AppHandler] = None) -> dict:
    config = params.get("_app_config")
    if isinstance(config, dict):
        return config
    if handler is not None:
        try:
            loaded = handler.ctx.get_app_config(params.get("agent_id", ""), _APP_ID)
            if isinstance(loaded, dict):
                return loaded
        except Exception:
            pass
    return {}


class EvidenceMatrixHandler(AppHandler):
    def generate_interface(self, params: dict, tab_label: Optional[str] = None) -> str:
        return generate_evidence_matrix_interface(params, tab_label=tab_label)

    def execute(self, params: dict) -> dict:
        agent_id = params.get("agent_id")
        config = _app_config_from(params, self)
        key = _matrix_key(agent_id)
        state = _MATRICES.get(key, {})
        result = execute_evidence_matrix(params, config=config, state=state)

        last_op = result.get("op") or "matrix"
        last_error = result.get("error", "")
        # Persist canonical state per agent (in-memory, bounded by caps).
        _MATRICES[key] = {
            "questions": result["questions"],
            "last_op": last_op,
            "last_error": last_error,
        }

        tab_label = params.get("_tab_label") or params.get("tab_label")
        if tab_label:
            result["_update_tabs"] = [{
                "app_id": _APP_ID,
                "tab_label": tab_label,
                "params": {
                    "questions": result["questions"],
                    "last_op": last_op,
                    "last_error": last_error,
                    "agent_id": agent_id,
                },
            }]
        return result

    def get_action_summary(self, params: dict, result: dict) -> Optional[str]:
        return result.get("past_action_summary") or (
            f"evidence_matrix: {result.get('op', 'matrix')}"
        )

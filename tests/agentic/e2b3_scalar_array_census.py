#!/usr/bin/env python3
"""E2b3: natural-occurrence census of the scalar-array command row.

The array branch of the command parser records a bounded assistant row for
every non-object element of a JSON-array reply
(``{"error": "Each item must be a JSON object", "raw": ...}``,
``command_input.array_element_error``).  E2b/E2b2 forced that path on purpose;
this census asks whether it ever happens *naturally*: it scans the saved raw
corpus (evaluator reports, run event streams, probe artifacts and rendered
contexts), records every hit with the artifact it lives in, and joins it to
the run status and rung when the artifact carries them.  It also censuses the
``empty_response`` population by rung, because a natural scalar-only array
would land there (the array is consumed with no commands, so the turn ends
command-less).

No model spend - saved corpus only.

Usage:
    python3 tests/agentic/e2b3_scalar_array_census.py \
        [--raw-dir ~/cognithor-research/raw] [--json-out FILE]
"""

from __future__ import annotations

import argparse
import collections
import json
import os
import re

NEEDLE = "Each item must be a JSON object"
_MODEL_RE = re.compile(r"opencode-go-([a-z0-9.\-]+?)-E\d", re.IGNORECASE)
_TS_RE = re.compile(r"^(\d{8}-\d{6})")


def _experiment(name: str) -> str:
    # E2b2 contains E2b - longest tag first.
    for tag in ("E2b2", "E2b", "E2b3"):
        if tag in name:
            return tag
    return "other"


def _rung(name: str, model_ref) -> str:
    if isinstance(model_ref, str) and model_ref:
        return re.split(r"::|/", model_ref)[-1]
    m = _MODEL_RE.search(name)
    return m.group(1) if m else "unknown"


def _role(name: str) -> str:
    if name.endswith("-run.json"):
        return "run-record"
    if name.endswith("-context-before.txt"):
        return "context-before"
    if name.endswith("-context-after.txt"):
        return "context-after"
    if name.endswith(".diff"):
        return "patch"
    if name.endswith(".txt"):
        return "text"
    if name.endswith(".json"):
        if "summary" in name:
            return "summary"
        if "autopsy" in name or "census" in name:
            return "analysis"
        return "result-json"
    return "other"


def _walk_strings(node, path=""):
    """Yield (json_path, string) for every string value in a parsed document."""
    if isinstance(node, dict):
        for key, value in node.items():
            yield from _walk_strings(value, f"{path}.{key}")
    elif isinstance(node, list):
        for index, value in enumerate(node):
            yield from _walk_strings(value, f"{path}[{index}]")
    elif isinstance(node, str):
        yield path, node


def _nearest_status(node, path):
    """Best-effort run status for a hit at ``path``: the document's own
    status/result fields, or the status of the dict that owns the row."""
    if not path:
        return None
    # Walk the path back up and return the first 'status' found in a parent.
    parts = re.findall(r"\.([A-Za-z_]+)|\[(\d+)\]", path)
    cur = node
    chain = [cur]
    for key, index in parts:
        try:
            cur = cur[key] if key else cur[int(index)]
        except (KeyError, IndexError, TypeError):
            break
        chain.append(cur)
    for parent in reversed(chain):
        if isinstance(parent, dict):
            if "status" in parent and isinstance(parent["status"], str):
                return parent["status"]
            if "label" in parent and isinstance(parent["label"], str):
                return parent["label"]
    return None


def census(raw_dir: str) -> dict:
    files_scanned = 0
    hits = []
    empty_by_rung = collections.Counter()
    empty_turn1_by_rung = collections.Counter()
    runs_by_rung = collections.Counter()
    report_goals_by_rung = collections.Counter()
    report_empty_by_rung = collections.Counter()
    report_empty_turn1_by_rung = collections.Counter()

    for root, _dirs, names in os.walk(raw_dir):
        for name in sorted(names):
            path = os.path.join(root, name)
            files_scanned += 1
            try:
                with open(path, "r", encoding="utf-8", errors="ignore") as fh:
                    text = fh.read()
            except OSError:
                continue

            doc = None
            if name.endswith(".json"):
                try:
                    doc = json.loads(text)
                except ValueError:
                    doc = None

            if isinstance(doc, dict) and isinstance(doc.get("run"), dict):
                run = doc["run"]
                rung = _rung(name, run.get("model_ref"))
                runs_by_rung[rung] += 1
                status = run.get("status")
                if status == "empty_response":
                    empty_by_rung[rung] += 1
                    if int(run.get("turn_count") or 0) <= 1:
                        empty_turn1_by_rung[rung] += 1

            # Evaluator reports: one row per goal, with the run status.
            if isinstance(doc, dict) and isinstance(doc.get("results"), list):
                rung = _rung(name, doc.get("model_ref"))
                for task in doc["results"]:
                    for goal in (task or {}).get("goals", []) or []:
                        report_goals_by_rung[rung] += 1
                        if goal.get("status") == "empty_response":
                            report_empty_by_rung[rung] += 1
                            if int(goal.get("turn_count") or 0) <= 1:
                                report_empty_turn1_by_rung[rung] += 1

            count = text.count(NEEDLE)
            if not count:
                continue

            model_ref = doc.get("model_ref") if isinstance(doc, dict) else None
            status = None
            arm = None
            if isinstance(doc, dict):
                arm = doc.get("arm")
                result = doc.get("result")
                if isinstance(result, dict):
                    status = result.get("status")
                    arm = arm or result.get("label")

            # Per-hit paths inside the parsed document (row-level instances).
            instances = []
            if doc is not None:
                for json_path, value in _walk_strings(doc):
                    if NEEDLE in value:
                        instances.append(
                            {
                                "path": json_path,
                                "status": _nearest_status(doc, json_path),
                                "content": value[:200],
                            }
                        )

            hits.append(
                {
                    "file": os.path.relpath(path, raw_dir),
                    "role": _role(name),
                    "experiment": _experiment(name),
                    "rung": _rung(name, model_ref),
                    "status": status,
                    "arm": arm,
                    "text_occurrences": count,
                    "instances": instances,
                }
            )

    per_arm = {}
    for hit in hits:
        if not hit["instances"]:
            continue
        key = f"{hit['experiment']}:{hit['arm'] or hit['role']}"
        entry = per_arm.setdefault(
            key,
            {
                "files": 0,
                "emitted_rows": 0,
                "echoed_rows": 0,
                "emitted_statuses": collections.Counter(),
                "echoed_statuses": collections.Counter(),
            },
        )
        entry["files"] += 1
        for inst in hit["instances"]:
            if "new_rows" in inst["path"]:
                entry["emitted_rows"] += 1
                entry["emitted_statuses"][inst["status"] or "unknown"] += 1
            else:
                entry["echoed_rows"] += 1
                entry["echoed_statuses"][inst["status"] or "unknown"] += 1

    natural = [h for h in hits if h["experiment"] not in ("E2b", "E2b2")]

    return {
        "raw_dir": raw_dir,
        "files_scanned": files_scanned,
        "needle": NEEDLE,
        "files_with_needle": len(hits),
        "text_occurrences": sum(h["text_occurrences"] for h in hits),
        "natural_files": len(natural),
        "natural_occurrences": sum(h["text_occurrences"] for h in natural),
        "by_experiment_rung_role": {
            f"{experiment} | {rung} | {role}": n
            for (experiment, rung, role), n in sorted(
                collections.Counter(
                    (h["experiment"], h["rung"], h["role"]) for h in hits
                ).items()
            )
        },
        "per_arm": {
            key: {
                "files": entry["files"],
                "emitted_rows": entry["emitted_rows"],
                "emitted_statuses": dict(entry["emitted_statuses"]),
                "echoed_rows": entry["echoed_rows"],
                "echoed_statuses": dict(entry["echoed_statuses"]),
            }
            for key, entry in sorted(per_arm.items())
        },
        "runs_by_rung": dict(runs_by_rung),
        "empty_response_runs_by_rung": dict(empty_by_rung),
        "empty_response_turn1_runs_by_rung": dict(empty_turn1_by_rung),
        "report_goals_by_rung": dict(report_goals_by_rung),
        "report_empty_response_by_rung": dict(report_empty_by_rung),
        "report_empty_response_turn1_by_rung": dict(report_empty_turn1_by_rung),
        "hits": hits,
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--raw-dir",
        default=os.path.expanduser("~/cognithor-research/raw"),
        help="directory holding the saved raw artifacts",
    )
    parser.add_argument("--json-out", help="write the census JSON here")
    args = parser.parse_args(argv)

    summary = census(args.raw_dir)
    payload = json.dumps(summary, indent=2)
    if args.json_out:
        with open(args.json_out, "w", encoding="utf-8") as fh:
            fh.write(payload + "\n")
    print(
        json.dumps(
            {key: value for key, value in summary.items() if key != "hits"},
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

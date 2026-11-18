MANIFEST = {
    "app_id": "failure_cluster",
    "name": "Failure Cluster",
    "description": (
        "Deterministic offline failure-signature grouper for the coding loop: "
        "normalize test_report-shaped failures, union near-duplicate error "
        "signatures, emit capped clusters with a representative, member tests, "
        "a root-cause category and a distinct-causes count plus ready-to-paste "
        "bug_repro / traceback_explain / test_selector handoffs. Stdlib, "
        "tab-state, no I/O, no test execution."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🧯",
    "parameters": [
        {"name": "op", "type": "string", "description": "cluster|record|list|clear (default cluster). cluster groups failures_json or a recorded run; record stores a named run.", "required": False, "default": "cluster", "enum": ["cluster", "record", "list", "clear"]},
        {"name": "failures_json", "type": "string", "description": "JSON list of {name,status?,reason?,message?,traceback?,path?} failures (test_report shape) or raw traceback strings; accepted as string or native list.", "required": False, "default": "[]"},
        {"name": "name", "type": "string", "description": "Named run for record/list/clear (empty = current).", "required": False, "default": ""},
        {"name": "threshold", "type": "string", "description": "Minimum shingle-Dice similarity to join two failure signatures (0-1, default 0.55). String: validated in handler.", "required": False, "default": "0.55"},
        {"name": "failed_only", "type": "boolean", "description": "Ignore rows whose status is a passing status (default true).", "required": False, "default": True},
        {"name": "max_failures", "type": "integer", "description": "Max failures consumed (1-100, default 40).", "required": False, "default": 40},
        {"name": "max_clusters", "type": "integer", "description": "Max clusters emitted (1-20, default 12).", "required": False, "default": 12},
        {"name": "max_chars", "type": "integer", "description": "Per signature/reason char cap (1-500, default 200); paste-able handoff hints use a separate 1200-char cap.", "required": False, "default": 200},
        {"name": "state_json", "type": "string", "description": "Capped JSON seed/transplant of the recorded-run registry; wins over tab state when supplied.", "required": False},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the op ran (a zero-cluster/no-failure result is valid).", "required": True},
        {"name": "op", "type": "string", "description": "Operation applied.", "required": False},
        {"name": "run_name", "type": "string", "description": "Recorded run used (or empty for inline clustering).", "required": False},
        {"name": "failure_count", "type": "integer", "description": "Failures consumed after filtering/caps.", "required": False},
        {"name": "distinct_causes", "type": "integer", "description": "Number of clusters (estimated distinct root causes).", "required": False},
        {"name": "grouped_count", "type": "integer", "description": "Failures that joined a cluster of size >1.", "required": False},
        {"name": "singletons", "type": "integer", "description": "Clusters of size 1.", "required": False},
        {"name": "clusters", "type": "list", "description": "Capped [{representative,category,members:[names],count,reason}] rows, largest cluster first.", "required": False},
        {"name": "category_counts", "type": "object", "description": "Counts per root-cause category (import/attribute/type/assertion/timeout/io/permission/dependency/syntax/data/other).", "required": False},
        {"name": "top_cluster", "type": "string", "description": "Short label of the largest cluster (category + representative).", "required": False},
        {"name": "repro_hint", "type": "string", "description": "Ready-to-paste bug_repro params for the top cluster's representative failure.", "required": False},
        {"name": "explain_hint", "type": "string", "description": "Ready-to-paste traceback_explain params for the representative traceback.", "required": False},
        {"name": "selector_hint", "type": "string", "description": "Ready-to-paste test_selector params for the top cluster's member test names.", "required": False},
        {"name": "runs", "type": "list", "description": "Capped [{name,failures}] rows for op=list.", "required": False},
        {"name": "truncated", "type": "boolean", "description": "True when failures/clusters/rows/chars were capped.", "required": False},
        {"name": "error", "type": "string", "description": "Clean error on malformed failures_json, empty input, bad cap/threshold or unknown op.", "required": False},
        {"name": "agent_id", "type": "string", "description": "Agent that ran the clustering (runner-injected).", "required": False},
        {"name": "state_json", "type": "string", "description": "Full capped JSON recorded-run registry; pass back via state_json for the offline path.", "required": False},
    ],
    "config_schema": [
        {"name": "threshold", "type": "string", "label": "Similarity Threshold", "description": "Shingle-Dice similarity to join failures (0-1).", "required": False, "default": "0.55"},
        {"name": "max_failures", "type": "integer", "label": "Max Failures", "description": "Maximum failures consumed (1-100).", "required": False, "default": 40},
        {"name": "max_clusters", "type": "integer", "label": "Max Clusters", "description": "Maximum clusters emitted (1-20).", "required": False, "default": 12},
        {"name": "max_chars", "type": "integer", "label": "Max Chars", "description": "Per signature/reason/hint char cap (1-500).", "required": False, "default": 200},
    ],
}

MANIFEST = {
    "app_id": "run_diagnose",
    "name": "Run Diagnose",
    "description": (
        "Mid/post-run diagnostic pipeline: one mode param selects check/drift/"
        "diagnose/replan/report/bridge/shape/lineage lenses. Adherence, "
        "criterion ownership, fresh plans and verdicts share one pipeline; "
        "observed-vs-expected shapes, coercion and lineage share one value "
        "lens. Stdlib, tab-state, no I/O."
    ),
    "version": "1.0.0",
    "author": "ideate",
    "icon": "🩺",
    "parameters": [
        {"name": "mode", "type": "string", "required": True,
         "description": "Lens to run (one per call); all lenses share one comparison engine.",
         "enum": ["check", "drift", "diagnose", "replan", "report", "bridge", "shape", "lineage"]},
        {"name": "op", "type": "string", "required": False, "default": "run",
         "description": "Per-mode op: check=check|set; drift=analyze; diagnose=trace; replan=plan; "
                        "report=build; bridge=map; shape=observe|diff; lineage=record|trace."},
        {"name": "state_json", "type": "string", "required": False, "default": "",
         "description": "JSON seed/transplant of the survivor state (shape/lineage registries); wins over tab state."},
        {"name": "max_rows", "type": "integer", "required": False, "default": 20,
         "description": "Max finding/step/field rows emitted (1-60)."},
        {"name": "max_chars", "type": "integer", "required": False, "default": 300,
         "description": "Per field/string char cap (1-1000)."},
        {"name": "plan_json", "type": "string", "required": False, "default": "[]",
         "description": "JSON planned steps [{label,app_id,produces?,consumes?}] for drift/replan."},
        {"name": "actual_json", "type": "string", "required": False, "default": "[]",
         "description": "JSON actual trace [{label,status,...}] for drift; accepts {steps:[...]}."},
        {"name": "goal_json", "type": "string", "required": False, "default": "{}",
         "description": "JSON goal {text?,criteria:[{id,condition?,field?,value?,met?}]} for diagnose/replan/report."},
        {"name": "trace_json", "type": "string", "required": False, "default": "{}",
         "description": "JSON run trace {steps:[{step,app_id,status,summary,fields?}]} or a bare list."},
        {"name": "expect_json", "type": "string", "required": False, "default": "{}",
         "description": "check expectation {required:{key:type},forbid:[],non_empty:[],rules:{}} or a baseline shape."},
        {"name": "shapes_json", "type": "string", "required": False, "default": "{}",
         "description": "shape diff input {baseline:{key:sample},observed:{key:sample}}; observe returns a ready snapshot."},
        {"name": "mapping_json", "type": "string", "required": False, "default": "[]",
         "description": "bridge rules [{target,source_path,type?,default?,required?}] read from opts.source."},
        {"name": "edges_json", "type": "string", "required": False, "default": "[]",
         "description": "lineage edges [{field,step?,source_step?,source_field?,status?,as_of?}]."},
        {"name": "opts_json", "type": "string", "required": False, "default": "{}",
         "description": "Per-mode payload/knob bag: check={result,context,strict}; drift={match_mode,ignore_labels}; "
                        "diagnose={links,checks,cards}; replan={criteria_status,catalog,effects}; "
                        "report={flags,values,costs,outcome,drifted}; bridge={source,strict}; "
                        "shape={app_id,params,result,side,strict_types,threshold}; "
                        "lineage={target_fields,as_of,stale_after_seconds,untrusted_statuses,require_check,checks}."},
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "required": True,
         "description": "True when the lens ran (a failed/partial/tainted verdict is a valid result)."},
        {"name": "mode", "type": "string", "description": "Lens executed."},
        {"name": "op", "type": "string", "description": "Per-mode operation applied."},
        {"name": "verdict", "type": "string", "description": "Comparable verdict across all lenses."},
        {"name": "counts", "type": "object", "description": "Capped counts for the lens."},
        {"name": "rows", "type": "list", "description": "Capped primary finding rows."},
        {"name": "adherence", "type": "string", "description": "Plan adherence 0-1 (drift mode)."},
        {"name": "first_divergence", "type": "string", "description": "First non-matched plan step (drift mode)."},
        {"name": "redo_queue", "type": "string", "description": "Ordered repair steps for unmet criteria (diagnose mode)."},
        {"name": "remaining_steps", "type": "string", "description": "Fresh remaining-step plan JSON (replan mode)."},
        {"name": "report", "type": "string", "description": "Compact human-readable retrospective (report/lineage)."},
        {"name": "passed", "type": "boolean", "description": "Step acceptance result (check mode)."},
        {"name": "breaking", "type": "boolean", "description": "True when a shape change breaks downstream tokens (shape)."},
        {"name": "resolved_params", "type": "string", "description": "Ready-to-paste bridged params JSON (bridge mode)."},
        {"name": "valid", "type": "boolean", "description": "True when every required bridge target resolved."},
        {"name": "trustworthy", "type": "boolean", "description": "True when no traced value carries a taint flag (lineage)."},
        {"name": "shapes_json", "type": "string", "description": "Ready-to-paste shape snapshot from an observe op."},
        {"name": "truncated", "type": "boolean", "description": "True when any row/char/cap was hit."},
        {"name": "error", "type": "string", "description": "Clean error on invalid mode/op/caps or malformed JSON."},
        {"name": "state_json", "type": "string", "description": "Full capped state; pass back via state_json for the offline path."},
    ],
    "config_schema": [
        {"name": "max_rows", "type": "integer", "label": "Max Rows",
         "description": "Maximum finding/step rows kept (1-60).", "required": False, "default": 20},
        {"name": "max_chars", "type": "integer", "label": "Max Chars",
         "description": "Per-field char cap (1-1000).", "required": False, "default": 300},
    ],
}

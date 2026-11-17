MANIFEST = {
    "app_id": "cron_job",
    "name": "Cron Job",
    "description": (
        "Recurring tasks on the agent's own simulated clock. One-shot alarms "
        "already exist via the time/alarm tab; this app adds repetition: define "
        "a job with an interval, check for due jobs on each agent turn, and "
        "surface fired jobs as tabs while advancing their next run. State is "
        "capped per agent and firing is bounded per check."
    ),
    "version": "1.0.0",
    "author": "dept/mem",
    "icon": "⏰",
    "parameters": [
        {
            "name": "action",
            "type": "string",
            "description": "One of: list (default), create, check, cancel",
            "required": False,
            "default": "list",
            "enum": ["list", "create", "check", "cancel"],
        },
        {
            "name": "job_id",
            "type": "string",
            "description": "Job id for cancel",
            "required": False,
            "default": "",
        },
        {
            "name": "name",
            "type": "string",
            "description": "Job name for create",
            "required": False,
            "default": "",
        },
        {
            "name": "message",
            "type": "string",
            "description": "Message surfaced when the job fires",
            "required": False,
            "default": "",
        },
        {
            "name": "interval",
            "type": "string",
            "description": "Recurrence interval: 30s, 5m, 2h, 1d, or integer seconds (1-2592000)",
            "required": False,
            "default": "5m",
        },
        {
            "name": "enabled",
            "type": "boolean",
            "description": "Whether a created job is enabled",
            "required": False,
            "default": True,
        },
    ],
    "outputs": [
        {"name": "success", "type": "boolean", "description": "True when the action completed", "required": True},
        {"name": "action", "type": "string", "description": "Action performed", "required": False},
        {"name": "agent_id", "type": "string", "description": "Agent owning the jobs", "required": False},
        {"name": "jobs", "type": "list", "description": "Job summaries", "required": False},
        {"name": "job_count", "type": "integer", "description": "Number of jobs", "required": False},
        {"name": "fired", "type": "list", "description": "Jobs that fired on this check", "required": False},
        {"name": "fired_count", "type": "integer", "description": "Number of jobs fired", "required": False},
        {"name": "next_run_in_seconds", "type": "integer", "description": "Seconds until the next job fires", "required": False},
        {"name": "agent_time", "type": "string", "description": "Agent clock time at execution", "required": False},
        {"name": "error", "type": "string", "description": "Error message when unsuccessful", "required": False},
    ],
    "config_schema": [
        {
            "name": "max_jobs",
            "type": "integer",
            "label": "Max Jobs Per Agent",
            "description": "Hard cap on stored jobs per agent (1-200).",
            "required": False,
            "default": 50,
        },
        {
            "name": "max_fires_per_check",
            "type": "integer",
            "label": "Max Fires Per Check",
            "description": "Hard cap on jobs fired in a single check (1-20).",
            "required": False,
            "default": 5,
        },
        {
            "name": "max_wait_seconds",
            "type": "integer",
            "label": "Max Wait Seconds",
            "description": "Upper bound on the emitted _wait_seconds hint (1-3600).",
            "required": False,
            "default": 300,
        },
    ],
    "timeout_seconds": 10,
}

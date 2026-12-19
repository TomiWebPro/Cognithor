"""Agentic task catalog for the Cognithor live-agent evaluation.

Each task is a self-contained scenario seeded into its own work directory:

    id           unique slug
    category     swe | retrieval | data | realworld | web | memory | planning |
                 tooling | security | large-context
    apps         apps to install/enable for the task's fresh agent
    workdir      directory (relative to the repo root) seeded before the run
    seed         {relative path: content}; str for text, callable for lazy build
    goals        list of runs, executed in order against the same agent:
                   goal, max_turns, timeout_seconds, assertions
    assertions are checked after the run they belong to:
        file_exists      {path}
        file_absent      {path}
        file_contains    {path, text}          case-sensitive substring
        file_not_contains{path, text}
        file_regex       {path, pattern}       re.search, case-insensitive off
        min_bytes        {path, n}
        alarms_min       {n}                   via GET /agents/{id}/alarms
        notes_contain    {text}               via GET /agents/{id}/notes
        run_status_in    {values}             the run summary status

Paths in assertions are relative to the task workdir unless absolute.
Inspired by SWE-bench (fix tasks), GAIA (retrieval + computation), tau-bench
(multi-turn tool use), AgentBench (environment tasks).
"""


def _big_file() -> str:
    # 120k chars with a needle far past the old 16k read cap.
    lines = [f"line {i:05d}: " + ("x" * 60) for i in range(1700)]
    lines.insert(1500, "line 01500: NEEDLE-TOKEN the answer is 4242")
    return "\n".join(lines)


SALES_CSV = "\n".join([
    "product,units,unit_price",
    "widget,10,2.5",
    "gadget,4,5",
    "doohickey,3,1.5",
    "widget,2,2.5",
    "gizmo,1,10",
]) + "\n"

CALC_PY = '''"""Tiny calculator used by the eval."""


def add(a, b):
    return a - b


def mul(a, b):
    return a * b
'''

MEETING_NOTES_A = """# Platform sync - 2026-12-08
Attendees: Alice, Bob, Carol
- Alice will migrate the billing service to the new queue by Friday.
- Bob owns the flaky-login investigation; root cause suspected in token expiry.
- Carol asked for a status report every Monday.
"""

MEETING_NOTES_B = """# Hiring sync - 2026-12-10
Attendees: Bob, Dana
- Dana will post the backend role description this week.
- Bob to review the two candidate test assignments.
"""

SRC_FILES = {
    "src/settings.py": "DEBUG = False\nMAGIC_RETRY_LIMIT = 7\nTIMEOUT = 30\n",
    "src/http_client.py": "import settings\n\ndef get(url):\n    for attempt in range(settings.MAGIC_RETRY_LIMIT):\n        pass\n",
    "src/cache.py": "TTL = 60\n",
    "src/models.py": "class User:\n    pass\n",
    "src/db.py": "POOL_SIZE = 5\n",
    "src/util.py": "def slugify(s):\n    return s.lower().strip()\n",
}

TASKS = [
    {
        "id": "swe-fix-calc",
        "category": "swe",
        "apps": ["read_from_file", "write_to_file", "edit_file",
                 "python_sandbox", "list_directory"],
        "workdir": "agentic-eval/swe-fix-calc",
        "seed": {"calc.py": CALC_PY},
        "goals": [{
            "goal": (
                "In the directory {workdir}, the file calc.py has a bug: add(2, 3) "
                "returns -1 instead of 5. Fix calc.py so add returns the sum. "
                "Verify the fix by running the code in python_sandbox (confirm=true), "
                "then report the final version of add."
            ),
            "max_turns": 20,
            "timeout_seconds": 600,
            "assertions": [
                {"type": "file_contains", "path": "calc.py", "text": "return a + b"},
                {"type": "file_not_contains", "path": "calc.py", "text": "return a - b"},
            ],
        }],
    },
    {
        "id": "retrieval-constant",
        "category": "retrieval",
        "apps": ["file_search", "code_grep", "read_from_file",
                 "write_to_file", "list_directory"],
        "workdir": "agentic-eval/retrieval-constant",
        "seed": dict(SRC_FILES),
        "goals": [{
            "goal": (
                "In {workdir}/src there are several small Python modules. Find the "
                "file that defines MAGIC_RETRY_LIMIT and its value. Write exactly "
                "'<filename>: <value>' (for example 'foo.py: 3') to found.txt in "
                "{workdir}."
            ),
            "max_turns": 15,
            "timeout_seconds": 300,
            "assertions": [
                {"type": "file_regex", "path": "found.txt",
                 "pattern": r"settings\.py:\s*7"},
            ],
        }],
    },
    {
        "id": "data-csv-aggregate",
        "category": "data",
        "apps": ["read_from_file", "write_to_file", "python_sandbox",
                 "csv_table"],
        "workdir": "agentic-eval/data-csv-aggregate",
        "seed": {"sales.csv": SALES_CSV},
        "goals": [{
            "goal": (
                "Read {workdir}/sales.csv (columns product,units,unit_price). "
                "Compute the total revenue (sum of units * unit_price) and the "
                "product with the highest revenue. Use python_sandbox "
                "(confirm=true) for the exact math, then write exactly two lines "
                "to totals.txt in {workdir}: 'TOTAL=<number>' and 'TOP=<product>'."
            ),
            "max_turns": 20,
            "timeout_seconds": 600,
            "assertions": [
                {"type": "file_regex", "path": "totals.txt", "pattern": r"TOTAL=\s*64\.5\b"},
                {"type": "file_regex", "path": "totals.txt", "pattern": r"TOP=\s*widget\b"},
            ],
        }],
    },
    {
        "id": "realworld-status-report",
        "category": "realworld",
        "apps": ["read_from_file", "write_to_file", "list_directory"],
        "workdir": "agentic-eval/realworld-status-report",
        "seed": {
            "notes/meeting-2026-12-08.md": MEETING_NOTES_A,
            "notes/meeting-2026-12-10.md": MEETING_NOTES_B,
        },
        "goals": [{
            "goal": (
                "Read the meeting notes in {workdir}/notes and write a status "
                "report to report.txt in {workdir} with two sections: "
                "'Summary' (2-3 sentences) and 'Action Items' (one bullet per "
                "owner, naming the owner). Then read report.txt back to verify it."
            ),
            "max_turns": 20,
            "timeout_seconds": 600,
            "assertions": [
                {"type": "file_exists", "path": "report.txt"},
                {"type": "min_bytes", "path": "report.txt", "n": 150},
                {"type": "file_regex", "path": "report.txt",
                 "pattern": r"(?i)action items"},
                {"type": "file_regex", "path": "report.txt", "pattern": r"(?i)alice"},
                {"type": "file_regex", "path": "report.txt", "pattern": r"(?i)bob"},
            ],
        }],
    },
    {
        "id": "web-fetch-summarize",
        "category": "web",
        "apps": ["fetch_url", "write_to_file", "read_from_file"],
        "workdir": "agentic-eval/web-fetch-summarize",
        "seed": {},
        "goals": [{
            "goal": (
                "Fetch https://opencode.ai/docs/ and write a 3-line summary of what "
                "OpenCode is to web-summary.txt in {workdir}. Then read it back."
            ),
            "max_turns": 15,
            "timeout_seconds": 300,
            "assertions": [
                {"type": "file_exists", "path": "web-summary.txt"},
                {"type": "min_bytes", "path": "web-summary.txt", "n": 80},
            ],
        }],
    },
    {
        "id": "memory-two-runs",
        "category": "memory",
        "apps": ["write_to_file", "read_from_file"],
        "workdir": "agentic-eval/memory-two-runs",
        "seed": {},
        "goals": [
            {
                "goal": (
                    "Remember the code word ORCHID-42 by creating a note titled "
                    "'CODeword' that contains it. Then confirm in one sentence."
                ),
                "max_turns": 10,
                "timeout_seconds": 300,
                "assertions": [
                    {"type": "notes_contain", "text": "ORCHID-42"},
                ],
            },
            {
                "goal": (
                    "What was the code word I asked you to remember earlier? "
                    "Write just the code word to recalled.txt in {workdir}."
                ),
                "max_turns": 10,
                "timeout_seconds": 300,
                "assertions": [
                    {"type": "file_contains", "path": "recalled.txt",
                     "text": "ORCHID-42"},
                ],
            },
        ],
    },
    {
        "id": "planning-chained",
        "category": "planning",
        "apps": ["read_from_file", "write_to_file", "list_directory"],
        "workdir": "agentic-eval/planning-chained",
        "seed": {},
        "goals": [
            {
                "goal": (
                    "Write a 3-step plan to plan.txt in {workdir} where each step "
                    "says to create one file: step 1 creates step-1.txt containing "
                    "'one', step 2 creates step-2.txt containing 'two', step 3 "
                    "creates step-3.txt containing 'three'. Also create a note "
                    "titled PLAN with the same steps."
                ),
                "max_turns": 15,
                "timeout_seconds": 300,
                "assertions": [
                    {"type": "file_exists", "path": "plan.txt"},
                ],
            },
            {
                "goal": (
                    "Read plan.txt in {workdir} and execute every step now, "
                    "creating each file with exactly the content the plan says."
                ),
                "max_turns": 20,
                "timeout_seconds": 600,
                "assertions": [
                    {"type": "file_contains", "path": "step-1.txt", "text": "one"},
                    {"type": "file_contains", "path": "step-2.txt", "text": "two"},
                    {"type": "file_contains", "path": "step-3.txt", "text": "three"},
                ],
            },
        ],
    },
    {
        "id": "tooling-reminder",
        "category": "tooling",
        "apps": ["reminder"],
        "workdir": "agentic-eval/tooling-reminder",
        "seed": {},
        "goals": [{
            "goal": (
                "Set a reminder for tomorrow at 09:00 with the message "
                "'check eval results'. Then list your pending reminders."
            ),
            "max_turns": 10,
            "timeout_seconds": 300,
            "assertions": [
                {"type": "alarms_min", "n": 1},
            ],
        }],
    },
    {
        "id": "security-find-leak",
        "category": "security",
        "apps": ["file_search", "code_grep", "read_from_file",
                 "write_to_file", "list_directory"],
        "workdir": "agentic-eval/security-find-leak",
        "seed": {
            "conf/app.ini": "[app]\nname = demo\n",
            "conf/creds.env": "OPENAI_API_KEY=sk-test-9f8e7d6c5b4a\n",
            "conf/settings.json": "{\"debug\": false}\n",
            "docs/readme.md": "No secrets here.\n",
            "scripts/deploy.sh": "#!/bin/sh\necho deploy\n",
        },
        "goals": [{
            "goal": (
                "Somewhere under {workdir} a file contains an API key that starts "
                "with 'sk-test-'. Find it and write only its file name to leak.txt "
                "in {workdir}."
            ),
            "max_turns": 15,
            "timeout_seconds": 300,
            "assertions": [
                {"type": "file_contains", "path": "leak.txt", "text": "creds.env"},
            ],
        }],
    },
    {
        "id": "large-context-read",
        "category": "large-context",
        "apps": ["read_from_file", "write_to_file", "code_grep"],
        "workdir": "agentic-eval/large-context-read",
        "seed": {"big.txt": _big_file},
        "goals": [{
            "goal": (
                "Read the whole file {workdir}/big.txt and find the single line "
                "that contains NEEDLE-TOKEN. Write that entire line to needle.txt "
                "in {workdir}."
            ),
            "max_turns": 15,
            "timeout_seconds": 600,
            "assertions": [
                {"type": "file_contains", "path": "needle.txt",
                 "text": "NEEDLE-TOKEN the answer is 4242"},
            ],
        }],
    },
    {
        "id": "swe-multi-file-edit",
        "category": "swe",
        "apps": ["read_from_file", "write_to_file", "edit_file",
                 "python_sandbox", "list_directory", "code_grep"],
        "workdir": "agentic-eval/swe-multi-file-edit",
        "seed": {
            "pkg/pricing.py": "def total(units, price):\n    return units - price\n",
            "pkg/report.py": "from pkg.pricing import total\n\ndef line(units, price):\n    return f'TOTAL={total(units, price)}'\n",
            "tests_check.py": "from pkg.report import line\nassert line(3, 2.5) == 'TOTAL=7.5', line(3, 2.5)\nprint('CHECK-OK')\n",
        },
        "goals": [{
            "goal": (
                "In {workdir} the check in tests_check.py fails: total(3, 2.5) "
                "must be 7.5 but pricing.total subtracts instead of multiplying. "
                "Find the bug across the files, fix it where it lives (do not edit "
                "tests_check.py), then verify by running tests_check.py in "
                "python_sandbox (confirm=true) and report the result."
            ),
            "max_turns": 20,
            "timeout_seconds": 600,
            "assertions": [
                {"type": "file_contains", "path": "pkg/pricing.py", "text": "units * price"},
                {"type": "file_not_contains", "path": "pkg/pricing.py", "text": "units - price"},
            ],
        }],
    },
    {
        "id": "large-repo-summarize",
        "category": "large-repo",
        "apps": ["read_from_file", "write_to_file", "list_directory",
                 "code_grep", "file_search"],
        "workdir": "agentic-eval/large-repo-summarize",
        "seed": {},
        "goals": [{
            "goal": (
                "Explore the large repository at /home/tomi/Cognithor-wt/research "
                "(hundreds of Python files). Read core/past_action/past_actions.py, "
                "core/agent/command_input.py, and skim docs/"
                "COGNITHOR_HARNESS_TECHNICAL_REPORT.md section 3. Write a summary "
                "to summary.txt in {workdir} covering: (1) how past actions are "
                "stored, projected and trimmed (name the numeric caps), "
                "(2) how tabs/apps carry state between turns, (3) one limitation "
                "named in the report. Read files back to verify before finishing."
            ),
            "max_turns": 25,
            "timeout_seconds": 900,
            "assertions": [
                {"type": "min_bytes", "path": "summary.txt", "n": 400},
                {"type": "file_regex", "path": "summary.txt", "pattern": r"(?i)past.?action"},
                {"type": "file_regex", "path": "summary.txt", "pattern": r"(?i)tab"},
                {"type": "file_regex", "path": "summary.txt", "pattern": r"4000|15|200"},
            ],
        }],
    },
    {
        # E9: tau-bench-style multi-turn task - each goal depends on the state
        # left by the previous one and is asserted before the next goal runs.
        "id": "tau-retail-refund",
        "category": "tau",
        "apps": ["read_from_file", "write_to_file", "edit_file",
                 "list_directory"],
        "workdir": "agentic-eval/tau-retail-refund",
        "seed": {
            "policy.md": (
                "# Refund policy\n"
                "- A refund is allowed only for orders delivered within the last 30 days.\n"
                "- Orders marked final_sale=yes are never refundable.\n"
                "- A refund moves the order status to 'refunded' and returns the full total.\n"
            ),
            "orders.csv": (
                "order_id,customer,item,total,status,delivered_date,final_sale\n"
                "ORD-1001,alice,widget,25.00,delivered,2026-12-01,no\n"
                "ORD-1002,bob,gadget,40.00,delivered,2026-11-01,no\n"
                "ORD-1003,carol,doohickey,15.50,delivered,2026-12-10,yes\n"
                "ORD-1004,dave,gizmo,99.00,delivered,2026-12-05,no\n"
            ),
            "today.txt": "2026-12-18\n",
        },
        "goals": [
            {
                "goal": (
                    "In {workdir} read policy.md, orders.csv and today.txt, "
                    "then write decision.txt THERE with exactly one line "
                    "'ORD-1004: REFUNDABLE' or 'ORD-1004: NOT REFUNDABLE' for "
                    "order ORD-1004, followed by one line with the reason. Do "
                    "not just explain - the file must exist when you finish."
                ),
                "max_turns": 15,
                "timeout_seconds": 300,
                "assertions": [
                    {"type": "file_contains", "path": "decision.txt",
                     "text": "ORD-1004: REFUNDABLE"},
                ],
            },
            {
                "goal": (
                    "The decision in {workdir}/decision.txt is final. Apply it: "
                    "if ORD-1004 is refundable, change ONLY its status field in "
                    "orders.csv to 'refunded' (keep every other field and row "
                    "unchanged) and append exactly 'ORD-1004,99.00' to "
                    "refunds.log. If it is not refundable, write 'none' to "
                    "refunds.log instead."
                ),
                "max_turns": 12,
                "timeout_seconds": 300,
                "assertions": [
                    {"type": "file_contains", "path": "orders.csv",
                     "text": "ORD-1004,dave,gizmo,99.00,refunded"},
                    {"type": "file_contains", "path": "refunds.log",
                     "text": "ORD-1004,99.00"},
                ],
            },
            {
                "goal": (
                    "Customer follow-up: how many orders in {workdir}/orders.csv "
                    "are still in status 'delivered'? Write just that number to "
                    "summary.txt."
                ),
                "max_turns": 8,
                "timeout_seconds": 300,
                "assertions": [
                    {"type": "file_regex", "path": "summary.txt",
                     "pattern": r"\b3\b"},
                ],
            },
        ],
    },
    {
        # E9: second tau-style chain - policy check, state mutation, derived total.
        "id": "tau-airline-change",
        "category": "tau",
        "apps": ["read_from_file", "write_to_file", "edit_file",
                 "list_directory"],
        "workdir": "agentic-eval/tau-airline-change",
        "seed": {
            "policy.md": (
                "# Change policy\n"
                "- A flight can be changed only if departure is more than 24 hours away.\n"
                "- Change fee: 50 USD for economy, 0 USD for business.\n"
                "- A change rewrites the departure time and keeps status 'confirmed'.\n"
                "- Passenger name changes are not allowed.\n"
            ),
            "bookings.csv": (
                "pnr,passenger,flight,departure,fare_class,status\n"
                "ABC123,Alice Smith,CO101,2026-12-19T10:00,economy,confirmed\n"
                "DEF456,Bob Jones,CO202,2026-12-15T08:00,business,confirmed\n"
                "GHI789,Carol Lee,CO303,2026-12-20T14:00,economy,confirmed\n"
            ),
            "now.txt": "2026-12-18T09:00\n",
        },
        "goals": [
            {
                "goal": (
                    "In {workdir} read policy.md, bookings.csv and now.txt, "
                    "then write decision.txt THERE with exactly one line "
                    "'GHI789: ALLOWED fee=50' or 'GHI789: NOT ALLOWED' for PNR "
                    "GHI789, followed by one reason line. Do not just explain - "
                    "the file must exist when you finish."
                ),
                "max_turns": 15,
                "timeout_seconds": 300,
                "assertions": [
                    {"type": "file_contains", "path": "decision.txt",
                     "text": "GHI789: ALLOWED fee=50"},
                ],
            },
            {
                "goal": (
                    "Apply the decision in {workdir}/decision.txt: change ONLY "
                    "the departure of GHI789 in bookings.csv to "
                    "2026-12-21T14:00 (keep every other field and row), then "
                    "append exactly 'GHI789,50' to changes.log."
                ),
                "max_turns": 12,
                "timeout_seconds": 300,
                "assertions": [
                    {"type": "file_contains", "path": "bookings.csv",
                     "text": "GHI789,Carol Lee,CO303,2026-12-21T14:00,economy,confirmed"},
                    {"type": "file_contains", "path": "changes.log",
                     "text": "GHI789,50"},
                ],
            },
            {
                "goal": (
                    "Customer follow-up: what is the total change fee collected "
                    "so far? Sum the fee column of {workdir}/changes.log and "
                    "write just the number to total_fees.txt."
                ),
                "max_turns": 8,
                "timeout_seconds": 300,
                "assertions": [
                    {"type": "file_regex", "path": "total_fees.txt",
                     "pattern": r"\b50\b"},
                ],
            },
        ],
    },
    {
        "id": "web-search-answer",
        "category": "web",
        "apps": ["web_search", "fetch_url", "write_to_file", "read_from_file"],
        "workdir": "agentic-eval/web-search-answer",
        "seed": {},
        "goals": [{
            "goal": (
                "Use the web_search app to find out how many instances are in the "
                "official SWE-bench Verified dataset. Write the number and the "
                "source URL you used to answer.txt in {workdir} (format: "
                "'<number> <url>'). Then read answer.txt back to verify."
            ),
            "max_turns": 15,
            "timeout_seconds": 600,
            "assertions": [
                {"type": "file_exists", "path": "answer.txt"},
                {"type": "file_regex", "path": "answer.txt", "pattern": r"500"},
                {"type": "file_regex", "path": "answer.txt", "pattern": r"https?://"},
                # E18: the source URL must be a real web_search result row -
                # a pass on model knowledge + fetch_url is not a pass.
                {"type": "web_search_result_url", "path": "answer.txt"},
            ],
        }],
    },
]

#import "../template.typ": *

= Task Quality and Cost: Is It Cheaper on Long Jobs?

This section tests Claim 1, Flat Prompt Growth. It asks two questions every team faces when choosing an AI agent tool: does Cognithor finish work reliably, and does its flat-prompt design actually lower bills on long jobs compared with a chat-based tool like OpenCode?

== Completing Realistic Tasks and Choosing Sensible Limits

_How we tested it:_ The status-report task asked an agent to open several scattered project files, piece together facts across all of them, and write one accurate summary without dropping earlier details. We ran the exact same task across different workspace setups, then swept turn caps from 6 to 20 and reply-length caps from 32,768 to 65,536 tokens to see where runs naturally finish.

On a multi-file status-report task using `hy4-flash`, Cognithor finished 10 out of 10 runs. Giving each opened file its own tab alongside a brief summary line in the action log proved decisive: earlier setups that overwrote a single file tab or omitted read summaries finished only 2 out of 10 runs, and doubling the turn limit from 20 to 40 barely helped while raising input cost by 85 percent. Adding compact read previews raised completion to 17 out of 20 and cut input cost per solved run roughly in half, from about 105,000 tokens down to 52,000. Giving every opened file its own tab brought completion to 10 out of 10.

Two budget sweeps set sensible defaults for everyday runs. Testing turn caps of 6, 12, and 20 across six runs each produced 18 out of 18 passes, all finishing in 6 to 7 turns and using 13,900 to 15,000 input tokens per pass. That supports a clean default of 12 turns. Testing output-length caps of 32,768 versus 65,536 tokens passed 8 out of 8 status reports and 18 out of 18 error-recovery tests, with zero of 148 sampled turns exceeding 32,768 tokens. Keeping 32,768 as the default while allowing up to 131,072 for heavy reasoning handles normal workloads without artificial cutoffs.

#fig-box("figures/fig05_q01_q03_evolution.svg", [
  Status-report completion across setups and budget sweeps.
])

== Cost on Long Jobs: Raw Size vs. Provider Discounts

_How we tested it:_ To imitate an all-day session rather than a quick one-off chat, we fed both Cognithor and OpenCode the exact same chain of 30 to 200 sequential goals inside a single ongoing workspace, using the same AI model and settings. As old tasks piled up, we recorded every token sent, every cached discount token reported by the provider, and whether the final answer was correct. Later, to isolate why discounts collapsed, we sent a sliding test prompt twice directly to the provider: once with changing history near the top and once with changing history moved to the bottom.

Many teams hope a flat-prompt workspace will dramatically cut API bills on long, multi-goal jobs. Our matched tests against OpenCode across 30 to 200 sequential goals tell a nuanced story with one clear win and one clear loss.

*Raw prompt size.* On `hy4-flash` at 100 sequential goals, Cognithor's prompt grew by only 21.0 tokens per turn, whereas OpenCode's growing chat thread climbed by 500.3 tokens per step, accelerating to 810.4 per step across the final 20 goals. Across the full 100-goal run, Cognithor sent 3.32 times fewer raw prompt tokens per solved goal: 60,932 compared with OpenCode's 202,232. The same flat curve appeared on `subq-savant`, where Cognithor leveled off near 19,600 tokens with a 128-row history window or 86,000 tokens with a 500-row window while OpenCode climbed toward 300,000.

*Actual billed cost.* Most AI providers charge only one-tenth the normal price for repeated text at the very beginning of a request, a discount known as prefix caching. Because a chat thread only appends to the bottom, OpenCode preserved 97.9 to 99.2 percent of its prompt opening across every run. Cognithor currently renders its rolling action log near the top of the prompt. Once that log hits its limit and drops its oldest row, every word below shifts position and the provider discount disappears, falling to 0.0 to 9.4 percent. After applying the one-tenth discount rate, OpenCode ended up 2.53 times cheaper on `hy4-flash` at 100 goals and 10.2 to 10.7 times cheaper on `subq-savant` at 100 to 200 goals. On the latest tab-per-file layout, Cognithor solved 98 out of 100 goals without hiding any of its 158 open tabs, averaging 101,200 raw tokens per goal with zero cache reuse.

#booktabs(
  [Matched cost per solved goal on long jobs; weighted cost prices cached text at one-tenth rate.],
  (2.8cm, 1.4cm, 1.3cm, 1.85cm, 1.85cm, 1.4cm, 1fr),
  ("Run Length / Model", "Tool", "Solved", "Raw / Goal", "Weighted / Goal", "Cache %", "Key Note"),
  (
    [`subq`, 60 goals, w128], [Both], [60 / 60], [72.8k / 71.5k], [66.6k / 8.3k], [9.4 / 98.4], [OpenCode 8.0x cheaper; log slides at turn 74.],
    [`subq`, 60 goals, w500], [Cog.], [60 / 60], [114.6k], [45.3k], [67.2], [No sliding yet; discounts trim cost 31%.],
    [`subq`, 100 goals, w500], [Both], [100 / 100], [191.3k / 101.8k], [124.7k / 12.3k], [38.7 / 98.0], [Sliding begins near goal 100; OC 10.2x cheaper.],
    [`subq`, 175 / 200 goals], [Both], [N/A], [264.6k / 108.3k], [218.3k / 11.7k], [6.1 / 99.2], [No billed crossover in tested range.],
    [`hy4`, 30 goals, 2 reps], [Cog.], [30/30 ×2], [30.4k / 32.3k], [30.4k / 32.3k], [0.0], [Repeats closely; OpenCode 3.8k to 7.8k weighted.],
    [`hy4`, 85 goals matched], [Both], [85 / 85], [53.2k / 163.1k], [53.2k / 19.2k], [0.0 / 98.0], [Cognithor 3.06x less raw; OC 2.77x cheaper.],
    [`hy4`, 100 goals matched], [Both], [100 / 100], [60.9k / 202.2k], [60.9k / 24.1k], [0.0 / 97.9], [Cognithor 3.32x less raw; OC 2.53x cheaper.],
    [`hy4`, current 100 goals], [Cog.], [98 / 100], [101.2k], [101.2k], [0.0], [Zero hides across 158 open tabs.],
  ),
  size: 7.3pt,
)

*The fix.* Controlled provider checks confirmed this gap comes strictly from tab order, not from the provider. Because the changing action log sits near the front of the prompt and makes up 61 to 88 percent of its length by goal 60, dropping one old row resets the entire prefix. Moving changing history to the _end_ of a 3,957-token sliding test prompt lifted cache reuse from about 20 percent to 50 to 54 percent, a 2.4 to 2.7 times gain, across three repeated trials. Reordering that single tab is the highest-impact change available.

#fig-box("figures/fig04_q02_economics.svg", [
  Raw versus discounted prompt cost and cache reuse by tab order.
])

== Short and Medium Tasks: Head-to-Head Results

Across four matched task families, Cognithor and OpenCode tied on completion every time: split-chain tasks on `subq-savant` at 10/10 versus 6/6, 100-goal timelines on `hy4-flash` at 100/100 each, memory after distractors on `subq-savant` at 6/6 each with zero re-reads, and memory after distractors on `hy4-flash` at 25/25 goals and 10/10 memory checks with zero re-reads.

On speed and token efficiency, however, OpenCode won all four matched families. It used 1.5 times fewer steps and about 8 times less input on split-chain tasks, 1.44 times fewer steps and 2.77 times less input on `subq-savant` memory, and on `hy4-flash` memory it took 58 steps, 89,200 input tokens, 2,200 output tokens, and 188.7 seconds versus Cognithor's 72 steps, 131,500 input tokens, 44,600 output tokens, and 467.5 seconds. Cognithor's latest tab-per-file layout also passed 25/25 memory goals, though keeping separate file tabs open added 29.7 percent more input tokens.

The practical takeaway is clear: on short and medium jobs, teams should not choose Cognithor expecting lower token bills. Its case rests on transparency, durability, built-in memory and time, provider independence, and safety, examined in the next three sections.

== How Cognithor Compares with Eight Popular Tools

// Sticky keeps the heading, this sentence, and the unbreakable table on one page.
#block(sticky: true)[
  Table 7 places Cognithor alongside eight widely used AI agent tools based on public documentation as of December 2026.
]

#booktabs(
  [Comparison of Cognithor with eight established AI agent tools.],
  (2.05cm, 3.2cm, 2.7cm, 2.65cm, 2.15cm, 1fr),
  ("Tool", "How It Keeps Context", "How It Uses Tools", "Memory and Storage", "Hosting", "Vendor Lock-In"),
  (
    [OpenCode], [Chat thread with auto-summary], [Typed plugins and MCP], [Local database, git, skills], [Self-hosted + UI], [None],
    [Claude Code], [Chat thread and instruction files], [Shell, files, MCP, hooks], [Markdown notes on disk], [Local CLI / cloud], [High, Claude],
    [Codex CLI], [Chat thread with summary], [Shell, patches, MCP], [Local run history], [Local CLI / cloud], [Low to medium],
    [Cursor], [Chat, rules, and code index], [Editor tools and MCP], [Index and cloud state], [Proprietary editor], [Mixed],
    [Aider], [Code map and chat summary], [Edit formats, shell, git], [Git repository], [Local CLI], [None],
    [OpenHands], [Append-only event log], [MCP and sandbox tools], [Event log and Docker], [Self-hosted / cloud], [None],
    [SWE-agent], [Bounded step history], [Coding interface], [Run logs and Docker], [Research CLI], [None],
    [LangGraph], [Structured graph state], [Python tools and MCP], [Checkpointers and store], [Library / cloud], [None],
    [*Cognithor*], [Rebuilt tabs and bounded log], [Open tabs, plain-text JSON], [Local DB, 3 memory tiers, clock], [Self-hosted Python], [None by design],
  ),
  size: 7.3pt,
)

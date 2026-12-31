#import "../template.typ": *

= Bottom Line: Trade-Offs and Next Steps

Evaluated across 7,678 logged test runs, Cognithor proves to be a dependable, unusually transparent, and safe workspace for AI agents. Its strengths and weaknesses relative to popular chat-based tools are clear and sharply localized.

== Where Cognithor Wins and Where Chat-Based Tools Win

Table 11 gives a plain-language decision guide for teams weighing Cognithor against established tools like OpenCode, Claude Code, or Codex CLI.

#{
  set table(inset: (x: 4.8pt, y: 2.8pt))
  booktabs(
    [Practical comparison of where Cognithor leads and where chat-based tools lead.],
    (1fr, 1fr),
    ("Where Cognithor Leads", "Where Chat-Based Tools Lead"),
    (
      [*Flat prompt size on long jobs:* 3.32 times fewer raw input tokens per goal at 100 goals on `hy4-flash`.], [*Lower billed cost:* 2.53 to 10.7 times cheaper after provider caching discounts because changing history near the top resets prefix reuse.],
      [*Deterministic, inspectable state:* Every turn is a readable snapshot of live tabs on disk, and humans drive the exact same engine as the AI, backed by 558 parity checks.], [*Faster on short jobs:* Fewer turns, fewer output tokens, and shorter wait times across all four matched short-task families.],
      [*Survives crashes intact:* Tabs, notes, and alarms persist on disk and recover from sudden process kills across 16 of 16 test cycles.], [*Larger ecosystem:* Mature editor plugins, wide community support, and native MCP tool connections.],
      [*App-level isolation and sandboxing:* Individual tools can be enabled or disabled per agent, paired with folder jails, safe shell mode, and optional disk encryption.], [*Native model tuning:* Leading AI labs train flagship models directly inside native tool-calling formats.],
      [*Time management and memory:* Expiring notes, permanent diary, tunable zero-drift clock, wait, and isolated self-set alarms support deadlines and meetings with no external cron service.], [*No tab-toggling loops:* Chat threads never get stuck hiding and revealing tabs back and forth under tight budgets.],
      [*Easy multi-agent scaling:* Built-in email tabs, owner-isolated tabs and alarms, and concise role cards passing 25/25 runs simplify multi-agent coordination without external message brokers.], [*Windows isolation and bug benchmarks:* More mature Windows sandboxing and stronger proven scores on large repository bug suites.],
    ),
    size: 7.4pt,
  )
}

== Verdict on the Five Core Claims

- *Claim 1, Flat Prompt Growth:* Partially supported. Task accuracy matches OpenCode and prompt size flattens out as predicted, using 3.32 times fewer raw tokens at 100 goals. Discounted billing still favors OpenCode until the changing action log moves to the end of the prompt.
- *Claim 2, Reliable Memory and Limits:* Supported with caveats. Large 200-item display caps, 2,000-row logs, automatic trimming, mid-task redirections, and two-hour clocks all work reliably. Manual tab hiding can trigger toggling loops, and 200-character previews currently clip inside file headers.
- *Claim 3, Portable and Efficient Tools:* Supported with caveats. Plain-text instructions with batch limits and clear aliases finish 15/15 single-agent and 8/8 multi-agent workflows. Loading all 74 tools inflates cost 4.9 to 6.0 times and skips specialized tools; large open-source bug suites need more testing.
- *Claim 4, Safety and Crash Survival:* Supported. Capable models ignored 0 of 107 hidden attacks, recovered on the next step from 100 percent of injected errors, and survived 16/16 sudden kills with fresh confirmation reruns pending. Shared files need one writer at a time.
- *Claim 5, Practical Teams and Setup:* Supported. Email sharing passed 14/14, delegation 20/20, five-agent teams with concise role cards 25/25 versus 9/15 for rigid templates, and clean-room setup, backups, and 349 diagnostic checks passed with zero secret leaks.

#pagebreak()

== Six Highest-Priority Improvements

Six focused changes close the largest measured gaps:

1. *Move the action log to the end:* Restoring prefix discounts directly targets the 2.4 to 2.7 times higher cache reuse seen in controlled probes.
2. *Detect tab-hiding loops:* Extending stall detection beyond exact repeats stops back-and-forth hide and reveal cycles under tight limits.
3. *Add an MCP plugin bridge:* Connecting standard external tool ecosystems removes a major adoption barrier alongside Cognithor's built-in tabs.
4. *Scope enabled tools by default:* Avoiding the full 74-tool list eliminates a 4.9 to 6.0 times token penalty and prevents models from skipping specialized tools.
5. *Fix trimmed previews and tool examples:* Skipping header lines ensures clipped file tabs still show useful body text and prevents models from copying mismatched argument names.
6. *Close remaining checks and hardening:* Test workspace fills at 40 to 90 percent of the full million-token limit, complete a 50-bug SWE-bench evaluation, rerun crash and variance checks on the latest tab layout, add more model families, preserve email thread IDs across forwards, add optional file locking, wire approval flags to human sign-off, chain audit records, and strengthen Windows isolation.

== Conclusion

Cognithor shows that an AI agent workspace modeled on persistent tabs and human-like memory is a practical, safe, and unusually clear alternative to endless chat threads that repeatedly compress past work into summaries. By keeping important long-term facts in a permanent diary, letting minor short-term details leave active view, and allowing older stored tabs or files to be retrieved on demand by command, it matches OpenCode on task completion while delivering stronger inspectability, crash durability, built-in memory and clocks, provider independence, and smooth multi-agent email coordination. Its main drawback is higher billed cost caused by placing changing history near the start of the prompt, alongside modest overhead on short tasks and a younger plugin ecosystem. Reordering that single tab, catching alternating loops, and adding MCP support would preserve Cognithor's core advantages while closing its largest practical gaps.

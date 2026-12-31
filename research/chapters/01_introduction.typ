#import "../template.typ": *

= Introduction

Most tools that run AI agents behave like a long chat thread. Every instruction, model reply, and file read is added to the bottom of the message history, and the whole history is sent back to the AI model on every turn. When the conversation grows too large, the tool summarizes older messages to make room. That works well for short coding sessions and pairs smoothly with provider discounts that reward repeating an unchanged prompt opening. Over longer work involving dozens of files, scheduled tasks, or teams of agents, however, a chat thread piles up outdated output, loses exact details during summarization, obscures what is taking up space, and ties the system to vendor-specific tool formats.

We built Cognithor around a different, more human-like mental model: an agent working at a desk with a screen of open tabs and layered memory. A person working on a long project does not re-read every word ever spoken, nor repeatedly crush an entire day into one lossy summary. Instead, people keep the few documents they need right in front of them, write lasting decisions in a notebook, let minor short-term details fade out of active attention, and look older material back up only when it becomes relevant again. Cognithor mirrors that pattern directly. It stores its live workspace in a small database on disk, builds one fresh snapshot each step showing six permanent workspace tabs alongside open tool tabs, and lets important long-term facts stay in a diary while short-term scratch notes expire and less urgent tab content moves out of the prompt until recalled by command. The AI model replies with plain-text structured instructions, so the engine does not depend on any single vendor's tool API.

== What Practical Questions This Report Answers

People considering Cognithor over established chat-based tools such as OpenCode, Claude Code, Codex CLI, Cursor, Aider, OpenHands, SWE-agent, or LangGraph care about practical outcomes rather than internal plumbing. This report evaluates Cognithor directly on those outcomes:

- *Task quality:* Does Cognithor finish realistic work as reliably as chat-based tools?
- *Model integrity:* Does the tab layout hurt reasoning, memory recall, or focus when many tools or tabs are open?
- *Cost over long jobs:* Does keeping prompts flat actually make Cognithor cheaper than a growing chat thread, including provider caching discounts?
- *Monitoring and testing:* How easy is it to inspect what an agent sees, reproduce bugs, and verify changes before deployment?
- *Safety and durability:* Does the agent resist hidden attacks, recover from failed tools, protect secrets, and survive abrupt crashes?
- *Long-running and multi-agent setup:* How easily can teams run scheduled tasks, coordinate multiple agents, and install the system safely on a fresh machine?

== Summary Comparison at a Glance

Table 1 summarizes where Cognithor outperforms chat-based tools, where both perform alike, and where established tools currently hold the advantage.

#{
  set table(inset: (x: 4.8pt, y: 2.8pt))
  booktabs(
    [Practical standing of Cognithor compared with chat-based AI agent tools.],
    (3.3cm, 1.6cm, 1fr),
    ("What Matters", "Standing", "Observed Result"),
    (
      [Finishing tasks reliably], [Matches], [Matches OpenCode across every category: 10/10 status reports, 18/18 turn sweeps, 25/25 memory, 98/100 long goals, 15/15 single-agent, 8/8 multi-agent.],
      [Raw prompt size], [Leads], [Flattens out instead of climbing every step; 3.32x fewer raw input tokens per solved goal at 100 goals.],
      [Actual billed cost], [Trails], [OpenCode is 2.53x to 10.7x cheaper after caching discounts because changing history sits near the top.],
      [Monitoring and testing], [Leads], [Readable live-tab snapshots and shared human-and-AI engine backed by 558 parity checks.],
      [Crash survival], [Leads], [Tabs, notes, and schedules persist on disk across sudden process kills in 16/16 test cycles.],
      [App-level isolation], [Leads], [Individual tools can be enabled or disabled per agent, paired with folder jails and safe shell mode.],
      [Memory and time], [Leads], [Expiring notes, diary, zero-drift simulated clock, and isolated alarms with no external services.],
      [Safety and recovery], [Strong], [0/107 attacks obeyed, 100% next-step error recovery, 349 safety checks, zero secret leaks.],
      [Multi-agent teamwork], [Strong], [Email sharing 14/14, delegation 20/20, and five-agent teams 25/25 with short role cards.],
      [Ecosystem and maturity], [Trails], [No MCP plugin bridge yet, weaker Windows isolation, and modest early repository-bug scores.],
    ),
    size: 7.2pt,
  )
}

== How the Rest of the Report Is Organized

Section 2 explains how Cognithor works in plain terms and states the five core claims we tested. Section 3 describes how we designed our experiments and verified the numbers. Sections 4 through 7 present the results on cost and task quality, model behavior and memory, safety and durability, and multi-agent workflows and deployment. Section 8 summarizes the trade-offs and the next concrete changes that would close the biggest gaps. Appendices A through C keep archived log identifiers, an unedited workspace snapshot, and a plain-language glossary out of the main narrative.

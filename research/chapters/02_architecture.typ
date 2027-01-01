#import "../template.typ": *

= How Cognithor Works and What We Tested

Cognithor treats an AI agent like a person working at a desk with several browser tabs open, rather than a reader scrolling through an endless thread of messages. On each turn, Cognithor pulls the live state of every visible tab from a local database, arranges them into one clean text view, and hands that view to the AI model. The model returns plain-text instructions describing what to open, read, edit, remember, or send. Cognithor checks those instructions, updates the tabs on disk, records a short line in the action log, and prepares the next view.

#fig-box("figures/fig01_architecture_loop.svg", [
  Chat-thread agent loop compared with Cognithor's tab-state workspace.
])

== One Step in the Life of an Agent

Every turn follows the same six predictable steps, with no hidden chat history carried over from previous turns:

#booktabs(
  [Six-step cycle executed on every Cognithor turn.],
  (0.85cm, 3.3cm, 1fr),
  ("Step", "Action", "What It Does"),
  (
    [1], [Expire temporary notes], [Removes short-term notes whose countdown has reached zero and closes their tabs.],
    [2], [Draw visible tabs], [Reads open system and tool tabs from disk and trims anything exceeding the workspace size budget.],
    [3], [Show active alarms], [Places a brief alert at the top whenever a scheduled alarm is ringing.],
    [4], [Send one snapshot], [Bundles the rules, the agent's identity, and the live workspace into one fresh message.],
    [5], [Check model reply], [Reads plain-text structured commands, fixes minor formatting slips, strips forged internal fields, and blocks oversized or repeated batches.],
    [6], [Run and save], [Executes the approved actions, updates open tabs on disk, logs a compact summary, and checks whether the agent is stuck.],
  ),
  size: 8.0pt,
)

Because nothing survives solely inside old chat messages, every piece of information the agent relies on appears explicitly either inside an open tab or inside the recent action log.

== The Six Permanent Tabs and Built-In Memory

Every snapshot starts with six built-in tabs that give both the agent and any human reviewer a clear view of the session:

#booktabs(
  [Six permanent workspace tabs visible on every Cognithor turn.],
  (2.75cm, 1fr, 2.85cm),
  ("Tab", "Purpose", "Default Limit"),
  (
    [Available Apps], [Lists the tools turned on for this task with short descriptions and usage hints.], [48 shown at once],
    [Past Actions], [Rolling log of recent goals, commands, and results; identical lines group together.], [2,000 rows],
    [Notes], [Scratchpad for working facts that clear automatically after a set number of turns.], [500 visible notes],
    [Diary], [Dated journal for permanent facts and decisions that should never expire.], [400 lines],
    [Simulated Clock], [Tracks session time at normal or accelerated speed, with one-shot alarms and recurring schedules.], [Configurable speed],
    [Context Meter], [Reports how full the workspace is and lists the eight largest open tabs so teams can spot bloat immediately.], [Top 8 tabs listed],
  ),
  size: 8.0pt,
)

Individual tools such as file readers, search tools, editors, and agent email open as separate persistent tabs. Each opened file keeps its own tab so reading a second file never wipes out the first, and agents can temporarily hide or reveal tabs without losing stored data. Together, temporary notes, the permanent diary, and the rolling action log give agents a more human-like memory model than repeatedly working until full and summarizing everything at once. Important long-term facts are recorded intentionally in the diary so they stay protected. Less important short-term material naturally fades out of active view: scratch notes expire after their countdown, older action rows slide off the bottom of the active window, and bulky tabs can be trimmed or hidden from the prompt. Crucially, hidden or trimmed tab content and files remain stored on disk rather than erased into a blurry summary, so when an agent needs an older detail later it can run a command to unhide the tab or re-read the source.

== Built-In Time: Giving Agents a Sense of Time

Most automation tools rely on traditional cron schedules that sit outside the agent and trigger blind scripts on a fixed calendar. The agent itself has no awareness of time passing, cannot pause to wait for work to finish, and cannot decide for itself when it wants to wake up next.

Cognithor builds time directly into the workspace through its permanent clock tab, one-shot alarms, natural-language reminders, recurring jobs, and wait commands managed by a one-second background scheduler. Each wakeup runs inside bounded turn, time, and token limits so a stray schedule can never spin endlessly. Three practical capabilities follow from this design:

- *Tunable to agent work speed:* Because Cognithor's simulated clock supports an adjustable speed ratio, it accounts for how fast an AI model actually produces tokens. As models become faster or slower, teams can tune clock speed to match real agent work speed instead of forcing every agent onto one rigid wall-clock pace.
- *Self-directed waiting and exact wakeups:* An agent can pause to wait for an ongoing task to finish and set an alarm for the exact time it chooses to wake up and check back in, rather than polling repeatedly or depending on a human to wire up an external cron job.
- *Time-aware multi-agent teams:* Because each agent carries its own isolated clock and alarms alongside email tabs, teams of agents can treat deadlines as concrete goal-completion targets, schedule future check-ins, and arrange meetings with one another at agreed times.

This turns time from an outside trigger into a working tool the agent understands and plans around.

== Plain-Text Control, Monitoring, and Safety Layers

Most competing harnesses rely on vendor-specific tool-calling features. Cognithor instead reads plain-text commands covering tab management, visibility, memory, time, and completion. If a model accidentally slips into another format, a detector flags the mistake and gives up to two gentle correction hints. Every stopped run ends with an explicit label, such as completed, timed out, out of turns, stalled, budget reached, empty reply, or cancelled, making automated monitoring straightforward.

For local security, Cognithor offers optional full-database encryption, encrypted local API traffic, short-lived sign-in tokens, double ownership checks so one agent cannot touch another agent's tabs, strict folder boundaries for file access, a restricted safe mode for shell commands, and an isolated Python runner for short scripts. Optional capabilities live in self-contained folders; 74 built-in tools currently cover file editing, code analysis, data handling, research verification, email, memory, and scheduling. A few hardening items remain unfinished, notably wiring manifest confirmation flags to human approval and adding stronger isolation on Windows.

== Human-Testable Design and a Short Example

One unusual feature of Cognithor is how it is tested. A human operator can step through tasks in a text simulator that calls the exact same command reader, safety checks, and tab updates used by the autonomous AI runner. Our automated test suite covers 605 test files and more than 2,700 checks; the shared simulator-and-runner test set passes 558 checks, with 13 known differences flagged openly rather than hidden.

Table 4 walks through a real 31-second bug-fix run showing how open tabs let the agent keep the problem, file contents, edit, and test result side by side until it finishes. Appendix B shows a workspace snapshot from a live run, with local paths shortened.

#booktabs(
  [Nine-step bug-fix example completed in six turns and 31 seconds.],
  (0.8cm, 3.35cm, 2.75cm, 1fr),
  ("Step", "Action", "Tab Update", "What the Agent Sees Next"),
  (
    [1], [Receive task goal], [Added to action log], [Fix an addition bug, test it, and report the result.],
    [2], [Open file reader], [New tab created], [Short usage hint for reading files.],
    [3], [Open folder lister], [New tab created], [Ready to inspect project files.],
    [4], [Read target file], [File tab filled], [Nine-line file mistakenly subtracting instead of adding.],
    [5], [Open file editor], [New tab created], [Ready to apply a targeted replacement.],
    [6], [Open Python runner], [New tab created], [Ready to verify the fix safely.],
    [7], [Apply code fix], [Edit tab updated], [Line changed from subtraction to addition.],
    [8], [Run quick test], [Runner tab updated], [Test exits cleanly and prints the expected sum.],
    [9], [Write final answer], [Marked completed], [Brief summary of the bug, fix, and passing test.],
  ),
  size: 7.9pt,
)

== Five Core Claims We Tested

We organized our evaluation around five testable claims reflecting what matters most in daily use:

- *Claim 1, Flat Prompt Growth:* Rebuilding a bounded view keeps per-turn prompts flat on long jobs and cuts raw token volume without lowering accuracy.
- *Claim 2, Reliable Memory and Limits:* Generous tab limits, automatic trimming, notes, diaries, and built-in clocks preserve key facts and schedule awareness without confusing loops or silent data loss.
- *Claim 3, Portable and Efficient Tools:* Plain-text instructions and focused tool lists let varied AI models pick tools accurately, batch steps, and complete realistic work without vendor lock-in.
- *Claim 4, Safety and Crash Survival:* Clear error messages, strict checks, and disk-backed tabs keep agents safe from hidden attacks, quick to recover from mistakes, and resilient to sudden crashes.
- *Claim 5, Practical Teams and Setup:* Shared email tabs, lightweight team roles, and self-checking setup diagnostics make multi-agent runs and fresh installations dependable.

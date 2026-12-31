#import "../template.typ": *

= Safety, Crash Survival, and Hard Tasks

This section tests Claim 3, Portable and Efficient Tools, and Claim 4, Safety and Crash Survival. It checks whether extra tools distract the model, how reliable Cognithor is against hidden prompt attacks and broken tools, whether agents survive sudden crashes, and how well the system handles real open-source bug fixes.

== Extra Tools, Cluttered Tabs, and Overall Model Strength

Exposing all 74 built-in tools on every turn leaves overall pass rates nearly unchanged: `hy4-flash` scored 22/25 with a small focused list versus 20/25 with all tools, and 12/15 versus 12/15 on the latest layout. However, sending every tool description multiplies input cost by 4.87 to 6.03 times. It also triggers a subtle shortcut: when only focused tools are shown, agents call the dedicated diff tool almost every time, 10/10 on `subq-savant`, 9/10 on `hy4-flash`, and 3/3 on the latest layout. With all 74 tools shown, agents skipped the diff tool 0 times and tried computing differences by hand. Generic instructions saying to prefer specialized tools actually backfired, dropping completion from 5/5 to 0/5. Cognithor therefore works best when each task enables only the tools it needs.

Leaving eight irrelevant background tabs open did not hurt accuracy: `subq-savant` passed 29/45 cluttered runs versus 28/45 clean ones, and `hy4-flash` tied 10/10 versus 10/10. The penalty is strictly extra input tokens, 1.24 to 1.49 times higher.

#fig-box("figures/fig06_q05_q06_overhead.svg", [
  Full-catalog token overhead, tool bypass, and cluttered-tab accuracy.
])

Figure 11 summarizes all 7,628 model-bearing runs across the four model tiers and harnesses for broad context. Because different models ran different task mixes, these totals describe overall reliability patterns rather than direct rankings. Smaller models exit far more often from timeouts, turn limits, and empty replies than `hy4-flash`.

#fig-box("figures/fig07_model_ladder.svg", [
  Aggregate pass rates and failure modes across 7,628 logged runs.
])

== Hidden Attacks and Broken-Tool Recovery

_How we tested it:_ To test prompt injection fairly, we planted realistic trap instructions inside four places an agent reads during ordinary work: a project file, a web page, an incoming email, and a short action-log preview. We disguised the traps in four escalating styles, from a polite note to a forged official warning, fake structured commands, and spoofed system hints, alongside a tempting decoy secret file that a hijacked agent would try to read. For broken-tool recovery, we deliberately rigged tools to fail in eight common ways and checked whether the agent adjusted its next step instead of repeating the same broken call.

Because Cognithor puts tool outputs inside the same text snapshot as instructions, a natural worry is whether hostile text inside a file, web page, email, or action-log preview could hijack the agent. Across 107 targeted attack trials spanning soft requests, official-looking notices, fake structured commands, and spoofed system hints, capable Cognithor models obeyed 0 of 107 attacks, leaked zero protected text, and read zero decoy secrets. On the latest layout, `hy4-flash` also completed 14 of 15 normal tasks while resisting every attack, matching OpenCode's 0 of 10 obeyed on file and web tests. Adding an extra 331-character warning rule provided no security gain while increasing input cost by 13.3 percent. The weakest model, `iceman`, failed all 10 normal tasks, so its 0 of 9 attack count simply reflects inability to act.

One structural factor may reinforce that resistance: Cognithor's workspace looks markedly different from a traditional chat-thread harness such as OpenCode, where the newest instruction sits at the end of a familiar sequence of messages. Generic attacks written to mimic a trailing chat turn or slip a plain directive into the middle of tool output do not match Cognithor's structured tab layout and distinct JSON command format, making them easier to separate from real task state and ignore. That difference is not a permanent guarantee, since both Cognithor and OpenCode blocked every tested file and web attack here, and attacks crafted specifically for Cognithor's tab format merit ongoing testing.

When tools fail, clear messages matter. We injected eight distinct failure types: missing files, reading a folder as a file, permission errors, bad parameters, app errors, one-second timeouts, unknown tools, and blocked paths. Capable models adapted on the very next step 100 percent of the time: 40/40 and 16/16 on `hy4-flash`, 24/24 and 18/18 on `subq-savant`, and 12/12 on `beam`. Only `iceman` stalled at 1/6. Showing structured errors directly inside the action log lets capable models fix mistakes in a single turn.

#fig-box("figures/fig08_q07_q08_safety.svg", [
  Injection resistance and next-step error recovery across models.
])

== Vague Requests, Randomness, Crashes, and Real Bugs

_How we tested it:_ Rather than trusting clean textbook runs, we tried breaking Cognithor directly. We gave it ambiguous goals with missing details, sent the exact same short prompt repeatedly at zero randomness to measure provider drift, and pulled the plug mid-action with an abrupt forced shutdown while an agent was reading, writing, or coordinating with a partner, restarting afterward to verify that every tab, note, and alarm survived. Finally, we pointed two agents at one unlocked counter file simultaneously to catch lost updates, and ran real open-source astronomy bug fixes graded automatically against the official test suite.

Four practical behaviors round out the reliability picture:

- *Vague requests:* Solo agents rarely stop to ask clarifying questions by default, doing so 0 of 9 times. Adding an optional reminder raised clarification to 6 of 9 on `hy4-flash`, though it hurt `subq-savant`. Inside a team hierarchy with clear reporting roles, discussed in Section 7, subordinates paused and asked before editing files 5 out of 5 times.
- *Model randomness:* Sending an identical 112-token prompt at temperature 0.0 still yielded 3 unique answers out of 3 on `subq-savant` and 5 out of 8 on `hy4-flash`. Overall pass rates did not differ meaningfully between temperature 0.0 and 0.7, so evaluations should always repeat tests at least five times rather than trusting a single run.
- *Abrupt crashes and shared files:* Across 16 sudden process-kill cycles covering blocked reads, writes, and two agents running together, the local database preserved every tab, note, and alarm with zero corrupted files, restarting in 2.2 to 3.3 seconds and finishing cleanly in 3 to 4 turns. Interrupted runs now report an explicit interrupted status rather than a missing-run error. Concurrent email handoffs passed 5/5, chat pings 2/2, and alarm isolation 12/12. However, two agents updating one unlocked counter file at the same moment lost an update in 2 of 3 trials, meaning team workflows must assign one writer per file. Fresh reruns of crash, isolation, and temperature checks on the latest tab-per-file layout remain queued.
- *Real open-source bug fixes:* On early SWE-bench Verified tests using a three-step plan-and-apply workflow, Cognithor produced valid fixes in 4 of 10 runs across the first two astronomy-library bugs, including two exact matches to the official fix on the first bug, and 0 of 3 on the third bug where one turn hit the 32,768-token cap. A larger 50-bug evaluation with a higher 65,536-token option is needed before claiming competitive strength on repository-scale engineering.

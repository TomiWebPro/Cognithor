#import "../template.typ": *

= Does the Tab Workspace Degrade the AI Model?

A common concern with replacing a familiar chat thread is whether the model gets confused, forgets facts, hits silent limits, or wastes steps managing tabs. This section tests Claim 2, Reliable Memory and Limits, examining tool display caps, history depth, very large context loads, manual tab hiding, mid-task changes, and multi-hour clocks.

Table 8 lists Cognithor's key operating limits alongside the practical reason behind each choice.

#{
  set table(inset: (x: 4.5pt, y: 3.3pt))
  booktabs(
    [Key Cognithor operating limits and the practical reason for each setting.],
    (3.6cm, 2.35cm, 1fr),
    ("Setting", "Current Default", "Why This Limit Exists"),
    (
      [Workspace size budget], [1M tokens / 4M chars], [Prevents early trimming; adds 33% input per turn over tiny budgets.],
      [Recent action log length], [2,000 rows, cap 10,000], [Keeps past facts visible; cuts output 54.6% versus 100 rows.],
      [Size limit per log row], [64,000 chars], [Shows full tool output without silent clipping.],
      [Temporary note lifespan], [1,000 turns; 500 tabs], [Stops notes from disappearing mid-run on long jobs.],
      [Notes and diary size], [400 lines / 64k chars], [Preserves long journals and status updates intact.],
      [Task goal and rule limits], [256k / 64k chars], [Fits complete bug reports and project instructions.],
      [Tab limits], [2,000 tabs; 16 MB each], [Supports hundreds of open tabs comfortably.],
      [Turns and wait time], [12 turns; 300 s timeout], [Realistic tasks finish cleanly in 6 to 7 turns.],
      [Reply length limit], [32,768 tokens; cap 131k], [Zero of 148 sampled turns exceeded 32,768 tokens.],
      [File-read default], [512k chars; 256 KB gate], [Reads full typical files while gating oversized ones.],
      [Search and folder lists], [200 items displayed], [Eliminates silent truncation across large folders.],
      [Agent email body limit], [2,000 chars], [Keeps multi-paragraph team messages intact.],
      [Commands per turn], [32 max; 2 identical], [Blocks runaway loops of duplicate instructions.],
      [Stall limit and temperature], [5 identical turns; 0.7], [Tolerates minor retries while catching stuck runs.],
      [Trimmed-tab preview], [200 chars], [Partially helpful; still clips inside long file headers.],
    ),
    size: 7.2pt,
  )
}

== Large Tool Outputs and File-Read Hints

_How we tested it:_ We hid a single known target near the bottom of 180 to 200 search hits, files, and folder entries, so any tool that quietly cuts off results early would hide the answer from the agent. In a separate check, we varied the default file-read window and placed arbitrary example numbers inside the tool's short help hint to see whether the model thought for itself or simply copied the example verbatim.

Tight display limits silently starve AI models. Under earlier small caps of 8 search lines, 5 saved file-search results, and 50 folder entries, planted-target searches across 180 to 200 items passed only 6 out of 9 runs, with 5 runs silently cut off. Raising all three tools to 200 displayed items pushed accuracy to 9 out of 9 with zero cutoffs, cutting output tokens by 55.6 percent and runtime by 46.0 percent at the trade-off of 54.7 percent more input tokens.

We also tested whether showing literal example numbers inside file-read hints biases the model. When hints showed concrete numbers like 512,000 characters or lines 1 to 200, 17 out of 18 runs copied those numbers blindly instead of choosing sensible ones for the task. Removing literal numbers dropped blind copying to 0 out of 18. Pass rates held at 5/6 with 16k and 64k defaults and 6/6 at 512k.

#fig-box("figures/fig14_q36_toolcaps.svg", [
  Accuracy and efficiency after raising tool display caps to 200 items.
])

== Keeping More History Helps Recall and Cuts Output

Across five tests on `hy4-flash` with two runs each, all 10 runs finished with zero made-up answers. Keeping 600 seeded entries completely visible inside the default 2,000-row log achieved 6 out of 6 exact recall, used 54.6 percent fewer output tokens, and finished 43.5 percent faster than a tight 100-row log, as shown in Table 9. Non-sliding runs also earned about 33,000 discounted cached tokens, whereas every sliding run earned zero, confirming the sliding-window discount cliff independently. When each row was artificially clipped to 500 characters, `hy4-flash` cleanly declined to guess in 6 out of 6 checks rather than fabricating missing codes.

#booktabs(
  [Effect of action-log length and row clipping on recall, cost, and speed on `hy4-flash`.],
  (3.25cm, 1.55cm, 1.0cm, 1.65cm, 1.45cm, 1.35cm, 1.45cm, 1.1cm),
  ("Setup", "Recalled / Declined", "Turns", "Input Tok", "Output Tok", "Cached Tok", "Max Chars", "Time s"),
  (
    [100 rows, 600 seeded, 64k], [2/2 / 4/4], [15], [107,406], [35,535], [0], [25,615], [272.4],
    [500 rows, 600 seeded, 64k], [4/4 / 2/2], [12], [370,916], [19,408], [0], [122,331], [192.2],
    [2000 rows, 600 seeded, 64k], [6/6 / 0/0], [12], [451,788], [16,121], [32,768], [150,531], [154.0],
    [2000 rows, 2200 seeded, 64k], [4/4 / 2/2], [12], [1,433,043], [18,178], [0], [480,844], [277.3],
    [2000 rows, 600 seeded, cap 500], [0/0 / 6/6], [12], [450,033], [20,959], [33,024], [149,943], [201.5],
  ),
  size: 7.3pt,
)

== Huge Contexts, Tab-Hiding Loops, and Trimmed Previews

_How we tested it:_ To test whether Cognithor's tab layout muddies recall at large scale, we filled the workspace with up to 845,600 characters of realistic background text, roughly 150,000 words, and planted distinct target facts at five depths from near the top to near the very bottom before quizzing the model on all of them. For tab hiding and overflow, we paired four shrinking workspace budgets with two rules: either let Cognithor trim long tabs automatically, or instruct the agent to hide and reveal tabs on its own to save room.

Three findings define where the workspace holds up and where it still hurts model performance:

- *Strong recall at high load:* Up to 845,600 characters, about 21 percent of the 4-million-character workspace budget, `hy4-flash` recovered 50 out of 50 facts placed at 10, 30, 50, 70, and 90 percent depth with no drop in the middle. Larger fills between 40 and 90 percent of the full million-token window remain untested. Turning on all 73 tools at 100,000 characters inflated input tokens 1.71 times and runtime 1.50 times without hurting recall.
- *Manual tab-hiding loops:* Across four budget sizes tested with automatic trimming versus telling the model to hide tabs itself, automatic trimming with ample room performed best, passing 2 out of 2 in 5 turns with zero hiding. Adding manual hide instructions at the exact same large budget dropped completion to 0 out of 2 across 28 turns because the model kept hiding one tab, revealing another, and reversing itself. That alternating loop bypasses Cognithor's exact-repeat stall detector. One 800,000-character stress test even showed 13 toggling turns without any hide instruction.
- *Short trimmed previews:* Under a forced tiny budget of 4,000 characters, 200-character previews rescued completion from 0/3 to 4/4 on `subq-savant` and 10/10 on an earlier layout. On the current tab-per-file layout, `hy4-flash` passed 3 out of 5 runs with heavy tab toggling, and 0 of 26 file previews contained actual file body text because the first 200 characters were spent on a roughly 320-character metadata header. Skipping header lines before cutting the preview fixes that blind spot.

#fig-box("figures/fig13_q35_q37_scale.svg", [
  History-window efficiency and recall across 845,600 characters.
])

#fig-box("figures/fig12_q34_budget_policy.svg", [
  Pass rates by context budget and manual tab-toggling loops.
])

== Following Mid-Task Changes and Keeping Real Time

_How we tested it:_ Mid-task redirection worked like a realistic change of plan: halfway through a task, we slipped in a fresh requirement, sometimes acted on immediately and sometimes separated by several filler steps inside a short or long action log, to see whether the agent remembered the pivot. For real-time scheduling, we left a live session running on an actual wall clock for two continuous hours, set two real alarms, and checked whether the agent woke up on schedule, kept earlier facts intact, and avoided mixing up alarms between different agents.

When instructions change midway through a job, Cognithor followed immediate changes in 5 out of 5 runs on `hy4-flash` and 6 out of 6 on `subq-savant`, matching OpenCode's 10 out of 10. For delayed instructions, keeping the directive in the action log yielded 6 out of 6 obedience, whereas letting a tiny 16-row log evict it dropped obedience to 0 out of 5. That directly justifies keeping 2,000 rows by default.

Over a continuous 120.6-minute real-time run, Cognithor's built-in clock showed 0.0 seconds of drift across 23 checks, both scheduled alarms fired exactly once, and the agent recalled exact facts before and after waiting with 100 percent accuracy. Simultaneous alarms stayed strictly separated between agents 4 out of 4 times, alarms arriving mid-turn caused zero disruption, and wakeups completed cleanly within the 5-turn wakeup cap in 5 out of 5 trials. Multi-phase restart recall also passed 4 out of 4 previously, with a fresh confirmation run queued on the latest tab-per-file layout. Unlike blind external cron scripts, these results show that an agent can reliably wait on slow work, choose an exact wakeup time, and resume multi-agent deadline or check-in coordination with its memory intact.

#fig-box("figures/fig16_q12_q17_mechanism.svg", [
  Mid-task instruction obedience and overflow-trimming recovery.
])

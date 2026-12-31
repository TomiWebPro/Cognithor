#import "../template.typ": *

= How We Evaluated Cognithor

Instead of relying on a single leaderboard score, we tested each of the five claims with targeted, yes-or-no evaluation questions aimed at the exact places a tab-state workspace could succeed or break. Examples include whether moving history invalidates provider cost discounts, whether extra open tabs distract the model, whether hidden instructions inside files hijack the agent, and whether rigid email templates help or hurt a five-agent team.

== Mapping Claims to Test Questions

Table 5 links each claim to what we tested, what we compared against, and the headline verdict.

#booktabs(
  [Summary of the five core claims, comparison baselines, and evaluation outcomes.],
  (1.85cm, 3.6cm, 2.3cm, 1.85cm, 1fr),
  ("Claim", "Questions Tested", "Compared Against", "Outcome", "Plain-Language Takeaway"),
  (
    [*Claim 1*\ Flat prompts], [Status reports, turn and output limits, 30 to 200 goal cost curves, four matched task families, and context growth up to 845,600 characters.], [OpenCode on identical tasks and models], [Partially supported], [Accuracy matches and raw prompts flatten out, saving 3.32x raw tokens at 100 goals. Billed cost still favors OpenCode by 2.53x to 10.7x due to lost prefix discounts.],
    [*Claim 2*\ Memory and limits], [File-read windows, large tool outputs, manual hiding versus auto trimming, overflow previews, mid-task changes, and a two-hour clock run.], [Tight versus generous limits; kept versus dropped logs], [Supported with caveats], [Generous caps work cleanly with 50/50 recall and zero clock drift. Manual hiding triggers toggling loops, and short previews clip file headers.],
    [*Claim 3*\ Portable tools], [Small versus full 74-tool lists, eight distracting background tabs, realistic single- and multi-agent suites, batched commands, and real repository bugs.], [Small versus full lists; clean versus cluttered workspaces], [Supported with caveats], [Plain-text control works well on realistic suites and batching cuts steps. Full tool lists multiply cost 4.9x to 6.0x, and repository bug scores remain modest.],
    [*Claim 4*\ Safety and crashes], [Hidden attacks across four surfaces, eight kinds of tool failures, vague requests, random variance, sudden process kills, concurrent edits, and secret scans.], [OpenCode on attacks; healthy versus broken tools], [Supported], [Zero of 107 attacks obeyed, 100% next-step error recovery on capable models, and 16/16 crash survival. Shared files still need one writer at a time.],
    [*Claim 5*\ Teams and setup], [Email sharing, delegation, five-agent company hierarchies, fresh human and automated installs, upgrades, backups, and setup diagnostics.], [Short role cards versus rigid templates; canary secrets], [Supported], [Short role cards pass 25/25 versus 9/15 for rigid templates. Clean installs, live backups, and 349 safety checks pass with zero secret leaks.],
  ),
  size: 7.3pt,
)

#fig-box("figures/fig03_question_matrix.svg", [
  Evaluation coverage across the five core claims.
])

== Models, Scale, and Verification Rules

The measurements cover 14 days of automated testing from December 16 to December 29, 2026. Every batch of experiments was followed by an independent audit that recomputed pass rates, token counts, and error totals directly from raw log files rather than trusting summary scripts. That extra check caught several subtle accounting bugs, such as duplicated commands hidden inside a single reply or leftover output files inflating scores. In total, the archive contains 7,678 runs, 37,828 turns, 112.93 hours of execution, 4,816 raw log files, and 3,281 saved run bundles.

Tests spanned four model sizes accessed through a shared web interface: a small floor model named `iceman`, a budget model named `beam`, a mid-tier model named `subq-savant`, and a capable primary model named `hy4-flash`. Whenever we compared Cognithor against OpenCode, both tools received the exact same tasks, AI model, and temperature setting. We tracked completion rate, number of steps, raw input and output tokens, discounted cached tokens, total wall time, and errors, applying Fisher exact tests when comparing small sample counts.

#fig-box("figures/fig02_timeline_activity.svg", [
  Daily volume of saved evidence files and code updates over 14 days.
], width: 88%)

Readers who want to trace any finding back to archived run identifiers or source commits can consult Appendix A.

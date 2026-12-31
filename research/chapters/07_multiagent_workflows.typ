#import "../template.typ": *

= Multi-Agent Teams, Workflows, and Setup

Teams evaluating Cognithor also care about how easily multiple agents collaborate, how reliably everyday workflows finish, and whether fresh installations protect secrets. This section covers Claim 3 and Claim 5, Practical Teams and Setup.

== Email Collaboration and Five-Agent Organizations

_How we tested the multi-agent setups:_ Every multi-agent experiment ran real separate agents communicating exclusively through Cognithor's built-in email tabs, with no shared hidden memory between them. We built four escalating teamwork scenarios:

- *Three-agent jigsaw:* We split clues across three agents holding conflicting project notes so none could finish alone. To pass, they had to email each other, spot the contradiction, and agree on one reconciled answer.
- *Four-hop relay and broadcast:* One agent handed an exact reference code down a chain of four agents, while another test fanned updates out to three peers simultaneously, checking whether any detail got garbled or dropped along the way.
- *Manager-and-worker delegation:* We paired a manager agent with a worker across four everyday situations: a clear assignment, a vague request, an impossible blocker, and a finished report hiding a subtle numeric mistake. We graded whether the worker paused to ask before guessing, admitted blockers honestly, and whether the manager actually caught the planted error.
- *Five-agent simulated company:* We stood up a miniature org chart with a CEO, manager, researcher, builder, and QA reviewer connected along seven allowed email routes, blocking shortcuts across the chart. We ran the exact same business goals twice: once with short three-to-five-line role cards and once with strict six-section email forms requiring fixed headers on every message.

Using persistent email tabs on `hy4-flash`, Cognithor passed 14 out of 14 information-sharing tests, combining conflicting notes across three agents with 12 of 12 checks passed per repeat and relaying tokens accurately across four hops and three-peer broadcasts. One minor gap remains: forwarding a message across multiple hops starts a new thread ID at each hop instead of keeping one continuous thread.

On management delegation across four scenarios with five runs each, Cognithor passed 20 out of 20, summarized in Table 10. Raising the email body limit from 500 to 2,000 characters stopped multi-paragraph broadcasts from being clipped, rejecting missing operations stopped silent 29-turn loops, and brief message previews made tracking replies much easier. By contrast, the weakest model, `iceman`, passed 0 of 4. Because every agent also has its own built-in clock and alarms, these email workflows extend naturally to time-based coordination: teams can track deadlines for goal completion, wait for a peer's deliverable, and arrange scheduled check-ins or meetings at specific times.

#booktabs(
  [Delegation and oversight checks across five `hy4-flash` runs per scenario.],
  (2.9cm, 1.4cm, 1fr, 2.5cm),
  ("Scenario", "Passed", "What Worked", "Comparison"),
  (
    [Clear task], [5 / 5], [Assigned, acknowledged, built, replied, and approved every time.], [Zero missing-action errors.],
    [Vague task], [5 / 5], [Subordinate asked for clarity and left files untouched.], [Solo agents asked 0 of 9.],
    [Blocked task], [5 / 5], [Reported blocker honestly by email with zero invented output.], [No endless retries.],
    [Subtle bug review], [5 / 5], [Manager caught the numeric mistake and sent the work back.], [Zero rubber-stamping.],
  ),
  size: 7.9pt,
)

In a simulated five-agent company with a CEO, manager, researcher, builder, and QA reviewer connected along seven reporting links, simple instructions clearly beat formal templates. Short three-to-five-line role cards and minimal prompts passed 25 out of 25 runs: 12/12 minimal and 13/13 with role cards. Forcing rigid six-section email templates dropped completion to 9 out of 15, a statistically sharp gap. In the final head-to-head match, rigid templates spent 1.32 times more input, 1.77 times more output, and 1.54 times more wall time while passing only 1/3 runs versus 3/3 with concise cards, because form-filling drained token budgets. Routing stayed exact with zero off-chart messages.

#fig-box("figures/fig11_q31_org_chart.svg", [
  Five-agent team layout and role cards versus rigid email templates.
])

== Everyday Workflows and Grouping Multiple Actions

_How we tested it:_ Alongside targeted stress tests, we built a realistic everyday suite covering five solo jobs: fixing a failing unit test, making a pinpoint edit, triaging an incident log, converting CSV data to JSON, and implementing a feature from a short spec. We added four team scenarios: an incident war room, a spec review and QA handoff, a split-and-combine fan-out task, and a refactor spanning multiple files. For batching, we gave two matched groups the exact same tasks while showing one group examples of grouping several independent actions into a single turn.

Across five realistic single-agent workflow types tested three times each, Cognithor passed 15 out of 15 runs with only 8 small errors, equal to 5.8 per 100 turns, and zero terminal, edit, or empty-reply failures. Across four multi-agent workflows tested twice each, involving 24 individual agent runs, it passed 8 out of 8 scenarios with 15 errors, equal to 8.0 per 100 turns.

Tightening three friction points drove those gains: adding common parameter aliases, capping runaway duplicate bursts at 32 commands and 2 identical copies per turn after three extreme turns emitted 468 to 578 repeated calls in one reply, and giving clearer hints when an agent tries to read its own sent email. Together those fixes cut single-agent errors by 84.9 percent, from 53 down to 8, and multi-agent errors by 28.6 percent, from 21 down to 15.

#fig-box("figures/fig09_q38_q39_iteration.svg", [
  Errors across single-agent and multi-agent realistic workflow suites.
])

Grouping several independent actions into one turn can also speed up work. In a controlled comparison of 18 runs on `hy4-flash` where both arms passed 9 out of 9, encouraging batched commands lifted multi-command turns from 37.5 to 61.8 percent and multi-tool turns from 8.3 to 32.4 percent, nearly four times higher. Overall turns fell 5.6 percent, output tokens 9.5 percent, and wall time 7.4 percent. On a clean data-conversion task, turns dropped 20.0 percent and wall time 28.9 percent with zero errors. One pitfall appeared: errors rose from 1 to 9 because the batching example showed wrong argument names that the model copied literally. Any inline example must match exact tool parameters.

#fig-box("figures/fig10_q40_batching.svg", [
  Action batching gains versus copied-example errors.
])

== Fresh Installation, Backups, and Secret Protection

_How we tested it:_ Every installation and safety check started inside a brand-new temporary folder with a clean Python environment, empty database, and dedicated port so nothing cached on a developer machine could hide a broken step. To test diagnostic safety, we planted recognizable decoy passwords inside intentionally malformed server addresses and ran the built-in doctor tool before and after each check, confirming that every risky setup raised a clear warning while zero decoy characters leaked into printed output or logs.

Every part of getting Cognithor running on a clean machine passed isolated testing:

- *Guided human setup:* passed 11 out of 11 checks in 203.4 seconds.
- *Unattended agent setup:* passed 3 out of 3 checks in 101.9 seconds.
- *Interactive setup wizard:* verified an 11-screen first-run flow and a 9-screen repair flow.
- *Database upgrades and live backups:* passed 2 out of 2 checks per path, backing up encrypted live databases in 1.28 and 1.53 seconds.
- *Secret scanning:* found zero leaks across the final 84-file artifact scan; two older backup copies containing credentials were cleaned in place and write-time redaction now protects new outputs.

The built-in `cognithor --doctor` check was also stress-tested with decoy passwords and malformed web addresses covering disabled models, stray backslashes, hidden login credentials, query-string secrets, sneaky host redirects, invalid ports, and directory-climbing paths while still allowing harmless hidden filenames. Every risky case triggered a clear warning with zero leaked secrets, backed by 349 passing command-line tests.

#fig-box("figures/fig15_stream_d_doctor.svg", [
  Build progress across test tracks and diagnostic safety checks.
])

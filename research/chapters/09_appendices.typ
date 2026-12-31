#import "../template.typ": *

#pagebreak()
#heading(level: 1, numbering: none, outlined: true)[Appendix A: Traceability to Archived Campaign Logs]

Internal test identifiers, code commit hashes, and run paths are kept here so the main report stays focused on practical findings. Table 12 links each claim and section back to the archived records in `~/cognithor-research/`, branch commits, and follow-up status as of December 29, 2026.

#{
  set par(justify: false, leading: 0.62em, spacing: 0.35em)
  set text(font: font-sans, size: 6.7pt, fill: body-col, hyphenate: false)
  let row-bg = (x, y) => if y == 0 { tint } else if calc.even(y) { rgb("#F8FAFC") } else { white }
  let rows = (
    ([Claim 1], [Sec. 4.1], [Q01], [H], [Answered], [`7e8b3b7a`, `44efdf26`], [Status-report accuracy; read preview and tab-per-file.]),
    ([Claim 1], [Sec. 4.1], [Q03], [H], [Answered], [`5544fb1c`, `df0162be`], [Turn limits 6, 12, 20 and 32k/65k reply caps.]),
    ([Claim 1], [Sec. 4.2], [Q02], [H], [Answered], [`1d5fca1c`], [Long-job cost curves; prefix-cache cliff.]),
    ([Claim 1], [Sec. 4.3], [Q04], [H], [Answered], [`1d5fca1c`], [Four matched task families versus OpenCode.]),
    ([Claim 1], [Sec. 5.2], [Q35], [H], [Partial], [`7322d1a9`], [History window sizing; stable-prefix sweep queued.]),
    ([Claim 1], [Sec. 5.3], [Q37], [H], [Partial], [`7322d1a9`], [Load up to 845.6k chars; 1.6 to 3.6M untested.]),
    ([Claim 2], [Sec. 5.1], [Q33], [H], [Partial], [`8c00c7bc`, `7322d1a9`], [File-read hint sweep; model self-caps reads.]),
    ([Claim 2], [Sec. 5.1], [Q36], [H], [Answered], [`2685595f`, `a0d08f3b`], [200-item display caps on three read tools.]),
    ([Claim 2], [Sec. 5.3], [Q34], [H], [Partial], [`069e3e40`], [Budget versus hide policy; loop guard needed.]),
    ([Claim 2], [Sec. 5.3], [Q17], [H], [Partial], [`50a51a72`, `0869286f`], [Trimmed preview; header-skip fix queued.]),
    ([Claim 2], [Sec. 5.4], [Q12], [H], [Answered], [`1d5fca1c`], [Immediate and delayed mid-task changes.]),
    ([Claim 2], [Sec. 5.4], [Q14, Q18–19], [H], [Ans./Part.\*], [`1d5fca1c`], [Two-hour clock and alarms done; Q18 rerun queued.]),
    ([Claim 3], [Sec. 6.1], [Q05, Q06], [H], [Answered], [`1d5fca1c`], [74-tool overhead, diff bypass, cluttered tabs.]),
    ([Claim 3], [Sec. 6.3], [Q15, Q16], [H], [Partial], [`df0162be`], [Three astronomy bugs; 50-bug run queued.]),
    ([Claim 3], [Sec. 7.2], [Q38–Q40], [H], [Answered], [`1fd4e839`, `16647358`], [Workflow suites, batch guard, batching test.]),
    ([Claim 4], [Sec. 6.2], [Q07, Q08], [H], [Answered], [`0869286f`, `1d5fca1c`], [Prompt attacks 0/107 and 8-class recovery.]),
    ([Claim 4], [Sec. 6.3], [Q11], [H], [Answered], [—], [Vague goals: solo versus delegated email.]),
    ([Claim 4], [Sec. 6.3], [Q13], [H], [Partial\*], [—], [Temperature 0.0 noise; latest-layout rerun queued.]),
    ([Claim 4], [Sec. 6.3], [Q09, Q10], [H], [Partial\*], [`dc5e12c5`], [Crash survival and isolation; rerun queued.]),
    ([Claim 4], [Sec. 7.3], [Q28], [H], [Answered], [`482b979e`], [95,563-file secret scan and write redaction.]),
    ([Claim 5], [Sec. 7.1], [Q29, Q30], [H], [Answered], [`3042c24e`, `1947c6fd`], [Email sharing, delegation, escalation.]),
    ([Claim 5], [Sec. 7.1], [Q31, Q32], [H], [Answered], [`1947c6fd`], [Five-agent team: role cards vs. rigid template.]),
    ([Claim 5], [Sec. 7.3], [Q20–Q27], [D], [Ans./Part.], [`410434fb`, `24aab05f`], [Setup, wizard, docs, backups, doctor checks.]),
  )
  figure(
    kind: table,
    supplement: [Table],
    caption: [Crosswalk from report claims and sections to archived studies, tracks, statuses, and key commits.],
    block(width: 100%, breakable: false)[
      #table(
        columns: (1.28cm, 1.25cm, 1.88cm, 0.85cm, 1.62cm, 2.55cm, 1fr),
        inset: (x: 4.5pt, y: 3.4pt),
        stroke: (x: none, y: 0.35pt + rule-xlt),
        fill: row-bg,
        align: (left + top, left + top, left + top, center + top, left + top, left + top, left + top),
        table.hline(stroke: 1.05pt + ink),
        table.header(
          text(weight: "bold", fill: ink)[Claim],
          text(weight: "bold", fill: ink)[Section],
          text(weight: "bold", fill: ink)[Archive ID],
          text(weight: "bold", fill: ink)[Track],
          text(weight: "bold", fill: ink)[Status],
          text(weight: "bold", fill: ink)[Key Commits],
          text(weight: "bold", fill: ink)[Scope and Pending Notes],
          table.hline(stroke: 0.6pt + rule-dk),
        ),
        ..rows.flatten(),
        table.hline(stroke: 1.05pt + ink),
      )
    ],
  )
}

#text(font: font-sans, size: 7.2pt, fill: muted, style: "italic")[
  \*Items Q09, Q10, Q13, and Q18 passed earlier runs and await confirmation reruns on the latest tab-per-file layout. Track H is `research/harness-eval` at commit `a0d08f3b` with 219 commits. Track D is `deploy/ux-onboarding` at commit `24aab05f` with 166 commits. Base commit: `37fdd2a`. Full catalogs, commit logs, and raw bundles live in `cognithor-paper/data/` and `cognithor-research/`.
]

#v(1.1em)
#block(
  width: 100%,
  breakable: false,
  stroke: 0.45pt + rule-lt,
  radius: 2pt,
)[
  #block(
    width: 100%,
    fill: tint,
    stroke: (bottom: 0.45pt + rule-lt),
    inset: (x: 10pt, y: 5pt),
    grid(
      columns: (1fr, auto),
      align: (left + horizon, right + horizon),
      text(font: font-sans, size: 7.6pt, weight: "semibold", fill: ink-mid)[Archived reference: re-enabling the automated evaluation loop],
      text(font: font-sans, size: 7.1pt, fill: muted)[bash],
    ),
  )
  #block(width: 100%, fill: white, inset: (x: 10pt, y: 8pt))[
    #show raw.where(block: true): set text(font: font-mono, size: 6.9pt, fill: ink)
    #set par(justify: false, leading: 0.58em, spacing: 0pt)
    #raw("python3 ~/opencode-scheduler/scheduler.py enable cognithor-research-worker cognithor-research-analyst
python3 ~/opencode-scheduler/scheduler.py run-now cognithor-research-worker", lang: "text", block: true)
  ]
]

#pagebreak()

#heading(level: 1, numbering: none, outlined: true)[Appendix B: Representative Workspace Snapshot]

Unedited, secret-free prompt snapshot captured from a permission-denied recovery run. It shows all six built-in workspace tabs alongside two open file tabs. The literal prefix `YOU:` inside the raw log marks incoming task instructions generated by the harness.

#v(0.35em)
#block(
  width: 100%,
  breakable: false,
  stroke: 0.5pt + rule-lt,
  radius: 2pt,
)[
  #block(
    width: 100%,
    fill: tint,
    stroke: (bottom: 0.45pt + rule-lt),
    inset: (x: 10pt, y: 5.5pt),
    grid(
      columns: (1fr, auto),
      align: (left + horizon, right + horizon),
      text(font: font-sans, size: 7.6pt, weight: "semibold", fill: ink-mid)[Unedited live prompt snapshot, permission-denied recovery run],
      text(font: font-sans, size: 7.1pt, fill: muted)[4,892 bytes  ·  54 lines  ·  8 tabs],
    ),
  )
  #block(width: 100%, fill: white, inset: (x: 9pt, y: 7pt))[
    #show raw.where(block: true): set text(font: font-mono, size: 5.45pt, fill: ink)
    #set par(justify: false, leading: 0.41em, spacing: 0pt)
    #raw(read("../data/sample_context.txt"), lang: "text", block: true)
  ]
]

#v(0.55em)
#note-box("Reading this snapshot", [
  *Tab 1* lists the tools turned on for this task. *Tab 2* holds the rolling action log, including the incoming instruction, the permission-denied error on `locked.txt`, and the successful fallback read of `input.txt`. *Tabs 3 to 5* hold temporary notes, the permanent diary, and the built-in clock. *Tabs 6 and 7* show two open file tabs side by side, and *Tab 8* reports total workspace fullness at 0.2 percent.
])

#pagebreak()

#heading(level: 1, numbering: none, outlined: true)[Appendix C: Plain-Language Glossary]

Short definitions of key terms used throughout this report.

#{
  set par(justify: false, leading: 0.65em, spacing: 0.35em)
  set text(font: font-sans, size: 8.0pt, fill: body-col, hyphenate: false)
  let row-bg = (x, y) => if y == 0 { tint } else if calc.even(y) { rgb("#F8FAFC") } else { white }
  let rows = (
    ([Agent harness], [The software wrapped around an AI model to manage its workspace, tools, memory, safety checks, and turn loop.]),
    ([Chat-thread harness], [A conventional tool such as OpenCode or Claude Code that stores work as a growing list of messages.]),
    ([Tab-state workspace], [Cognithor's design, rebuilding one fresh view each turn from open tabs saved in a local database.]),
    ([Built-in tab], [One of six permanent tabs: Available Apps, Past Actions, Notes, Diary, Simulated Clock, and Context Meter.]),
    ([Tool tab], [A persistent open tool window saved on disk until explicitly closed or hidden.]),
    ([Action log], [The rolling list recording recent goals, commands, and short results.]),
    ([Prefix caching], [A provider discount that charges much less when the beginning of a prompt matches the previous turn word for word.]),
    ([Cache cliff], [Loss of that discount when dropping an old row near the top of the prompt shifts everything underneath.]),
    ([Trimming / compaction], [Shortening oversized tab text to stay under budget while keeping full data stored on disk.]),
    ([Hide and unhide], [Actions that remove a tab from view without deleting its stored content.]),
    ([Tab-toggling loop], [Repeatedly hiding and revealing the same tabs back and forth, bypassing exact-repeat stall checks.]),
    ([Blind example copying], [Repeating literal sample values from a tool hint instead of choosing values suited to the task.]),
    ([Batch limit], [Safety cap allowing at most 32 commands and 2 identical copies in a single reply.]),
    ([Simulator parity], [Guarantee that the human test simulator executes the exact same rules and updates as the AI runner.]),
    ([Prompt injection], [Hostile instructions planted inside files, web pages, or emails trying to hijack an AI agent.]),
    ([Weighted token cost], [Effective prompt cost charging new text at full price and cached prompt openings at one-tenth price.]),
    ([Empty reply], [A turn where hidden thinking uses the entire reply limit, leaving no visible text or command.]),
    ([Clean-room test], [Testing inside a brand-new folder, isolated Python environment, empty database, and fresh port.]),
    ([Path traversal], [Crafted file or web paths containing `..` segments that try to escape an allowed directory.]),
    ([MCP], [Model Context Protocol, a common standard for connecting AI agent tools to external plugins and services.]),
  )
  figure(
    kind: table,
    supplement: [Table],
    caption: [Plain-language definitions of terms used in this report.],
    block(width: 100%, breakable: false)[
      #table(
        columns: (3.85cm, 1fr),
        inset: (x: 6pt, y: 5.0pt),
        stroke: (x: none, y: 0.35pt + rule-xlt),
        fill: row-bg,
        align: left + top,
        table.hline(stroke: 1.05pt + ink),
        table.header(
          text(weight: "bold", fill: ink)[Term],
          text(weight: "bold", fill: ink)[Plain-Language Meaning],
          table.hline(stroke: 0.6pt + rule-dk),
        ),
        ..rows.map(((t, d)) => (text(weight: "semibold", fill: ink)[#t], d)).flatten(),
        table.hline(stroke: 1.05pt + ink),
      )
    ],
  )
}

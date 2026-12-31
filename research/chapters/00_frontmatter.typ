#import "../template.typ": *

// ══════════════════════════════════════════════════════════════════════════════
// ACADEMIC TITLE PAGE
// ══════════════════════════════════════════════════════════════════════════════
#hide-chrome.update(true)
#page(margin: (top: 2.2cm, bottom: 2.0cm, left: 2.45cm, right: 2.45cm))[
  #align(center)[
    #text(font: font-sans, size: 8.2pt, weight: "semibold", fill: accent, tracking: 0.14em)[
      TECHNICAL EVALUATION REPORT
    ]
    #v(0.65cm)
    #block(width: 94%)[
      #set par(justify: false, leading: 0.35em)
      #set text(hyphenate: false)
      #text(font: font-sans, size: 21pt, weight: "bold", fill: ink)[
        Evaluating Cognithor:\
        Strengths, Trade-Offs, and Design of a\
        Tab-State Agent Harness
      ]
    ]
    #v(0.4cm)
    #block(width: 84%)[
      #set par(justify: false, leading: 0.58em)
      #text(font: font-body, size: 10.8pt, style: "italic", fill: muted)[
        What works, what costs more, and how a screen-of-tabs workspace compares
        with chat-based AI agent tools across 7,678 logged tests
      ]
    ]
    #v(0.65cm)
    #line(length: 4.5cm, stroke: 0.8pt + accent)
    #v(0.45cm)
    #text(font: font-sans, size: 9.8pt, weight: "semibold", fill: ink)[
      Tomi Yang
    ]
    #linebreak()
    #v(2pt)
    #text(font: font-sans, size: 8.3pt, fill: muted)[
      Cognithor Research Evaluation · December 31, 2026
    ]
  ]

  #v(0.95cm)

  #block(width: 100%, inset: (x: 0.85cm))[
    #align(center)[
      #text(font: font-sans, size: 8.8pt, weight: "bold", fill: ink, tracking: 0.08em)[ABSTRACT]
    ]
    #v(0.45em)
    #set par(justify: false, leading: 0.70em, spacing: 0.95em)
    #text(font: font-body, size: 9.3pt, fill: body-col)[
      Most software tools that drive AI agents work like a long chat thread. Every message, action, and file opened is appended to the bottom of the thread and sent back to the AI model on every step. That approach is simple and inexpensive on short jobs, because AI providers discount repeated text at the start of a request. On long jobs, however, the thread fills with stale output, exact details disappear when old text is summarized, and teams have limited visibility into what the agent is currently holding in mind.

      We built and evaluated Cognithor, an alternative design modeled on how a person manages attention and memory while working at a screen of open tabs. Rather than accumulating text until a forced summary flattens everything together, Cognithor separates lasting facts from passing details: important long-term knowledge stays in a permanent diary, short-term notes fade out naturally once no longer needed, and older tab data moves out of active view while remaining stored on disk so the agent can retrieve it by command whenever required. On each step, Cognithor builds one fresh snapshot containing six permanent workspace tabs, any open tool tabs, and a bounded log of recent actions. The AI model responds with plain-text instructions instead of vendor-specific tool formats, so the same engine works across cloud and local models. Our evaluation draws on 7,678 logged test runs across 305 rounds, totaling 209.5 million input tokens and 25.6 million output tokens, focused on the practical outcomes teams care about: task quality, model degradation, cost over long jobs, ease of monitoring, safety, and multi-agent setup.

      Cognithor matches OpenCode on task completion in every tested category: 10 out of 10 status reports, 18 out of 18 turn-budget tests, 25 out of 25 memory tasks, 98 out of 100 goals on a long sequence, 15 out of 15 single-agent workflows, 8 out of 8 multi-agent workflows, and 9 out of 9 large tool-output searches. It does not measurably degrade recall up to 845,600 characters of context and ignores all 107 prompt-injection attacks we ran. Its core advantages are transparency, crash durability, built-in memory and clocks, provider portability, and straightforward multi-agent email coordination. Its main weakness is billed cost: although raw prompt size flattens out and is 3.32 times smaller at 100 goals, placing the changing action log near the top of the prompt disables provider prefix discounts. As a result, OpenCode remains 2.53 to 10.7 times cheaper to run once those discounts are included. Controlled tests show that moving recent history to the end of the prompt restores 2.4 to 2.7 times more discount reuse, making that layout change the highest-priority improvement ahead.
    ]
  ]

  #v(0.8cm)
  #summary-metrics((
    ("7,678", "Logged test runs"),
    ("5", "Core claims tested"),
    ("74", "Built-in tools"),
    ("0", "Secret leaks"),
  ))

  #v(1fr)
  #line(length: 100%, stroke: 0.45pt + rule-lt)
  #v(0.35em)
  #align(center)[
    #text(font: font-sans, size: 7.7pt, fill: muted)[
      Primary comparison: Cognithor vs. OpenCode #h(0.9em) | #h(0.9em)
      Archive: 4,816 raw JSON logs and 3,281 run bundles
    ]
  ]
]

// ══════════════════════════════════════════════════════════════════════════════
// TABLE OF CONTENTS — dedicated airy page with uniform line pitch
// ══════════════════════════════════════════════════════════════════════════════
#page(margin: (top: 2.5cm, bottom: 2.4cm, left: 2.6cm, right: 2.6cm))[
  #text(font: font-sans, size: 17pt, weight: "bold", fill: ink)[Contents]
  #v(6pt)
  #line(length: 100%, stroke: 0.9pt + accent)
  #v(0.9em)

  #{
    set par(justify: false, leading: 0.72em, spacing: 0pt)
    show outline.entry.where(level: 1): it => {
      block(breakable: false, above: 13pt, below: 6pt)[
        #text(font: font-sans, size: 9.8pt, weight: "bold", fill: ink)[#it]
      ]
    }
    show outline.entry.where(level: 2): it => {
      block(breakable: false, above: 7.5pt, below: 7.5pt, inset: (left: 1.4em))[
        #text(font: font-sans, size: 8.8pt, fill: body-col)[#it]
      ]
    }
    outline(title: none, indent: 0pt, depth: 2)
  }
]

// ══════════════════════════════════════════════════════════════════════════════
// LIST OF FIGURES — dedicated airy page with uniform line pitch
// ══════════════════════════════════════════════════════════════════════════════
#page(margin: (top: 2.5cm, bottom: 2.4cm, left: 2.6cm, right: 2.6cm))[
  #text(font: font-sans, size: 17pt, weight: "bold", fill: ink)[List of Figures]
  #v(6pt)
  #line(length: 100%, stroke: 0.9pt + accent)
  #v(0.9em)

  #{
    set par(justify: false, leading: 0.72em, spacing: 0pt)
    show outline.entry: it => {
      block(breakable: false, above: 10pt, below: 10pt)[
        #text(font: font-sans, size: 8.8pt, fill: body-col)[#it]
      ]
    }
    outline(title: none, target: figure.where(kind: image))
  }
]

#hide-chrome.update(false)

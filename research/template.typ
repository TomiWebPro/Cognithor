// ══════════════════════════════════════════════════════════════════════════════
// Cognithor Research Paper — Clean Academic Technical Report Design System
// ══════════════════════════════════════════════════════════════════════════════

// Restrained academic palette
#let ink       = rgb("#0F172A")
#let ink-mid   = rgb("#1E293B")
#let body-col  = rgb("#243040")
#let muted     = rgb("#5A6878")
#let rule-dk   = rgb("#334155")
#let rule-lt   = rgb("#CBD5E1")
#let rule-xlt  = rgb("#E2E8F0")
#let tint      = rgb("#F8FAFC")
#let accent    = rgb("#0F766E")
#let accent-lt = rgb("#F0FDFA")
#let link-col  = rgb("#1D4ED8")

#let font-body = "Libertinus Serif"
#let font-sans = "Noto Sans"
#let font-mono = "Liberation Mono"

#let hide-chrome = state("hide-chrome", false)

#let setup-paper(
  title: "",
  subtitle: "",
  short-title: "Cognithor Empirical Evaluation",
  body,
) = {
  set document(
    title: title,
    author: "Cognithor Research Campaign",
    keywords: (
      "Cognithor",
      "AI agent harness",
      "tab-state world model",
      "LLM evaluation",
      "prompt caching",
      "multi-agent systems",
    ),
  )

  set page(
    paper: "a4",
    margin: (top: 2.5cm, bottom: 2.4cm, left: 2.45cm, right: 2.45cm),
    header: context {
      if hide-chrome.get() { return }
      let pg = counter(page).get().first()
      if pg <= 1 { return }
      let hs = query(selector(heading.where(level: 1, outlined: true)).before(here()))
      let sec = if hs.len() > 0 { hs.last().body } else { short-title }
      block(
        width: 100%,
        inset: (bottom: 5pt),
        stroke: (bottom: 0.45pt + rule-lt),
        grid(
          columns: (1fr, auto),
          column-gutter: 12pt,
          align: (left + bottom, right + bottom),
          text(font: font-sans, size: 7.6pt, fill: muted)[#sec],
          text(font: font-sans, size: 7.4pt, fill: muted)[#short-title],
        ),
      )
    },
    footer: context {
      if hide-chrome.get() { return }
      let pg = counter(page).get().first()
      if pg <= 1 { return }
      let tot = counter(page).final().first()
      block(
        width: 100%,
        inset: (top: 5pt),
        stroke: (top: 0.4pt + rule-xlt),
        grid(
          columns: (1fr, auto),
          align: (left + top, right + top),
          text(font: font-sans, size: 7.4pt, fill: muted)[December 2026],
          text(font: font-sans, size: 7.6pt, fill: ink-mid)[#pg / #tot],
        ),
      )
    },
  )

  // Subtle paragraph-vs-line rhythm: identical 1.0x intra-line gap, clean 1.25x list, clean 1.4x paragraph
  set text(
    font: font-body,
    size: 9.6pt,
    fill: body-col,
    lang: "en",
    hyphenate: false,
    top-edge: "cap-height",
    bottom-edge: "baseline",
  )
  set par(justify: false, leading: 0.70em, spacing: 1.15em)

  // List item spacing strictly > par.leading (no cramped bullet jumps!)
  set list(indent: 0.9em, body-indent: 0.55em, spacing: 0.92em, marker: text(fill: accent, size: 7.5pt)[•])
  set enum(indent: 0.9em, body-indent: 0.55em, spacing: 0.92em)

  // Clean heading hierarchy (1 -> 1.1 -> 1.1.1) with explicit, uniform pt spacing
  set heading(numbering: "1.1.1")
  show heading: set text(font: font-sans, fill: ink)
  show heading.where(level: 1): it => {
    pagebreak(weak: true)
    block(
      breakable: false,
      sticky: true,
      width: 100%,
      above: 0pt,
      below: 12pt,
    )[
      #set par(justify: false, leading: 0.45em, spacing: 0pt)
      #stack(
        dir: ttb,
        spacing: 7pt,
        text(size: 14.5pt, weight: "bold", fill: ink)[
          #if it.numbering != none {
            text(fill: accent)[#counter(heading).display("1.")#h(0.45em)]
          }
          #it.body
        ],
        line(length: 100%, stroke: 0.9pt + accent),
      )
    ]
  }
  show heading.where(level: 2): it => block(
    breakable: false,
    sticky: true,
    width: 100%,
    above: 22pt,
    below: 11pt,
  )[
    #set par(justify: false, leading: 0.45em)
    #text(size: 11.1pt, weight: "bold", fill: ink-mid)[
      #if it.numbering != none {
        text(fill: accent)[#counter(heading).display("1.1")#h(0.45em)]
      }
      #it.body
    ]
  ]
  show heading.where(level: 3): it => block(
    breakable: false,
    sticky: true,
    width: 100%,
    above: 15pt,
    below: 8pt,
  )[
    #set par(justify: false, leading: 0.45em)
    #text(size: 9.8pt, weight: "semibold", fill: ink-mid)[
      #if it.numbering != none {
        text(fill: muted)[#counter(heading).display("1.1.1")#h(0.4em)]
      }
      #it.body
    ]
  ]

  // Matched-x-height inline monospace — scales proportionally everywhere (body & tables!)
  show raw.where(block: false): set text(
    font: font-mono,
    size: 0.87em,
    fill: ink-mid,
  )
  show raw.where(block: true): set text(
    font: font-mono,
    size: 7.0pt,
    fill: ink,
  )

  // Links
  show link: set text(fill: link-col)

  // Clean booktabs-style table defaults (no vertical rules, no heavy fills)
  set table(
    inset: (x: 5.5pt, y: 4.8pt),
    stroke: none,
    align: left + top,
  )

  // Keep figures & tables cleanly separated from headings and prose (no weak v() collapsing)
  show figure.where(kind: image): it => block(
    width: 100%,
    breakable: false,
    above: 16pt,
    below: 20pt,
    it,
  )
  show figure.where(kind: table): it => block(
    width: 100%,
    above: 14pt,
    below: 18pt,
    it,
  )
  show figure.caption: it => {
    set par(justify: false, leading: 0.62em)
    block(
      width: 97%,
      inset: (top: 4pt),
      text(font: font-sans, size: 8.15pt, fill: muted)[
        #text(weight: "bold", fill: ink-mid)[#it.supplement #context it.counter.display(it.numbering): ]
        #it.body
      ],
    )
  }

  body
}

// ── Quiet research-question heading block ─────────────────────────────────────
// Introduces each RQ clearly in sequential order without badge clutter.
#let rq(num, title, subtitle: none) = {
  v(1.15em, weak: true)
  block(
    width: 100%,
    breakable: false,
    sticky: true,
    above: 0.9em,
    below: 0.5em,
    inset: (left: 10pt, y: 2pt),
    stroke: (left: 2.2pt + accent),
  )[
    #set par(justify: false, leading: 0.55em)
    #set text(hyphenate: false)
    #text(font: font-sans, size: 10.6pt, weight: "bold", fill: ink)[
      #text(fill: accent)[RQ#num.]#h(0.35em)#title
    ]
    #if subtitle != none {
      linebreak()
      v(2pt)
      text(font: font-body, size: 9.0pt, style: "italic", fill: muted)[#subtitle]
    }
  ]
}

// ── Restrained shaded note (use sparingly) ────────────────────────────────────
#let note-box(title, body) = {
  v(0.5em, weak: true)
  block(
    width: 100%,
    breakable: false,
    above: 0.6em,
    below: 0.7em,
    fill: tint,
    stroke: (left: 2.2pt + rule-dk, rest: 0.35pt + rule-xlt),
    inset: (x: 11pt, y: 8.5pt),
  )[
    #set par(justify: false, leading: 0.60em, spacing: 0.65em)
    #text(font: font-sans, size: 8.8pt, weight: "bold", fill: ink)[#title]
    #v(3pt)
    #text(font: font-body, size: 9.2pt, fill: body-col)[#body]
  ]
}

// ── Clean code / trace block ──────────────────────────────────────────────────
#let code-block(caption, body, size: 6.8pt, lang: "text", breakable: true) = {
  v(0.5em, weak: true)
  block(
    width: 100%,
    breakable: breakable,
    above: 0.5em,
    below: 0.7em,
    stroke: 0.45pt + rule-lt,
    radius: 2pt,
  )[
    #if caption != "" {
      block(
        width: 100%,
        sticky: true,
        fill: tint,
        stroke: (bottom: 0.45pt + rule-lt),
        inset: (x: 9pt, y: 4.5pt),
        text(font: font-sans, size: 7.7pt, weight: "semibold", fill: ink-mid)[#caption],
      )
    }
    #block(
      width: 100%,
      fill: white,
      inset: (x: 9pt, y: 7pt),
      {
        set par(justify: false, leading: 0.46em, spacing: 0.3em)
        show raw.where(block: true): it => text(font: font-mono, size: size, fill: ink)[#it]
        if type(body) == str {
          raw(body, lang: lang, block: true)
        } else {
          body
        }
      },
    )
  ]
}

// ── Figure wrapper ────────────────────────────────────────────────────────────
#let fig-box(path, caption, width: 100%) = {
  figure(
    image(path, width: width),
    caption: caption,
    supplement: [Figure],
    placement: none,
  )
}

// ── Booktabs table wrapper ────────────────────────────────────────────────────
#let booktabs(caption, cols, header-cells, rows, size: 8.1pt, breakable: false, align-cols: auto) = {
  let tbl-content = {
    set par(justify: false, leading: 0.68em, spacing: 0.45em)
    set text(font: font-sans, size: size, fill: body-col, hyphenate: false)
    table(
      columns: cols,
      align: if align-cols == auto { left + top } else { align-cols },
      table.hline(stroke: 1.05pt + ink),
      table.header(
        ..header-cells.map(h => text(weight: "bold", fill: ink)[#h]),
        table.hline(stroke: 0.55pt + rule-dk),
      ),
      ..rows,
      table.hline(stroke: 1.05pt + ink),
    )
  }
  figure(
    kind: table,
    supplement: [Table],
    caption: caption,
    if breakable {
      block(width: 100%, breakable: true, tbl-content)
    } else {
      block(width: 100%, breakable: false, tbl-content)
    },
  )
}

// Subtle summary stat strip (used once in Executive Overview / Title if needed)
#let summary-metrics(items) = {
  v(0.4em)
  block(
    width: 100%,
    breakable: false,
    stroke: (y: 0.55pt + rule-lt),
    inset: (y: 8pt),
    grid(
      columns: (1fr,) * items.len(),
      column-gutter: 12pt,
      ..items.map(((val, lbl)) => align(center)[
        #text(font: font-sans, size: 13.5pt, weight: "bold", fill: ink)[#val]
        #linebreak()
        #v(1.5pt)
        #text(font: font-sans, size: 7.4pt, fill: muted)[#lbl]
      ])
    ),
  )
  v(0.5em)
}

# Issue files (auditor → builder channel)

The auditor (`cognithor-audit` job) writes issues here. The builder
(`cognithor-app-builder` job) works them before taking new queue items.

## Convention

- One file per issue: `issues/NNN-short-slug.md`, NNN zero-padded, pick the
  next free number (check `ls issues/` first).
- Never duplicate an open issue — read the directory before writing.
- Never edit another run's file except to flip its Status when YOU do the work.
- Frontend-companion findings are tracked here until Cognithorin has its own
  issue pipeline; paths under `/home/tomi/Cognithorin` or `../Cognithorin`
  refer to that repository's `main` branch unless stated otherwise.

## Template

```
# [P0|P1|P2] short title

- Status: open | claimed | done
- Area: security | drift | waste | leverage | vision
- Found: <date> by cognithor-audit (run #<id>)
- App/core paths: <file:line refs>

## Problem
What is wrong, concretely. Include the offending snippet or output.

## Why it matters (vision link)
Which VISION.md line this violates or advances.

## Suggested fix
Concrete steps a builder run can do in one session. Prefer an app-shaped
fix over a core change; if core is unavoidable, say so and why.

## Builder notes
(leave empty; builder fills in what it did + commit)
```

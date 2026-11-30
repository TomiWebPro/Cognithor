# [P2] `pdf_reader` imports `pypdf` but `requirements.txt` does not declare it

- Status: open
- Area: leverage
- Found: 2026-11-25 by manual project audit
- App/core paths:
  - `apps/pdf_reader/handler.py:15` — `from pypdf import PdfReader`
  - `requirements.txt` — no `pypdf` dependency
  - `tests/test_apps_pdf_reader.py` — depends on whatever happens to be installed in the environment

## Problem

A clean install from the declared requirements does not guarantee that `pdf_reader` can import its parser. The current machine happens to have `pypdf`, masking the packaging defect.

## Why it matters (vision link)

Extension-only growth only works if each app's dependencies are reproducible. An undeclared dependency breaks fresh installs and CI.

## Suggested fix

Add a pinned `pypdf` requirement or a documented optional extra, update packaging metadata, and test `pdf_reader` in a clean environment.

## Builder notes

# Queue: media (media & composite)
Owned app_ids: pdf_reader, csv_table, image_describe, workflow, stage_digest.
- [x] stage_digest — read the agent's open tabs into one compact digest: per-stage status/results, missing-stage flags, handoff-ready JSON (proposal: proposals/stage_digest/SPEC.md); collect/observe counterpart to workflow's fan-out, completes the compose loop (live tabs via injected context + explicit `tabs` offline path; capped tabs/chars/seconds, allowlisted summary keys)
- [x] pdf_reader — page text extract, truncated per-tab (pypdf; capped pages/chars/seconds, sanitised text)
- [x] csv_table — head/preview + filter (contains/equals/regex); capped rows/chars/scan/time
- [x] image_describe — dimensions/EXIF/thumbnail → tab; full VLM later (Pillow; ASCII luminance thumbnail as text, capped pixels/chars/EXIF/seconds, path-guarded)
- [x] workflow — chained recipe search→read→edit→test via _open_tabs fan-out; proves multi-app orchestration (staged tabs + custom steps allowlist, capped steps/strings/chars)

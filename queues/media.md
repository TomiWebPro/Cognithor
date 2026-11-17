# Queue: media (media & composite)
Owned app_ids: pdf_reader, csv_table, image_describe, workflow.
- [x] pdf_reader — page text extract, truncated per-tab (pypdf; capped pages/chars/seconds, sanitised text)
- [x] csv_table — head/preview + filter (contains/equals/regex); capped rows/chars/scan/time
- [x] image_describe — dimensions/EXIF/thumbnail → tab; full VLM later (Pillow; ASCII luminance thumbnail as text, capped pixels/chars/EXIF/seconds, path-guarded)
- [x] workflow — chained recipe search→read→edit→test via _open_tabs fan-out; proves multi-app orchestration (staged tabs + custom steps allowlist, capped steps/strings/chars)

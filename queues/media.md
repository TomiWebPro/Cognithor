# Queue: media (media & composite)
Owned app_ids: pdf_reader, csv_table, image_describe, workflow.
- [x] pdf_reader — page text extract, truncated per-tab (pypdf; capped pages/chars/seconds, sanitised text)
- [ ] csv_table — head/preview + simple filter
- [ ] image_describe — dimensions/EXIF/thumbnail → tab; full VLM later
- [ ] workflow — chained recipe search→read→edit→test via _open_tabs fan-out; proves multi-app orchestration

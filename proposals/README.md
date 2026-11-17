# Proposals (R&D → departments)
Ideator writes one dir per proposed app: `proposals/<app_id>/SPEC.md` (+ optional manifest.py draft, handler.py skeleton, sim step).
Gate promotes accepted specs into `queues/<dept>.md`. Builders consume queues top-down, never duplicate.

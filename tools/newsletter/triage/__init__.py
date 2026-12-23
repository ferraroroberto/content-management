"""Newsletter triage — Gmail-label ingestion, link extraction, history and criteria.

Adapter layer over the vendored read-only ``google_oauth`` Gmail client (never
modify that package — extend here). See ``docs/publishing/newsletter-triage-criteria.md``.
"""

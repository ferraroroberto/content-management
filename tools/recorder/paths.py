"""Where the recorder keeps its runtime data."""

from __future__ import annotations

from pathlib import Path

from src.runtime_data import runtime_db_path


def usage_db_path(*, create: bool = False) -> Path:
    """The usage log's database: one answer for the server that writes it and the panel that reads its structure."""
    return runtime_db_path("recorder", "usage.sqlite3", create=create)

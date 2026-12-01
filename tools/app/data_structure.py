"""⚙️ Settings > Data structure: the vendored viewer, hosted as a Streamlit component.

The viewer is plain browser JavaScript, so it runs in a component frame served
from ``data_structure_view/``. The structure is read on each script run and handed
to the frame as an argument: no route and no poll. The reading is the vendored
``src/schema_routes.py``'s: read-only, structure only, never a row.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import streamlit as st
import streamlit.components.v1 as components

from src.schema_routes import SchemaDatabase, database_payload
from tools.check_ip import db as check_ip_db
from tools.recorder.paths import usage_db_path

_FRONTEND = Path(__file__).with_name("data_structure_view")
_KEY = "settings-data-structure"

_viewer = components.declare_component("data_structure", path=str(_FRONTEND))


def schema_databases() -> list[SchemaDatabase]:
    """The SQLite files this app keeps, each resolved exactly as its writer resolves it."""
    return [
        SchemaDatabase("check-ip", "Check IP matches", check_ip_db.db_path()),
        SchemaDatabase("recorder-usage", "Recorder usage log", usage_db_path()),
    ]


def render() -> None:
    st.subheader("Data structure")
    st.caption(
        "How this app's databases are built: their tables, columns and links. "
        "Read-only, and no row of data is shown."
    )
    databases: list[dict[str, Any]] = [database_payload(database) for database in schema_databases()]
    _viewer(
        databases=databases,
        # The frame's value numbers its "Try again" asks; echoing it back tells
        # the frame that this payload was read after the ask.
        answered=st.session_state.get(_KEY, 0),
        key=_KEY,
        default=0,
    )

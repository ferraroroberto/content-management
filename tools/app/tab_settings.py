"""⚙️ Settings: the Google connection, then the app's data structure.

The Google part shows what the fleet's Google connection settings row shows (state, masked
account, permissions, last use, how to reconnect), never a token or its path.
Each render of this section asks Google live; nothing is cached or polled, so
an old "Connected" is never repeated.
"""

from __future__ import annotations

import logging
from typing import Optional

import streamlit as st

from src.google_oauth import EXPIRED, MISSING, UNKNOWN
from tools.app import data_structure
from tools.newsletter.triage import google_connection as gc
from tools.newsletter.triage.gmail import load_triage_config

logger = logging.getLogger("app.settings")

# Healthy reads as a plain value; only an exception is highlighted.
_HIGHLIGHT = {MISSING: st.warning, EXPIRED: st.error, UNKNOWN: st.info}


def _read() -> Optional[tuple[gc.ConnectionView, Optional[gc.ConnectionView]]]:
    try:
        return gc.connection_report(load_triage_config())
    except Exception as exc:  # whatever went wrong, the state was not established
        logger.warning("⚠️ Google connection could not be read (%s)", type(exc).__name__)
        return None


def _render_connection(view: gc.ConnectionView) -> None:
    status = f"**Gmail** · {view.word}"
    highlight = _HIGHLIGHT.get(view.state)
    if highlight is None:
        st.markdown(status)
    else:
        highlight(f"{status} — {view.note}")
    st.markdown(
        f"- Account: `{view.account}`\n"
        f"- Permissions: `{view.scopes}`\n"
        f"- Last used: {view.last_used}"
    )
    if view.command:
        st.caption("To reconnect, run this in the repo folder on this computer, then check again:")
        st.code(view.command, language=None, wrap_lines=True)


def _render_google() -> None:
    st.subheader("Google")
    st.button("🔄 check again", key="settings-google-check")
    with st.spinner("Checking…"):
        report = _read()
    if report is None:
        st.info("**Gmail** · Unknown — the connection could not be checked, so it is not known whether it works.")
        return
    shared, earlier = report
    _render_connection(shared)
    if earlier is not None:
        st.warning(f"**Earlier token** · {earlier.word} — {gc.stand_in_note(earlier)}")


def run() -> None:
    st.header("⚙️ settings")
    _render_google()
    data_structure.render()

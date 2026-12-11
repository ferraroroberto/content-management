"""Settle a may-be-live X post against X's scheduled list.

After the final Schedule click a composer that does not clear proves nothing: X
may have taken the post. The scheduled list is the record of what it took, so a
row in that state is read back from it. This module only reads; it clicks nothing.

Three answers, never two: listed (``LIVE``), not listed (``FAIL``) and not
readable (``UNCONFIRMED``). "Not listed" is said only after the list rendered,
stopped growing and every entry's date was understood. A list with no entry at
all reads as not readable, because it looks the same as one that never loaded.
"""

from __future__ import annotations

import logging
import unicodedata
from datetime import datetime
from typing import Any, Optional

from playwright.sync_api import Page

from tools.planning._session_base import PANEL_LOAD_MS
from tools.planning.row_outcome import RowStatus
from tools.planning.twitter.twitter_labels import SCHEDULED_FOR_RE

logger = logging.getLogger("twitter_scheduled_list")

SCHEDULED_LIST_URL = "https://x.com/compose/post/unsent/scheduled"
# X keeps other dialogs mounted, so the list is the one whose Scheduled tab is selected.
_SELECTED_TAB = 'a[href="/compose/post/unsent/scheduled"][aria-selected="true"]'
_ENTRY = '[data-testid="unsentTweet"], div:has(> div svg[data-icon="icon-calendar-schedule"])'

#: How long the first entry may take to render.
LIST_RENDER_TIMEOUT_MS = 15000
#: Scrolls before a still-growing list counts as not read to its end.
MAX_SCROLL_ROUNDS = 40
#: Caption characters compared: enough to tell two posts apart, few enough that a
#: link or handle X redraws further down the text does not break the match.
OPENING_CHARS = 40

# Each entry as [all its text, its post text]. X draws emoji as images, so the
# post text takes an image's alt where ``textContent`` would drop the character.
_READ_ENTRIES_JS = """
els => els.map(el => {
  const read = n => !n ? '' : n.nodeType === 3 ? n.textContent
    : n.nodeName === 'IMG' ? (n.alt || '') : n.nodeName === 'BR' ? ' '
    : Array.from(n.childNodes, read).join('');
  const tweetText = el.querySelector('[data-testid="tweetText"]');
  if (tweetText) return [el.textContent, read(tweetText)];
  const body = Array.from(el.children)
    .filter(c => !c.querySelector('svg[data-icon="icon-calendar-schedule"]'))
    .map(read)
    .join(' ');
  return [el.textContent, body];
})
"""

_STRAIGHT_QUOTES = str.maketrans({"‘": "'", "’": "'", "“": '"', "”": '"'})


def _normalise(text: str) -> str:
    """One spelling for a caption as typed and as X draws it back."""
    text = unicodedata.normalize("NFKC", text).translate(_STRAIGHT_QUOTES)
    return " ".join(text.replace("\ufe0f", "").split())


def _listed_at(entry_text: str) -> Optional[datetime]:
    """The local date and time an entry says it will send at, or ``None`` if unreadable."""
    match = SCHEDULED_FOR_RE.search(entry_text)
    if not match:
        return None
    try:
        return datetime.strptime(" ".join(match.groups()), "%b %d %Y %I:%M %p")
    except ValueError:
        return None


def _read_entries(page: Page) -> set[tuple[str, str]]:
    """Every entry of the scheduled list, scrolled until no new one appears."""
    dialog = page.locator('[role="dialog"]').filter(has=page.locator(_SELECTED_TAB))
    entries = dialog.locator(_ENTRY)
    entries.first.wait_for(timeout=LIST_RENDER_TIMEOUT_MS)
    seen: set[tuple[str, str]] = set()
    for _ in range(MAX_SCROLL_ROUNDS):
        page.wait_for_timeout(PANEL_LOAD_MS)
        batch = {(whole, text) for whole, text in entries.evaluate_all(_READ_ENTRIES_JS)}
        if batch <= seen:
            return seen
        seen |= batch
        entries.last.scroll_into_view_if_needed()
    raise RuntimeError(f"the list was still growing after {MAX_SCROLL_ROUNDS} scrolls")


def check_scheduled_list(session: Any, when: datetime, caption: str) -> tuple[RowStatus, str]:
    """Whether X lists a post opening like ``caption`` at ``when``, and why.

    ``session`` is the open ``TwitterSession``; ``when`` is local time, which is
    how X shows the list. Never raises: a failure to read is an answer.
    """
    opening = _normalise(caption)[:OPENING_CHARS]
    slot = when.strftime("%a %Y-%m-%d %H:%M")
    unreadable = "check on X before the next run: its scheduled list could not be read"
    if not opening:
        return RowStatus.UNCONFIRMED, f"{unreadable} against a row with no caption"
    try:
        session.goto_with_login_check(SCHEDULED_LIST_URL)
        entries = _read_entries(session.page)
    except Exception as err:  # noqa: BLE001 — any failure to read means "unknown"
        reason = (str(err).splitlines() or [""])[0]
        logger.warning("⚠️ Could not read X's scheduled list: %s: %s", type(err).__name__, reason)
        return RowStatus.UNCONFIRMED, f"{unreadable} ({type(err).__name__}: {reason})"

    logger.info("📋 X's scheduled list: %d entries read, looking for %s", len(entries), slot)
    undated = 0
    for whole, text in entries:
        listed_at = _listed_at(whole)
        if listed_at is None:
            undated += 1
        elif listed_at == when and _normalise(text).startswith(opening):
            return RowStatus.LIVE, f"confirmed from X's scheduled list at {slot}"
    if undated:
        return RowStatus.UNCONFIRMED, f"{unreadable} ({undated} of {len(entries)} entries had no date it understands)"
    return RowStatus.FAIL, f"not in X's scheduled list at {slot}"

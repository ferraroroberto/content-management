"""Confirm LinkedIn's page count for a carousel document before it is scheduled.

After 'Done' closes the Share-a-document dialog, the composer shows the
attached document as a card reading ``<title> • N pages``. That count is
LinkedIn's own reading of the processed upload, so the carousel route compares
it with the local PDF's count and refuses to schedule on a mismatch or when no
count can be read.

Only the composer card is trusted: the published feed card has been seen to
read '0 pages' on documents whose every page renders.
"""

from __future__ import annotations

import logging
from typing import Optional

from playwright.sync_api import Page

from tools.planning._session_base import POLL_MS
from tools.planning.linkedin.linkedin_composer import composer_dialog
from tools.planning.linkedin.linkedin_labels import DOCUMENT_PAGES_RE

logger = logging.getLogger("linkedin_schedule")

# The card mounts a moment after 'Done'; a live probe saw it within ~3 s.
READ_TIMEOUT_MS = 15000


def read_document_page_count(page: Page, *, timeout_ms: int = READ_TIMEOUT_MS) -> Optional[int]:
    """The page count on the composer's attached-document card, or None if unread.

    ``None`` means no count could be read, which the caller treats as a
    failure, never as a match.
    """
    deadline = page.evaluate("() => Date.now()") + timeout_ms
    while True:
        try:
            texts = composer_dialog(page).get_by_text(DOCUMENT_PAGES_RE).all_inner_texts()
        except Exception as err:
            logger.debug("Document page-count probe failed: %s", err)
            texts = []
        for text in texts:
            match = DOCUMENT_PAGES_RE.search(text)
            if match:
                return int(match.group(1))
        if page.evaluate("() => Date.now()") >= deadline:
            return None
        page.wait_for_timeout(POLL_MS)


def assert_document_page_count(page: Page, expected: int) -> None:
    """Raise ``RuntimeError`` unless the composer's document card shows ``expected`` pages."""
    shown = read_document_page_count(page)
    if shown != expected:
        reading = "no page count" if shown is None else f"{shown} pages"
        raise RuntimeError(
            f"LinkedIn's document card shows {reading}; the PDF has {expected}. "
            f"Refusing to schedule a carousel LinkedIn did not process whole."
        )
    logger.info("📄 LinkedIn's document card confirms %d pages.", shown)


__all__ = ["READ_TIMEOUT_MS", "assert_document_page_count", "read_document_page_count"]

"""The wait for LinkedIn's background media upload after the final Schedule click.

``linkedin_composer.finalize_schedule`` runs it for media posts (video, carousel
PDF). Logs to the ``linkedin_composer`` logger, like the rest of the Schedule
tail.
"""

from __future__ import annotations

import logging
import re

from playwright.sync_api import Page

from tools.planning._session_base import (
    CLICK_SETTLE_MS,
    UPLOAD_DONE_MS,
    UPLOAD_POLL_MS,
    UPLOAD_SAFETY_BUFFER_MS,
)

logger = logging.getLogger("linkedin_composer")


# ---------- Post-Schedule upload-complete wait ----------

# After the final Schedule click, LinkedIn closes the composer immediately
# but keeps uploading media in the background (videos AND document PDFs).
# Tearing down Playwright before the upload finishes results in a scheduled
# post with no media attached ("Something went wrong, please try reloading").
# We hunt several rollout-dependent signals, then fall back to a fixed
# conservative wait if none is found.
_UPLOAD_IN_PROGRESS_SELECTORS = (
    'div[aria-label*="upload" i]:not([aria-label*="complete" i])',
    'div[role="status"]:has-text("Uploading")',
    'div[role="alert"]:has-text("upload" i)',
    'div:has-text("don\'t close")',
    'div:has-text("Don\'t close")',
    'div:has-text("Do not close")',
    'div:has-text("video is uploading")',
    'div:has-text("Uploading your video")',
    'div:has-text("document is uploading")',
    'div:has-text("Uploading your document")',
    'div.global-alert',
    '[data-test-global-alert-id]',
)

_UPLOAD_COMPLETE_TEXT_RE = re.compile(
    r"(upload\s*complete|video\s*uploaded|document\s*uploaded|"
    r"successfully\s*scheduled|post\s*scheduled|"
    r"your\s*post\s*will\s*be\s*published)",
    re.I,
)


def _upload_in_progress_visible(page: Page) -> bool:
    for sel in _UPLOAD_IN_PROGRESS_SELECTORS:
        try:
            if page.locator(sel).count() > 0:
                return True
        except Exception:
            continue
    return False


def wait_for_upload_complete(page: Page, *, timeout_ms: int = 420000) -> bool:
    """Block until LI's background media upload signals completion.

    Strategy:
      1. Settle ~2s post-Schedule so the toast/banner has time to mount.
      2. If an explicit "upload complete" / "post scheduled" text appears,
         return immediately.
      3. Otherwise, if an in-progress indicator was at any point visible,
         poll until they all disappear (then add a 3-second buffer).
      4. If no indicator ever showed (LI may already be done, or use a
         selector not on the list), hold the browser open for 60 seconds
         as a safety buffer.

    ``timeout_ms`` is the hard cap on the in-progress polling loop
    (default 7 minutes) — long enough for a 30-50 MB clip on a slow uplink.
    """
    page.wait_for_timeout(UPLOAD_POLL_MS)

    try:
        if page.get_by_text(_UPLOAD_COMPLETE_TEXT_RE).count() > 0:
            logger.info("✅ LI upload-complete signal already visible — proceeding.")
            page.wait_for_timeout(UPLOAD_POLL_MS)
            return True
    except Exception:
        pass

    saw_in_progress = _upload_in_progress_visible(page)
    if not saw_in_progress:
        for _ in range(8):  # ~4s
            page.wait_for_timeout(CLICK_SETTLE_MS)
            if _upload_in_progress_visible(page):
                saw_in_progress = True
                break
            try:
                if page.get_by_text(_UPLOAD_COMPLETE_TEXT_RE).count() > 0:
                    logger.info("✅ LI upload-complete signal appeared during settle.")
                    page.wait_for_timeout(UPLOAD_POLL_MS)
                    return True
            except Exception:
                pass

    if not saw_in_progress:
        logger.info(
            "ℹ️ No LI upload-in-progress indicator detected; holding the browser "
            "open for 60s as a safety buffer so a slow background upload can finish."
        )
        page.wait_for_timeout(UPLOAD_SAFETY_BUFFER_MS)
        return True

    logger.info(
        "⏳ LI background upload in progress — polling for completion "
        "(max %ds). Browser will stay open until done.", timeout_ms // 1000,
    )
    deadline = page.evaluate("() => Date.now()") + timeout_ms
    last_log = 0
    while page.evaluate("() => Date.now()") < deadline:
        try:
            if page.get_by_text(_UPLOAD_COMPLETE_TEXT_RE).count() > 0:
                logger.info("✅ LI upload-complete text detected.")
                page.wait_for_timeout(UPLOAD_DONE_MS)
                return True
        except Exception:
            pass
        if not _upload_in_progress_visible(page):
            logger.info("✅ LI upload-in-progress indicator gone; upload likely complete.")
            page.wait_for_timeout(UPLOAD_DONE_MS)
            return True
        now = page.evaluate("() => Date.now()")
        if now - last_log > 15000:
            logger.info("⏳ ...still uploading (%ds elapsed).",
                        (now - (deadline - timeout_ms)) // 1000)
            last_log = now
        page.wait_for_timeout(UPLOAD_POLL_MS)

    logger.warning(
        "⚠️ LI upload-complete signal not received within %ds. "
        "The scheduled post MAY be incomplete — verify in Scheduled posts.",
        timeout_ms // 1000,
    )
    return False

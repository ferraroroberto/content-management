"""LinkedIn video composer driver for the weekly-video orchestrator.

Walks the LinkedIn feed's native ``Video`` composer for one clip:
feed → Video → upload .mp4 → Next → caption (long body) → Schedule →
date+time → Next → final Schedule. Mirrors the photo flow in
``planning.linkedin.schedule_linkedin_posts`` and ends on the same
``linkedin_composer.finalize_schedule``; the photo flow's ALT step is
intentionally skipped (videos have no ALT in LinkedIn's UI). The session,
login check, and schedule-dialog helpers are all imported from the sister
package — no duplication.
"""

from __future__ import annotations

import logging
import sys
from pathlib import Path

from playwright.sync_api import FileChooser, Page
from playwright.sync_api import TimeoutError as PWTimeoutError

sys.path.append(str(Path(__file__).parents[3]))
from tools.planning._failure import PostMayBeLiveError  # noqa: E402
from tools.planning._session_base import (  # noqa: E402
    COMPOSER_SETTLE_MS,
    DIALOG_MOUNT_MS,
    PANEL_LOAD_MS,
    results_dir,
)
from tools.planning.linkedin.linkedin_composer import (  # noqa: E402
    button_is_enabled,
    close_dialogs,
    dialog_next_button,
    fill_caption_with_mentions,
    finalize_schedule,
    open_feed_file_chooser,
    open_schedule_dialog,
)
from tools.planning.linkedin.linkedin_labels import VIDEO_TEXT_RE  # noqa: E402
from tools.planning.linkedin.linkedin_schedule_picker import set_schedule_datetime  # noqa: E402
from tools.planning.linkedin.linkedin_session import (  # noqa: E402
    LinkedInSession,
    LoginRequiredError,
    load_linkedin_config,
)
from tools.planning.row_outcome import RowStatus  # noqa: E402
from tools.planning.videos.videos_session import VideoRow  # noqa: E402

logger = logging.getLogger("videos_linkedin")

# Re-exported for backward compatibility with any caller that imported these
# names from videos_linkedin in the past. New code should import directly
# from ``planning.linkedin.linkedin_composer``.
_fill_caption_with_mentions = fill_caption_with_mentions


def _click_video_button(page: Page) -> FileChooser:
    """Click the feed's 'Video' until its file chooser opens; return the chooser.

    Mirrors ``_click_add_photo`` from the photo flow but targets the
    ``Video`` affordance, a ``<p>Video</p>`` label matched by visible text
    (matching by accessible name caught a feed "Play video" button instead).
    The chooser firing is the proof the click landed, so a click swallowed
    during feed hydration is re-clicked here rather than surfacing minutes
    later as a video that never finished processing.
    """
    return open_feed_file_chooser(page, VIDEO_TEXT_RE, "Video")


def _upload_video(chooser: FileChooser, video_path: Path) -> None:
    """Push the .mp4 through the file chooser the 'Video' click opened."""
    try:
        chooser.set_files(str(video_path))
    except Exception as err:
        raise RuntimeError(f"Could not upload video to LinkedIn editor: {err}")


def _wait_for_video_ready(page: Page, timeout_ms: int = 180000) -> None:
    """Wait for LinkedIn to finish processing the uploaded video.

    Signal: the editor's primary ``Next`` button becomes enabled and the
    progress bar (when present) is gone. We poll for the Next button being
    clickable inside the open dialog with a generous timeout (LinkedIn
    transcoding can take a couple of minutes for longer clips).
    """
    deadline = page.evaluate("() => Date.now()") + timeout_ms
    while page.evaluate("() => Date.now()") < deadline:
        next_btn = dialog_next_button(page).first
        try:
            # ``button_is_enabled`` because get_attribute("disabled") returns
            # "" — falsy — for a disabled button, so the naive truthiness test
            # this used to run reported a still-transcoding editor as ready.
            ready = next_btn.count() and button_is_enabled(next_btn)
        except Exception:
            ready = False
        if ready:
            return
        page.wait_for_timeout(COMPOSER_SETTLE_MS)
    raise RuntimeError("LinkedIn video processing did not finish within the timeout window.")


def _click_video_next(page: Page) -> None:
    """Click 'Next' in the video editor → goes to the composer."""
    try:
        dialog_next_button(page).first.click(timeout=10000)
    except Exception as err:
        raise RuntimeError(f"Could not click 'Next' in the video editor: {err}")


def schedule_one_video(
    session: LinkedInSession,
    li_cfg: dict,
    video_cfg: dict,
    row: VideoRow,
    *,
    dry_run: bool,
) -> str:
    """Drive the LinkedIn UI for one clip; returns a one-line status string."""
    page = session.page
    label = row.day_title

    session.goto_with_login_check(li_cfg["feed_url"])
    chooser = _click_video_button(page)
    _upload_video(chooser, row.payload.video_path)
    _wait_for_video_ready(page)
    _click_video_next(page)
    page.wait_for_timeout(PANEL_LOAD_MS)

    if not row.payload.caption_long:
        raise RuntimeError("LinkedIn requires the clip page body as the caption — body is empty.")
    _fill_caption_with_mentions(page, row.payload.caption_long)
    page.wait_for_timeout(DIALOG_MOUNT_MS)

    open_schedule_dialog(page)
    page.wait_for_timeout(COMPOSER_SETTLE_MS)
    set_schedule_datetime(
        page, row.day,
        video_cfg["post_hour_local"], video_cfg["post_minute_local"],
    )

    out_dir = results_dir("videos")
    out_dir.mkdir(parents=True, exist_ok=True)

    if dry_run:
        shot = out_dir / f"{label}-li-dryrun.png"
        page.screenshot(path=str(shot), full_page=False)
        logger.info("✅ DRY-RUN %s LI: schedule dialog ready, screenshot → %s", label, shot)
        close_dialogs(page)
        return "LI:DRY"

    # wait_for_upload is CRITICAL here: LinkedIn creates the scheduled post
    # but the .mp4 never finishes uploading if the session closes early.
    finalize_schedule(page, out_dir, f"{label}-li", log_label=f"{label} LI", wait_for_upload=True)
    return "LI:LIVE"


def run(
    rows: list[VideoRow],
    video_cfg: dict,
    *,
    dry_run: bool,
) -> list[dict]:
    """Open a single LI session, drive every row, return per-row status dicts.

    Status dict shape (matches sister schedulers): ``{"day", "status", "detail"}``
    where status ∈ ``LIVE`` / ``DRY`` / ``FAIL`` / ``LOGIN-REQUIRED`` /
    ``UNCONFIRMED``. An ``UNCONFIRMED`` row's composer is not closed.
    """
    if not rows:
        return []
    li_cfg = load_linkedin_config()
    results: list[dict] = []
    with LinkedInSession(li_cfg) as session:
        for row in rows:
            try:
                status = schedule_one_video(session, li_cfg, video_cfg, row, dry_run=dry_run)
                results.append({
                    "day": row.day_title,
                    "status": RowStatus.DRY if dry_run else RowStatus.LIVE,
                    "detail": status,
                })
            except LoginRequiredError as err:
                logger.error("❌ LI login required: %s", err)
                results.append({"day": row.day_title, "status": RowStatus.LOGIN_REQUIRED, "detail": str(err)})
                # Login error is fatal for the whole platform — mark remaining rows.
                for remaining in rows[rows.index(row) + 1:]:
                    results.append({
                        "day": remaining.day_title,
                        "status": RowStatus.LOGIN_REQUIRED,
                        "detail": "LI login required (set on a prior row).",
                    })
                break
            except PostMayBeLiveError as err:
                shot = session.screenshot_failure(f"{row.day_title}-li-video-unconfirmed")
                logger.error(
                    "❓ LI %s unconfirmed — it may be scheduled, check LI before re-running: %s (screenshot %s)",
                    row.day_title, err, shot,
                )
                # No dialog close: it could abort a submit still being processed.
                results.append({
                    "day": row.day_title,
                    "status": RowStatus.UNCONFIRMED,
                    "detail": f"may be scheduled, check LI before re-running: {err} (screenshot {shot})",
                })
            except (RuntimeError, FileNotFoundError, PWTimeoutError) as err:
                shot = session.screenshot_failure(f"{row.day_title}-li-video-error")
                logger.error("❌ LI %s failed: %s (screenshot %s)", row.day_title, err, shot)
                results.append({
                    "day": row.day_title,
                    "status": RowStatus.FAIL,
                    "detail": f"{err} (screenshot {shot})",
                })
                try:
                    close_dialogs(session.page)
                except Exception:
                    pass
    return results

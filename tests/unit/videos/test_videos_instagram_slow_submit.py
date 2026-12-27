"""A Reel submit Meta is still working on is never reported as a plain failure.

The Reels composer can stay open on the submit overlay for a long time and still
succeed. The driver waits while the overlay shows, and a submit it cannot read
ends the row ``UNCONFIRMED`` with the composer left alone: the Reel may be in the
Planner, so a re-run would schedule it twice.

No browser: the page runs on a virtual clock and the composer steps are stubbed.
"""

from __future__ import annotations

import tempfile
import unittest
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from tools.planning._failure import PostMayBeLiveError
from tools.planning.videos import videos_instagram as vi
from tools.planning.videos import videos_session as vs

COMPOSER_URL = "https://business.facebook.com/latest/reels_composer/?asset_id=1"
PLANNER_URL = "https://business.facebook.com/latest/content_calendar"


class _Text:
    def __init__(self, visible: bool) -> None:
        self.visible = visible

    @property
    def first(self) -> "_Text":
        return self

    def is_visible(self) -> bool:
        return self.visible

    def count(self) -> int:
        return int(self.visible)


class _SubmittingPage:
    """Reels composer showing the submit overlay until ``overlay_ms``, leaving at ``closes_at``."""

    def __init__(self, *, overlay_ms: float, closes_at: float | None) -> None:
        self.now = 0.0
        self.overlay_ms = overlay_ms
        self.closes_at = closes_at
        self.screenshot = mock.Mock()

    @property
    def url(self) -> str:
        closed = self.closes_at is not None and self.now >= self.closes_at
        return PLANNER_URL if closed else COMPOSER_URL

    def evaluate(self, _expr: str) -> float:
        return self.now

    def wait_for_timeout(self, ms: float) -> None:
        self.now += ms

    def get_by_text(self, pattern) -> _Text:
        return _Text(self.now < self.overlay_ms and bool(pattern.search("Scheduling your reel…")))


def _schedule(page: _SubmittingPage, *, click_error: Exception | None = None) -> str:
    def click(_page, label: str) -> None:
        if label == "Schedule" and click_error is not None:
            raise click_error

    row = SimpleNamespace(
        day_title="20260309", day=date(2026, 3, 9),
        payload=SimpleNamespace(video_path=Path("clip.mp4"), caption_short="cap"),
    )
    with tempfile.TemporaryDirectory() as tmp, mock.patch.multiple(
        vi,
        open_day_schedule_menu=mock.DEFAULT,
        wait_reels_composer_ready=mock.DEFAULT,
        reel_add_video=mock.DEFAULT,
        fill_post_text=mock.DEFAULT,
        wait_reel_footer_enabled=mock.DEFAULT,
        select_reel_schedule_option=mock.DEFAULT,
        set_reel_schedule_datetime=mock.DEFAULT,
        dismiss_reel_success_dialog=mock.DEFAULT,
        click_reel_footer=mock.MagicMock(side_effect=click),
        results_dir=mock.MagicMock(return_value=Path(tmp)),
    ):
        return vi.schedule_one_video(
            SimpleNamespace(page=page), {}, {"post_hour_local": 9, "post_minute_local": 0},
            row, dry_run=False,
        )


class SlowReelSubmitTests(unittest.TestCase):
    def test_slow_submit_that_completes_is_scheduled(self) -> None:
        page = _SubmittingPage(overlay_ms=90_000, closes_at=92_000)
        self.assertEqual(_schedule(page), "IG:LIVE")

    def test_submit_still_running_at_the_ceiling_may_be_live(self) -> None:
        page = _SubmittingPage(overlay_ms=10_000_000, closes_at=None)
        with self.assertRaises(PostMayBeLiveError):
            _schedule(page)
        self.assertLess(page.now, 300_000, "the wait must be bounded")

    def test_composer_left_open_without_overlay_may_be_live(self) -> None:
        page = _SubmittingPage(overlay_ms=0, closes_at=None)
        with self.assertRaises(PostMayBeLiveError):
            _schedule(page)
        self.assertLess(page.now, 40_000, "no overlay, no extra wait")

    def test_a_failing_schedule_click_may_be_live(self) -> None:
        page = _SubmittingPage(overlay_ms=0, closes_at=None)
        with self.assertRaises(PostMayBeLiveError):
            _schedule(page, click_error=RuntimeError("click timed out"))


class UnconfirmedRowTests(unittest.TestCase):
    def _drive(self, err: Exception) -> tuple[list[dict], mock.Mock]:
        cancel = mock.Mock()
        session = mock.MagicMock()
        session.__enter__.return_value = session
        rows = [SimpleNamespace(day_title="20260309")]
        with self.assertLogs("videos_instagram", level="ERROR"):
            results = vs.run_video_driver(
                rows, {}, dry_run=False, platform="IG", log=vi.logger,
                load_cfg=lambda: {"feed_url": PLANNER_URL}, session_cls=lambda cfg: session,
                schedule_one=mock.Mock(side_effect=err), return_home=mock.Mock(),
                cancel_composer=cancel, login_settle_ms=0,
            )
        return results, cancel

    def test_may_be_live_row_is_unconfirmed_and_not_cancelled(self) -> None:
        results, cancel = self._drive(PostMayBeLiveError("composer did not close"))
        self.assertEqual(str(results[0]["status"]), "UNCONFIRMED")
        self.assertIn("check", results[0]["detail"])
        cancel.assert_not_called()

    def test_earlier_failure_is_still_failed_and_cancelled(self) -> None:
        results, cancel = self._drive(RuntimeError("composer never opened"))
        self.assertEqual(str(results[0]["status"]), "FAIL")
        cancel.assert_called_once()


if __name__ == "__main__":
    unittest.main()

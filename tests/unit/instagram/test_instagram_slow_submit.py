"""A submit Meta is still working on is never reported as a plain failure.

After the Schedule click the composer can stay on "Scheduling your post…" for a
long time and still succeed. The driver waits while that overlay shows, and a
submit it cannot read ends ``UNCONFIRMED``: the story or post may be in the
Planner, so a re-run would schedule it twice.

No browser, no Notion: the page runs on a virtual clock and the rest is stubbed.
"""

from __future__ import annotations

import argparse
import unittest
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from tools.planning._wip_rows import ScheduleRow
from tools.planning.instagram import schedule_instagram_posts as sched

COMPOSER_URL = "https://business.facebook.com/latest/composer/?asset_id=1"
PLANNER_URL = "https://business.facebook.com/latest/content_calendar"


class _Overlay:
    def __init__(self, page: "_SubmittingPage", text: str) -> None:
        self.page = page
        self.text = text

    @property
    def first(self) -> "_Overlay":
        return self

    def is_visible(self) -> bool:
        return bool(self.page.overlay_text) and self.page.now < self.page.overlay_ms

    def count(self) -> int:
        return int(self.is_visible())


class _SubmittingPage:
    """Composer showing the submit overlay until ``overlay_ms``, leaving at ``closes_at``."""

    def __init__(self, *, overlay_ms: float, closes_at: float | None,
                 overlay_text: str = "Scheduling your post…") -> None:
        self.now = 0.0
        self.overlay_ms = overlay_ms
        self.closes_at = closes_at
        self.overlay_text = overlay_text
        self.screenshot = mock.Mock()

    @property
    def url(self) -> str:
        closed = self.closes_at is not None and self.now >= self.closes_at
        return PLANNER_URL if closed else COMPOSER_URL

    def evaluate(self, _expr: str) -> float:
        return self.now

    def wait_for_timeout(self, ms: float) -> None:
        self.now += ms

    def get_by_text(self, pattern) -> _Overlay:
        return _Overlay(self, self.overlay_text if pattern.search(self.overlay_text) else "")


def _run_post(page: _SubmittingPage, *, click_error: Exception | None = None) -> str:
    cfg = {"post_hour_local": 15, "post_minute_local": 0, "feed_url": PLANNER_URL}
    row = SimpleNamespace(day=date(2026, 3, 9), day_title="20260309")
    with mock.patch.multiple(
        sched,
        open_day_schedule_menu=mock.DEFAULT,
        _dismiss_initial_schedule_submodal=mock.DEFAULT,
        upload_files=mock.DEFAULT,
        fill_post_text=mock.DEFAULT,
        _ensure_set_date_toggle_on=mock.DEFAULT,
        _set_all_visible_date_time=mock.DEFAULT,
        wait_action_button_enabled=mock.DEFAULT,
        dismiss_meta_verified_modal=mock.MagicMock(return_value=False),
        results_dir=mock.DEFAULT,
        _click_action_button=mock.MagicMock(side_effect=click_error),
    ):
        return sched.schedule_post(
            SimpleNamespace(page=page), cfg, row, sched.PostPayload(), dry_run=False,
        )


class SlowSubmitTests(unittest.TestCase):
    def test_slow_submit_that_completes_is_scheduled(self) -> None:
        page = _SubmittingPage(overlay_ms=90_000, closes_at=92_000)
        self.assertEqual(_run_post(page), "post:LIVE")

    def test_story_overlay_wording_is_waited_for_too(self) -> None:
        page = _SubmittingPage(overlay_ms=60_000, closes_at=61_000,
                               overlay_text="Scheduling your story…")
        self.assertEqual(_run_post(page), "post:LIVE")

    def test_submit_still_running_at_the_ceiling_may_be_live(self) -> None:
        page = _SubmittingPage(overlay_ms=10_000_000, closes_at=None)
        with self.assertRaises(sched.PostMayBeLiveError):
            _run_post(page)
        self.assertLess(page.now, 300_000, "the wait must be bounded")

    def test_composer_left_open_without_overlay_may_be_live(self) -> None:
        page = _SubmittingPage(overlay_ms=0, closes_at=None)
        with self.assertRaises(sched.PostMayBeLiveError):
            _run_post(page)
        self.assertLess(page.now, 40_000, "no overlay, no extra wait")

    def test_a_failing_schedule_click_may_be_live(self) -> None:
        page = _SubmittingPage(overlay_ms=0, closes_at=None)
        with self.assertRaises(sched.PostMayBeLiveError):
            _run_post(page, click_error=RuntimeError("click timed out"))


class UnconfirmedRowTests(unittest.TestCase):
    def setUp(self) -> None:
        row = ScheduleRow("p1", date(2026, 1, 5), ["i"], "cap", None)
        row.thread_ig = None
        payload = SimpleNamespace(image_paths=[Path("a.png")], caption="cap")
        args = argparse.Namespace(week_start=None, date=None, all_wip=True, dry_run=False,
                                  live=True, force=False, debug=False)
        cfg = {"editorial_db_id": "0" * 32, "editorial_columns": {},
               "feed_url": PLANNER_URL, "dry_run_default": True}
        session = mock.MagicMock()
        session.__enter__.return_value = session
        patched = mock.patch.multiple(
            sched,
            parse_args=lambda: args,
            configure_logger=mock.DEFAULT,
            load_instagram_config=lambda: cfg,
            load_notion_token=lambda: "tok",
            notion_or_none=lambda *a, **k: object(),
            fetch_wip_ig_rows=lambda *a, **k: [row],
            resolve_story_payload=lambda *a: payload,
            resolve_post_payload=lambda *a: payload,
            InstagramSession=lambda cfg: session,
            dismiss_meta_verified_modal=mock.DEFAULT,
            return_to_planner=mock.DEFAULT,
            cancel_composer=mock.DEFAULT,
            untick_wip=mock.DEFAULT,
            schedule_story=mock.MagicMock(return_value="story:LIVE"),
            schedule_post=mock.MagicMock(
                side_effect=sched.PostMayBeLiveError("Post composer did not close")),
        )
        self.mocks = patched.start()
        self.addCleanup(patched.stop)

    def test_row_is_unconfirmed_stays_ticked_and_is_not_cancelled(self) -> None:
        code, results = sched.main()
        self.assertEqual((code, str(results[0]["status"])), (11, "UNCONFIRMED"))
        self.assertIn("post:UNCONFIRMED", results[0]["detail"])
        self.mocks["untick_wip"].assert_not_called()
        # Cancel on a composer still submitting could abort or discard it.
        self.mocks["cancel_composer"].assert_not_called()


if __name__ == "__main__":
    unittest.main()

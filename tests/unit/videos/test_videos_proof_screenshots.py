"""A LIVE Twitter / Threads / Instagram video row leaves a before and an after screenshot.

The after shot is taken once the platform's own success wait has passed, and
neither shot can change the row's outcome. Dry-run and failure screenshots keep
their own names.

No browser: every composer helper is a stub that records into the fake page.

Run: & .\\.venv\\Scripts\\python.exe -m unittest discover tests -v
"""

from __future__ import annotations

import tempfile
import unittest
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from playwright.sync_api import TimeoutError as PWTimeoutError

from tools.planning.videos import videos_instagram, videos_threads, videos_twitter

DAY = "20260105"
VIDEO_CFG = {"post_hour_local": 19, "post_minute_local": 0}


class FakePage:
    """Records screenshots and composer steps in one list, so their order shows."""

    def __init__(self, broken_shots: tuple[str, ...] = ()):
        self.events: list[str] = []
        self.broken_shots = broken_shots

    def screenshot(self, *, path: str, full_page: bool) -> None:
        name = Path(path).name
        if name.endswith(self.broken_shots):
            raise PWTimeoutError("screenshot timed out")
        self.events.append(name)

    def wait_for_timeout(self, ms: int) -> None:
        pass


class _ProofCase:
    """Shared expectations; each subclass names its module and composer helpers."""

    module = None
    slug = ""
    live = ""
    composer: tuple = ()
    submit = ""
    success_wait = ""

    def _schedule(self, page: FakePage, *, dry_run: bool = False, confirmed: bool = True) -> str:
        out = tempfile.TemporaryDirectory()
        self.addCleanup(out.cleanup)
        patches = {name: mock.Mock() for name in self.composer}
        patches["results_dir"] = mock.Mock(return_value=Path(out.name))
        for name in (self.submit, self.success_wait):
            patches[name] = mock.Mock(
                side_effect=lambda *a, _name=name, **k: page.events.append(_name) or confirmed
            )
        for name, value in patches.items():
            patcher = mock.patch.object(self.module, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        row = SimpleNamespace(
            day_title=DAY, day=date(2026, 1, 5),
            payload=SimpleNamespace(caption_short="caption", video_path=Path("clip.mp4")),
        )
        return self.module.schedule_one_video(
            SimpleNamespace(page=page), {}, VIDEO_CFG, row, dry_run=dry_run,
        )

    def _shot(self, kind: str) -> str:
        return f"{DAY}-{self.slug}-{kind}.png"

    def test_live_row_takes_both_shots_around_the_submit(self):
        page = FakePage()
        with self.assertLogs(self.module.logger, level="INFO") as logs:
            self.assertEqual(self._schedule(page), self.live)
        events = page.events
        # The last submit call: Instagram's footer helper clicks "Next" first.
        final_submit = max(i for i, event in enumerate(events) if event == self.submit)
        self.assertEqual(events[final_submit - 1], self._shot("pre"))
        self.assertLess(events.index(self.success_wait), events.index(self._shot("after")))
        self.assertTrue(any("LIVE" in line and self._shot("after") in line for line in logs.output))

    def test_screenshot_errors_leave_the_row_live(self):
        page = FakePage(broken_shots=("-pre.png", "-after.png"))
        with self.assertLogs(self.module.logger, level="INFO") as logs:
            self.assertEqual(self._schedule(page), self.live)
        self.assertIn(self.submit, page.events)
        for kind in ("pre", "after"):
            self.assertTrue(any("WARNING" in line and self._shot(kind) in line for line in logs.output))
        self.assertTrue(any("LIVE" in line and "not captured" in line for line in logs.output))

    def test_dry_run_takes_only_the_dry_run_shot(self):
        page = FakePage()
        self._schedule(page, dry_run=True)
        shots = [e for e in page.events if e.endswith(".png")]
        self.assertEqual(shots, [self._shot("dryrun")])

    def test_unconfirmed_submit_takes_the_fail_shot_and_no_after_shot(self):
        page = FakePage()
        with self.assertRaises(RuntimeError):
            self._schedule(page, confirmed=False)
        self.assertIn(self._shot("FAIL"), page.events)
        self.assertNotIn(self._shot("after"), page.events)


class TwitterProofTests(_ProofCase, unittest.TestCase):
    module = videos_twitter
    slug, live = "tw", "TW:LIVE"
    submit, success_wait = "click_final_schedule_action", "wait_composer_clears"
    composer = (
        "click_compose_area", "type_caption", "upload_image", "_wait_for_video_upload_ready",
        "click_schedule_toolbar", "set_schedule_modal", "close_schedule_modal",
        "click_confirm_in_modal", "_wait_tweet_button_enabled",
    )


class ThreadsProofTests(_ProofCase, unittest.TestCase):
    module = videos_threads
    slug, live = "th", "TH:LIVE"
    submit, success_wait = "click_final_schedule_action", "wait_composer_closes"
    composer = (
        "open_composer", "type_caption", "upload_image", "open_three_dots_menu",
        "click_schedule_menuitem", "navigate_calendar_month", "click_calendar_day",
        "set_calendar_time", "discard_composer", "click_calendar_done",
    )


class InstagramProofTests(_ProofCase, unittest.TestCase):
    module = videos_instagram
    slug, live = "ig", "IG:LIVE"
    submit, success_wait = "click_reel_footer", "wait_reel_composer_closes"
    composer = (
        "open_day_schedule_menu", "wait_reels_composer_ready", "reel_add_video", "fill_post_text",
        "wait_reel_footer_enabled", "select_reel_schedule_option", "set_reel_schedule_datetime",
        "cancel_composer", "dismiss_reel_success_dialog",
    )


if __name__ == "__main__":
    unittest.main()

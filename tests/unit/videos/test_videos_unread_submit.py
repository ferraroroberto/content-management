"""An X, Threads or LinkedIn video submit that cannot be read is never a plain failure.

From the final Schedule click onward the platform may have accepted the clip, so
the row ends ``UNCONFIRMED`` with the composer left alone: a row read as ``FAIL``
is run again and the clip is scheduled twice.

No browser: the pages are mocks and the composer steps are stubbed.
"""

from __future__ import annotations

import contextlib
import tempfile
import unittest
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from tools.planning._failure import PostMayBeLiveError
from tools.planning.linkedin import linkedin_composer as lc
from tools.planning.videos import videos_linkedin as vl
from tools.planning.videos import videos_threads as vth
from tools.planning.videos import videos_twitter as vtw

VIDEO_CFG = {"post_hour_local": 9, "post_minute_local": 0}


def _row(day_title: str = "20260309") -> SimpleNamespace:
    return SimpleNamespace(
        day_title=day_title, day=date(2026, 3, 9),
        payload=SimpleNamespace(video_path=Path("clip.mp4"), caption_short="cap", caption_long="long"),
    )


@contextlib.contextmanager
def _stubbed(module, *steps: str, **replacements):
    """Stub the composer steps of ``module`` and give it a throwaway results folder."""
    with tempfile.TemporaryDirectory() as tmp:
        stubs = {name: mock.DEFAULT for name in steps}
        stubs.update(replacements)
        stubs["results_dir"] = mock.MagicMock(return_value=Path(tmp))
        with mock.patch.multiple(module, **stubs):
            yield


def _twitter(*, click_error: Exception | None = None, closed: bool = True,
             wait_error: Exception | None = None) -> str:
    with _stubbed(
        vtw, "click_compose_area", "type_caption", "upload_image", "_wait_for_video_upload_ready",
        "click_schedule_toolbar", "set_schedule_modal", "click_confirm_in_modal",
        "_wait_tweet_button_enabled",
        click_final_schedule_action=mock.MagicMock(side_effect=click_error),
        wait_composer_clears=mock.MagicMock(return_value=closed, side_effect=wait_error),
    ):
        return vtw.schedule_one_video(mock.Mock(), {}, VIDEO_CFG, _row(), dry_run=False)


def _threads(*, click_error: Exception | None = None, closed: bool = True,
             wait_error: Exception | None = None) -> str:
    with _stubbed(
        vth, "open_composer", "type_caption", "upload_image", "open_three_dots_menu",
        "click_schedule_menuitem", "navigate_calendar_month", "click_calendar_day",
        "set_calendar_time", "click_calendar_done",
        click_final_schedule_action=mock.MagicMock(side_effect=click_error),
        wait_composer_closes=mock.MagicMock(return_value=closed, side_effect=wait_error),
    ):
        return vth.schedule_one_video(mock.Mock(), {}, VIDEO_CFG, _row(), dry_run=False)


def _linkedin(*, click_error: Exception | None = None, closed: bool = True,
              wait_error: Exception | None = None) -> str:
    unread = wait_error or (None if closed else RuntimeError("No schedule confirmation within 45s"))
    with _stubbed(
        vl, "_click_video_button", "_upload_video", "_wait_for_video_ready", "_click_video_next",
        "_fill_caption_with_mentions", "open_schedule_dialog", "set_schedule_datetime",
    ), mock.patch.multiple(
        lc,
        click_schedule_confirm=mock.DEFAULT,
        composer_dialog=mock.DEFAULT,
        schedule_pre_state=mock.DEFAULT,
        wait_for_upload_complete=mock.DEFAULT,
        click_final_schedule=mock.MagicMock(side_effect=click_error),
        wait_for_schedule_confirmation=mock.MagicMock(return_value="toast", side_effect=unread),
    ):
        return vl.schedule_one_video(mock.Mock(), {"feed_url": "u"}, VIDEO_CFG, _row(), dry_run=False)


DRIVERS = {"TW": _twitter, "TH": _threads, "LI": _linkedin}


class UnreadSubmitTests(unittest.TestCase):
    def test_a_confirmed_submit_is_scheduled(self) -> None:
        for platform, schedule in DRIVERS.items():
            with self.subTest(platform=platform):
                self.assertEqual(schedule(), f"{platform}:LIVE")

    def test_anything_unread_from_the_final_click_may_be_live(self) -> None:
        cases = {
            "composer still open": {"closed": False},
            "click raised": {"click_error": RuntimeError("click timed out")},
            "wait raised": {"wait_error": OSError("target closed")},
        }
        for platform, schedule in DRIVERS.items():
            for name, kwargs in cases.items():
                with self.subTest(platform=platform, case=name):
                    with self.assertRaises(PostMayBeLiveError):
                        schedule(**kwargs)


class LinkedInRowLoopTests(unittest.TestCase):
    def _run(self, err: Exception) -> tuple[list[dict], mock.Mock]:
        session = mock.MagicMock()
        session.__enter__.return_value = session
        with mock.patch.multiple(
            vl,
            load_linkedin_config=mock.DEFAULT,
            LinkedInSession=mock.MagicMock(return_value=session),
            close_dialogs=mock.DEFAULT,
            schedule_one_video=mock.MagicMock(side_effect=[err, "LI:LIVE"]),
        ) as stubs, self.assertLogs("videos_linkedin", level="ERROR"):
            results = vl.run([_row("20260309"), _row("20260316")], VIDEO_CFG, dry_run=False)
        return results, stubs["close_dialogs"]

    def test_may_be_live_row_is_unconfirmed_and_its_composer_left_alone(self) -> None:
        results, close = self._run(PostMayBeLiveError("no confirmation"))
        self.assertEqual([str(r["status"]) for r in results], ["UNCONFIRMED", "LIVE"])
        self.assertIn("check", results[0]["detail"])
        close.assert_not_called()

    def test_earlier_failure_is_still_failed_and_closed(self) -> None:
        results, close = self._run(RuntimeError("composer never opened"))
        self.assertEqual(str(results[0]["status"]), "FAIL")
        close.assert_called_once()


if __name__ == "__main__":
    unittest.main()

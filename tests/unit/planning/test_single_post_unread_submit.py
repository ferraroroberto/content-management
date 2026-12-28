"""A LinkedIn or Threads single post whose submit cannot be read is ``UNCONFIRMED``.

The platform may have accepted the post, so the row must not read as ``FAIL``
(a re-run would schedule it twice) and its composer is left alone.

No browser, no Notion: the session is a mock and the composer steps are stubbed.
"""

from __future__ import annotations

import argparse
import logging
import tempfile
import unittest
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from tools.planning import _scheduler_main as sm
from tools.planning._failure import PostMayBeLiveError
from tools.planning._wip_rows import ScheduleRow
from tools.planning.linkedin import schedule_linkedin_posts as li
from tools.planning.threads import schedule_threads_posts as th

LOG = logging.getLogger("test_single_post_unread_submit")


def _args() -> argparse.Namespace:
    return argparse.Namespace(week_start=None, date=None, all_wip=True, dry_run=False, live=True,
                              force=False, debug=False)


def _session() -> mock.MagicMock:
    session = mock.MagicMock()
    session.__enter__.return_value = session
    session.screenshot_failure.return_value = "shot.png"
    return session


def _row(day_title: str) -> SimpleNamespace:
    return SimpleNamespace(day_title=day_title, day=date(2026, 3, 9), route="ILL",
                           page_id=day_title, existing_post_url=None)


class ThreadsUnreadSubmitTests(unittest.TestCase):
    def _run(self, *, click_error: Exception | None = None,
             open_error: Exception | None = None) -> tuple[int, list[dict], dict]:
        cfg = {"editorial_db_id": "0" * 32, "editorial_columns": {"wip_checkbox": "wip"},
               "feed_url": "https://feed", "post_hour_local": 9, "post_minute_local": 0}
        rows = [ScheduleRow("p1", date(2026, 3, 9), ["i"], "cap", None)]
        payload = SimpleNamespace(image_path=Path("img.png"), caption="cap")
        spies = {"cancel": mock.Mock(), "return_home": mock.Mock()}
        with tempfile.TemporaryDirectory() as tmp, mock.patch.multiple(
            th,
            open_composer=mock.MagicMock(side_effect=open_error),
            type_caption=mock.DEFAULT, upload_image=mock.DEFAULT,
            open_three_dots_menu=mock.DEFAULT, click_schedule_menuitem=mock.DEFAULT,
            navigate_calendar_month=mock.DEFAULT, click_calendar_day=mock.DEFAULT,
            set_calendar_time=mock.DEFAULT, click_calendar_done=mock.DEFAULT,
            click_final_schedule_action=mock.MagicMock(side_effect=click_error),
            wait_composer_closes=mock.MagicMock(return_value=True),
            results_dir=mock.MagicMock(return_value=Path(tmp)),
        ), mock.patch.object(sm, "notion_or_none", return_value=object()), \
                mock.patch.object(sm, "set_field") as set_field, self.assertLogs(LOG, level="ERROR"):
            code, results = sm.run_single_post_scheduler(
                _args(), platform="TH", log=LOG, cfg=cfg, load_token=lambda: "tok",
                session_cls=lambda _cfg: _session(), fetch_rows=lambda *a: rows,
                resolve_payload=lambda *a: payload, schedule_post=th.schedule_post,
                cancel_composer=spies["cancel"], return_home=spies["return_home"])
        spies["set_field"] = set_field
        return code, results, spies

    def test_unread_submit_is_unconfirmed_and_its_composer_left_alone(self) -> None:
        code, results, spies = self._run(click_error=RuntimeError("click timed out"))
        self.assertEqual((code, str(results[0]["status"])), (11, "UNCONFIRMED"))
        self.assertIn("check", results[0]["detail"])
        spies["cancel"].assert_not_called()
        spies["return_home"].assert_called_once()  # only the one that opens the row
        spies["set_field"].assert_not_called()

    def test_earlier_failure_is_still_failed_and_cancelled(self) -> None:
        code, results, spies = self._run(open_error=RuntimeError("composer never opened"))
        self.assertEqual((code, str(results[0]["status"])), (11, "FAIL"))
        spies["cancel"].assert_called()


class LinkedInUnreadSubmitTests(unittest.TestCase):
    def _run(self, err: Exception) -> tuple[int, list[dict], mock.Mock, mock.Mock]:
        with mock.patch.multiple(
            li,
            parse_args=mock.MagicMock(return_value=_args()),
            configure_logger=mock.DEFAULT,
            load_linkedin_config=mock.MagicMock(
                return_value={"editorial_db_id": "db", "editorial_columns": {}}),
            load_notion_token=mock.DEFAULT,
            notion_or_none=mock.DEFAULT,
            fetch_wip_li_rows=mock.MagicMock(return_value=[_row("20260309"), _row("20260316")]),
            LinkedInSession=mock.MagicMock(return_value=_session()),
            schedule_one_row=mock.MagicMock(side_effect=[err, "20260316: LIVE scheduled"]),
            close_dialogs=mock.DEFAULT,
            untick_wip=mock.DEFAULT,
        ) as stubs, self.assertLogs("linkedin_schedule", level="ERROR"):
            close, untick = stubs["close_dialogs"], stubs["untick_wip"]
            code, results = li.main()
        return code, results, close, untick

    def test_may_be_live_row_is_unconfirmed_and_its_composer_left_alone(self) -> None:
        code, results, close, untick = self._run(PostMayBeLiveError("no confirmation"))
        self.assertEqual(code, 11)
        self.assertEqual([str(r["status"]) for r in results], ["UNCONFIRMED", "LIVE"])
        self.assertIn("check", results[0]["detail"])
        close.assert_not_called()
        self.assertEqual([c.args[1] for c in untick.call_args_list], ["20260316"])

    def test_earlier_failure_is_still_failed_and_closed(self) -> None:
        _, results, close, _ = self._run(RuntimeError("composer never opened"))
        self.assertEqual(str(results[0]["status"]), "FAIL")
        close.assert_called_once()


if __name__ == "__main__":
    unittest.main()

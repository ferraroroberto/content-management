"""A composer whose date fields are missing or wrong must never be scheduled.

Run: & .\\.venv\\Scripts\\python.exe -m pytest tests/unit/instagram/test_instagram_date_fields.py
"""

from __future__ import annotations

import unittest
from datetime import date
from types import SimpleNamespace
from unittest import mock

from tools.planning.instagram import schedule_instagram_posts as sched

TARGET = date(2026, 3, 9)
TARGET_TEXT = "Mar 9, 2026"


class _FakeInputs:
    """The inputs matching one selector, mounting at ``page.mounts_at`` ms."""

    def __init__(self, page: "_FakePage") -> None:
        self.page = page

    def count(self) -> int:
        return self.page.sets if self.page.now >= self.page.mounts_at else 0

    def nth(self, _i: int) -> "_FakeInputs":
        return self

    def input_value(self, timeout: int = 0) -> str:
        return self.page.date_value


class _FakePage:
    def __init__(self, *, sets: int, date_value: str = TARGET_TEXT, mounts_at: int = 0) -> None:
        self.sets = sets
        self.date_value = date_value
        self.mounts_at = mounts_at
        self.now = 0
        self.keyboard = SimpleNamespace(press=lambda _key: None)

    def locator(self, _selector: str) -> _FakeInputs:
        return _FakeInputs(self)

    def get_by_text(self, _pattern) -> mock.MagicMock:
        return mock.MagicMock()

    def wait_for_timeout(self, ms: int) -> None:
        self.now += ms


def _schedule_story(page: _FakePage) -> tuple[mock.MagicMock, str]:
    """Run the live story driver; return the Schedule click mock and the error text."""
    cfg = {"story_hour_local": 10, "story_minute_local": 0, "feed_url": "x"}
    row = SimpleNamespace(day=TARGET, day_title="20260309")
    error = ""
    with mock.patch.multiple(
        sched,
        open_day_schedule_menu=mock.DEFAULT,
        _dismiss_initial_schedule_submodal=mock.DEFAULT,
        upload_files=mock.DEFAULT,
        fill_input=mock.DEFAULT,
        wait_action_button_enabled=mock.DEFAULT,
        _wait_composer_closes=mock.DEFAULT,
        results_dir=mock.DEFAULT,
        _click_action_button=mock.DEFAULT,
    ) as mocks:
        try:
            sched.schedule_story(
                SimpleNamespace(page=page), cfg, row, sched.PostPayload(), dry_run=False,
            )
        except RuntimeError as err:
            error = str(err)
    return mocks["_click_action_button"], error


class DateFieldTests(unittest.TestCase):
    def test_no_date_fields_fails_without_clicking_schedule(self) -> None:
        click, error = _schedule_story(_FakePage(sets=0))
        click.assert_not_called()
        self.assertIn("did not mount", error)

    def test_one_of_two_story_sets_fails(self) -> None:
        click, error = _schedule_story(_FakePage(sets=1))
        click.assert_not_called()
        self.assertIn("expected 2 set(s)", error)

    def test_wrong_date_read_back_fails_without_clicking_schedule(self) -> None:
        click, error = _schedule_story(_FakePage(sets=2, date_value="Mar 2, 2026"))
        click.assert_not_called()
        self.assertIn("Mar 2, 2026", error)

    def test_late_fields_are_waited_for_then_scheduled(self) -> None:
        page = _FakePage(sets=2, mounts_at=5000)
        click, error = _schedule_story(page)
        self.assertEqual(error, "")
        self.assertGreaterEqual(page.now, 5000)
        click.assert_called_once()

    def test_numeric_read_back_is_accepted(self) -> None:
        click, error = _schedule_story(_FakePage(sets=2, date_value="03/09/2026"))
        self.assertEqual(error, "")
        click.assert_called_once()

    def test_unreadable_date_fails(self) -> None:
        click, error = _schedule_story(_FakePage(sets=2, date_value=""))
        click.assert_not_called()
        self.assertIn("expected 2026-03-09", error)


if __name__ == "__main__":
    unittest.main()

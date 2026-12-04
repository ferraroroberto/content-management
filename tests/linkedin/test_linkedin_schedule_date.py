"""The Schedule dialog's date field parses its text only when it loses focus.

``fill()`` alone leaves LinkedIn's "Posting at …" summary on the old date, so
``_set_schedule_date`` used to reject every candidate format and fail the row.
The fake field below commits only on blur (Tab), as the live one does.

Run: & .\\.venv\\Scripts\\python.exe -m unittest discover tests -v
"""

from __future__ import annotations

import unittest
from datetime import date

from tools.planning.linkedin import linkedin_schedule_picker as picker
from tools.planning.linkedin.linkedin_labels import DATE_INPUT_SEL, SCHEDULE_SUMMARY_SEL

_MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


class _DateField:
    def __init__(self, page: "_FakePage") -> None:
        self._page = page

    @property
    def first(self) -> "_DateField":
        return self

    def wait_for(self, *, state: str, timeout: float) -> None:
        return None

    def fill(self, text: str) -> None:
        self._page.text = text

    def press(self, key: str) -> None:
        if key == "Tab":
            self._page.commit()


class _Summary:
    def __init__(self, page: "_FakePage") -> None:
        self._page = page

    @property
    def first(self) -> "_Summary":
        return self

    def count(self) -> int:
        return 1

    def inner_text(self, timeout: float) -> str:
        return self._page.summary


class _FakePage:
    """An en-US date field (M/D/YYYY) whose summary moves only on blur."""

    def __init__(self) -> None:
        self.text = ""
        self.summary = "Posting at Fri, Dec 4, 8:45 PM"
        self._now = 0

    def commit(self) -> None:
        try:
            month, day, year = (int(x) for x in self.text.split("/"))
            d = date(year, month, day)
        except ValueError:
            return
        self.summary = f"Posting at {d:%a}, {_MONTHS[d.month - 1]} {d.day}, 8:45 PM"

    def locator(self, selector: str):
        if selector == DATE_INPUT_SEL:
            return _DateField(self)
        assert selector == SCHEDULE_SUMMARY_SEL, selector
        return _Summary(self)

    def evaluate(self, _js: str) -> int:
        self._now += 100
        return self._now

    def wait_for_timeout(self, _ms: float) -> None:
        return None


class SetScheduleDateTests(unittest.TestCase):

    def test_date_commits_on_blur(self):
        page = _FakePage()
        picker._set_schedule_date(page, date(2026, 12, 9))
        self.assertEqual(page.summary, "Posting at Wed, Dec 9, 8:45 PM")


if __name__ == "__main__":
    unittest.main()

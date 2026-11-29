r"""The Reels composer wait runs end to end against a fake page.

``wait_reels_composer_ready`` is the first wait on the video path, so a name it
cannot resolve fails every Instagram reel. A first pass that finds the composer
not ready is what drives its pacing wait.

Run: & .\.venv\Scripts\python.exe -m unittest discover tests -v
"""

from __future__ import annotations

import unittest
from unittest import mock

from tools.planning._session_base import CLICK_SETTLE_MS
from tools.planning.instagram.instagram_reels import wait_reels_composer_ready


def _fake_page(add_button_counts: list[int]) -> mock.MagicMock:
    """A page on the composer URL whose clock advances by each requested wait."""
    page = mock.MagicMock()
    page.url = "https://business.facebook.com/latest/reels_composer/"
    clock = [0]
    page.evaluate.side_effect = lambda _js: clock[0]

    def wait(ms: int) -> None:
        clock[0] += ms

    page.wait_for_timeout.side_effect = wait
    page.get_by_role.return_value.count.side_effect = add_button_counts
    return page


class WaitReelsComposerReadyTests(unittest.TestCase):
    def test_waits_a_settle_tier_until_the_add_video_button_mounts(self) -> None:
        page = _fake_page([0, 1])

        wait_reels_composer_ready(page)

        page.wait_for_timeout.assert_called_once_with(CLICK_SETTLE_MS)
        page.get_by_role.return_value.first.wait_for.assert_called_once()

    def test_a_composer_that_never_loads_raises_after_the_timeout(self) -> None:
        page = _fake_page([0, 0])

        with self.assertRaisesRegex(RuntimeError, "Reels composer did not load"):
            wait_reels_composer_ready(page, timeout_ms=2 * CLICK_SETTLE_MS)


if __name__ == "__main__":
    unittest.main()

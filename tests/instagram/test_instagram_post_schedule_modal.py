"""Regression tests for dismissing post-Schedule upsell modals on Meta Planner.

After clicking Schedule on an Instagram post, Meta Business Suite can show a
monetization or upsell modal (such as "Simplify how you earn from Facebook")
with a dialog-scoped Close button while the browser is still on ``/composer``.
``_wait_composer_closes`` must dismiss that blocking dialog while polling so
the composer finishes redirecting back to the planner instead of timing out
and leaving WIP-IG ticked over an already-scheduled post.
"""

from __future__ import annotations

import unittest
from unittest import mock

from tools.planning.instagram.instagram_labels import CLOSE_BTN_RE
from tools.planning.instagram.schedule_instagram_posts import _wait_composer_closes


class _FakeComposerPage:
    """Minimal Playwright Page that only leaves ``/composer`` after modal dismissal."""

    def __init__(self, *, dismiss_unblocks: bool) -> None:
        self.now = 0.0
        self.url = "https://business.facebook.com/latest/composer/?asset_id=1"
        self.dismiss_unblocks = dismiss_unblocks
        self.dismiss_calls = 0

    def evaluate(self, _expr: str) -> float:
        return self.now

    def wait_for_timeout(self, ms: float) -> None:
        self.now += ms

    def mark_dismissed(self) -> bool:
        self.dismiss_calls += 1
        if self.dismiss_unblocks:
            self.url = "https://business.facebook.com/latest/content_calendar"
            return True
        return False


class WaitComposerClosesModalTests(unittest.TestCase):
    def test_dismisses_blocking_modal_and_returns_true(self) -> None:
        page = _FakeComposerPage(dismiss_unblocks=True)
        with mock.patch(
            "tools.planning.instagram.schedule_instagram_posts.dismiss_meta_verified_modal",
            side_effect=lambda _p: page.mark_dismissed(),
        ) as mock_dismiss:
            closed = _wait_composer_closes(
                page, "https://business.facebook.com/latest/content_calendar", timeout_ms=5000,
            )
        self.assertTrue(closed)
        self.assertGreaterEqual(mock_dismiss.call_count, 1)

    def test_times_out_when_composer_stays_open_without_modal(self) -> None:
        page = _FakeComposerPage(dismiss_unblocks=False)
        with mock.patch(
            "tools.planning.instagram.schedule_instagram_posts.dismiss_meta_verified_modal",
            return_value=False,
        ):
            closed = _wait_composer_closes(
                page, "https://business.facebook.com/latest/content_calendar", timeout_ms=1000,
            )
        self.assertFalse(closed)

    def test_close_label_matches_en_and_es(self) -> None:
        self.assertIsNotNone(CLOSE_BTN_RE.match("Close"))
        self.assertIsNotNone(CLOSE_BTN_RE.match("Cerrar"))


if __name__ == "__main__":
    unittest.main()

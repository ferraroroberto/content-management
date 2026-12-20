"""Every LinkedIn share-box click proves its real effect before it counts.

Every feed load logs React error #418 (hydration mismatch), so LinkedIn
re-renders the share box client-side and a click delivered right after
navigation is swallowed. ``click_feed_entry`` re-clicks until its ``landed``
check passes, so that check must be the click's real effect: a swallowed
click leaves debris that looks like success — a file input that attaches
with no file chooser, and a composer caption editor in a never-rendered
dialog with no toolbar.

The fakes model a feed whose first click is swallowed but leaves that debris.
The regression proofs are ``test_photo_debris_input_is_not_a_landing``,
``test_start_a_post_debris_editor_is_not_a_landing`` and
``test_pdf_goes_through_the_choose_file_chooser``: each fails when the debris
is taken for the real thing — a stray file input or an attached caption
editor counted as a landed click, and a stray input took the PDF upload.

Run: & .\\.venv\\Scripts\\python.exe -m unittest discover tests -v
"""

from __future__ import annotations

import contextlib
import unittest
from pathlib import Path
from unittest import mock

from tools.planning.linkedin import linkedin_composer as lc
from tools.planning.linkedin import schedule_linkedin_posts as sl
from tools.planning.videos import videos_linkedin as vl


class _Loc:
    """A locator whose match count follows the fake feed's state."""

    def __init__(self, feed: "_FakeFeed", kind: str) -> None:
        self._feed = feed
        self._kind = kind

    @property
    def first(self) -> "_Loc":
        return self

    def get_by_role(self, _role, name=None) -> "_Loc":
        return _Loc(self._feed, "toolbar")

    def filter(self, **_kw) -> "_Loc":
        return self

    def count(self) -> int:
        return 1 if self._feed.present(self._kind) else 0

    def wait_for(self, *, state: str, timeout: float) -> None:
        if not self.count():
            raise TimeoutError(f"{self._kind} never attached")


class _Button:
    def __init__(self, feed: "_FakeFeed") -> None:
        self._feed = feed

    @property
    def first(self) -> "_Button":
        return self

    def click(self, *, timeout: float) -> None:
        self._feed.click()


class _FakeFeed:
    """A share box whose first ``swallow`` clicks land without effect.

    A swallowed click still leaves debris: a stray file input and a composer
    editor attach, but no file chooser fires and no composer toolbar renders.
    """

    def __init__(self, swallow: int = 0, late_effect_after_wait: bool = False) -> None:
        self.swallow = swallow
        self.late_effect_after_wait = late_effect_after_wait
        self.clicks = 0
        self.debris = False
        self.effect_on = False
        self.listeners: list = []
        self.chooser = object()

    def click(self) -> None:
        self.clicks += 1
        self.debris = True
        if self.clicks > self.swallow:
            self._take_effect()

    def _take_effect(self) -> None:
        if not self.effect_on:
            self.effect_on = True
            for listener in list(self.listeners):
                listener(self.chooser)

    def present(self, kind: str) -> bool:
        if kind in ("file-input", "editor"):
            return self.debris or self.effect_on
        return self.effect_on  # toolbar, or any other real effect

    # --- the slice of Playwright's Page the drivers touch ---

    def get_by_text(self, _rx) -> _Button:
        return _Button(self)

    def locator(self, selector: str) -> _Loc:
        if 'input[type="file"]' in selector:
            return _Loc(self, "file-input")
        if "textbox" in selector:
            return _Loc(self, "editor")
        return _Loc(self, "dialog")

    def on(self, event: str, fn) -> None:
        assert event == "filechooser", event
        # Playwright stores its wrapper on the handler; a builtin method
        # (e.g. ``list.append``) raises AttributeError here, as it does live.
        setattr(fn, "_pw_impl_instance_", None)
        self.listeners.append(fn)

    def remove_listener(self, event: str, fn) -> None:
        self.listeners.remove(fn)

    @contextlib.contextmanager
    def expect_file_chooser(self, timeout: float):
        yield mock.Mock()

    def wait_for_timeout(self, _ms: float) -> None:
        # The effect of the swallowed click turning up late, during a settle.
        if self.late_effect_after_wait:
            self._take_effect()


def _no_wait():
    """Budgets at zero: one effect check per click, a re-click only via the loop."""
    stack = contextlib.ExitStack()
    stack.enter_context(mock.patch.object(lc, "FEED_ENTRY_EFFECT_TIMEOUT_MS", 0))
    return stack


class ClickFeedEntryTests(unittest.TestCase):

    def test_inert_first_click_is_retried(self):
        feed = _FakeFeed(swallow=1)
        with _no_wait():
            got = lc.click_feed_entry(feed, None, "Video", landed=lambda: feed.effect_on)
        self.assertEqual(feed.clicks, 2)
        self.assertTrue(got)

    def test_late_effect_is_not_re_clicked(self):
        """A re-click would hit the editor's modal and burn the 30 s budget."""
        feed = _FakeFeed(swallow=99, late_effect_after_wait=True)
        with _no_wait():
            lc.click_feed_entry(feed, None, "Video", landed=lambda: feed.effect_on)
        self.assertEqual(feed.clicks, 1)

    def test_never_effective_click_fails_loud(self):
        feed = _FakeFeed(swallow=10**9)
        with _no_wait(), mock.patch.object(lc, "FEED_ENTRY_CLICK_TIMEOUT_MS", 0):
            with self.assertRaisesRegex(RuntimeError, "Could not click 'Video'"):
                lc.click_feed_entry(feed, None, "Video", landed=lambda: feed.effect_on)

    def test_returns_what_landed_returned(self):
        feed = _FakeFeed()
        with _no_wait():
            got = lc.click_feed_entry(feed, None, "Photo",
                                      landed=lambda: "chooser" if feed.effect_on else None)
        self.assertEqual(got, "chooser")


class FileChooserGuardTests(unittest.TestCase):

    def test_photo_debris_input_is_not_a_landing(self):
        """Regression: a stray file input with no chooser used to pass the guard."""
        feed = _FakeFeed(swallow=1)
        with _no_wait():
            got = sl._click_add_photo(feed)
        self.assertEqual(feed.clicks, 2, "the swallowed click must be re-clicked")
        self.assertIs(got, feed.chooser)

    def test_video_re_clicks_until_the_chooser_fires(self):
        feed = _FakeFeed(swallow=1)
        with _no_wait():
            got = vl._click_video_button(feed)
        self.assertEqual(feed.clicks, 2)
        self.assertIs(got, feed.chooser)

    def test_listener_is_removed_when_done(self):
        """A lingering listener would keep intercepting every later chooser."""
        feed = _FakeFeed()
        with _no_wait():
            lc.open_feed_file_chooser(feed, None, "Photo")
        self.assertEqual(feed.listeners, [])

    def test_listener_is_removed_on_failure(self):
        feed = _FakeFeed(swallow=10**9)
        with _no_wait(), mock.patch.object(lc, "FEED_ENTRY_CLICK_TIMEOUT_MS", 0):
            with self.assertRaises(RuntimeError):
                lc.open_feed_file_chooser(feed, None, "Photo")
        self.assertEqual(feed.listeners, [])

    def test_file_goes_through_the_chooser(self):
        chooser = mock.Mock()
        sl._upload_photo(chooser, "a.png")
        vl._upload_video(chooser, "clip.mp4")
        self.assertEqual([c.args for c in chooser.set_files.call_args_list],
                         [("a.png",), ("clip.mp4",)])


class StartAPostGuardTests(unittest.TestCase):

    def test_start_a_post_debris_editor_is_not_a_landing(self):
        """Regression: an editor in a never-rendered dialog used to pass the guard."""
        feed = _FakeFeed(swallow=1)
        with _no_wait():
            sl._click_start_a_post(feed)
        self.assertEqual(feed.clicks, 2, "the swallowed click must be re-clicked")
        self.assertTrue(feed.effect_on)



class _DocDialogPage:
    """'Share a document' open, with a stray file input left on the page."""

    def __init__(self) -> None:
        self.stray = mock.Mock()
        self.stray.count.return_value = 1
        self.stray.first = self.stray
        self.chooser = mock.Mock()
        self.choose_clicks = 0

    def locator(self, selector: str):
        if 'input[type="file"]' in selector:
            return self.stray
        dialog = mock.Mock()
        button = dialog.get_by_role.return_value.first
        button.click.side_effect = lambda **_kw: setattr(self, "choose_clicks", self.choose_clicks + 1)
        return dialog

    @contextlib.contextmanager
    def expect_file_chooser(self, timeout: float):
        info = mock.Mock(value=self.chooser)
        yield info

    def wait_for_timeout(self, _ms: float) -> None:
        return None


class ShareDocumentTests(unittest.TestCase):

    def test_pdf_goes_through_the_choose_file_chooser(self):
        """Regression: a stray file input took the PDF, which then uploaded nowhere.

        The chooser gets the page-checked bytes, not the path, so the browser
        uploads exactly what was counted.
        """
        page = _DocDialogPage()
        doc = mock.Mock(pdf_path=Path("doc.pdf"), pdf_bytes=b"%PDF-1.7 checked")
        sl._share_document_choose_file(page, doc)
        self.assertEqual(page.choose_clicks, 1)
        page.chooser.set_files.assert_called_once_with(
            {"name": "doc.pdf", "mimeType": "application/pdf", "buffer": b"%PDF-1.7 checked"})
        page.stray.set_input_files.assert_not_called()


if __name__ == "__main__":
    unittest.main()

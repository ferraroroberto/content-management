"""A Twitter row that may be live is settled against X's scheduled list.

Once the final Schedule click has happened a lost composer does not mean "not
scheduled", and a row left as FAIL with its WIP tick is scheduled again by the
next run. The row is settled by reading X's scheduled list: listed at its date,
time and opening text, listed nowhere, or a list that cannot be read.

The pages are hand-written, structure-only stand-ins with invented captions.
The tests drive the real Twitter ``main()`` in headless Chrome with every request
answered from them and name resolution disabled, so nothing can reach X. Only
the composer steps are stubbed.

Run: & .\\.venv\\Scripts\\python.exe -m unittest tests.scheduling.test_twitter_scheduled_list -v
"""

from __future__ import annotations

import argparse
import html
import tempfile
import unittest
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
from urllib.parse import urlsplit

from tools.planning import _scheduler_main as sm
from tools.planning._failure import classify
from tools.planning._wip_rows import PostPayload, ScheduleRow
from tools.planning.planning_pipeline import PlatformResult
from tools.planning.twitter import schedule_twitter_posts as tw
from tools.planning.twitter import twitter_scheduled_list as scheduled
from tools.planning.twitter.twitter_session import TwitterSession

LIST_PATH = "/compose/post/unsent/scheduled"
CAPTION = "Rivers do not hurry.\nThey still arrive, said no one in particular."
SAME_OPENING_HEADER = "Will send on Thu, Dec 10, 2026 at 3:00 PM"
ROW_HEADER = "Will send on Sat, Dec 12, 2026 at 3:00 PM"
CFG = {
    "editorial_db_id": "0" * 32, "editorial_columns": {}, "feed_url": "https://x.com/home",
    "post_hour_local": 15, "post_minute_local": 0,
}


def _list_page(*entries: tuple[str, str]) -> str:
    """X's scheduled-posts dialog, over a second unrelated dialog as the live page has."""
    items = "".join(
        '<button><div data-testid="unsentTweet">'
        f"<div><svg></svg><span>{header}</span></div>"
        f'<div><div data-testid="tweetText"><span>{html.escape(text)}</span></div></div>'
        "</div></button>"
        for header, text in entries
    )
    return (
        '<!doctype html><html><body><div role="dialog"><h2>News</h2></div>'
        '<div role="dialog" aria-modal="true"><h2>Drafts</h2><div role="tablist">'
        '<a href="/compose/post/unsent/drafts" role="tab" aria-selected="false">Unsent posts</a>'
        f'<a href="{LIST_PATH}" role="tab" aria-selected="true">Scheduled</a></div>'
        f'<div style="height:300px;overflow:auto">{items}</div></div></body></html>'
    )


class _FixtureSession(TwitterSession):
    """The real navigation and sign-in check on a page served from fixtures."""

    def __init__(self, page) -> None:
        self._page = page
        self.logger = mock.Mock()

    def __enter__(self) -> "_FixtureSession":
        return self

    def __exit__(self, *_exc) -> None:
        return None

    def screenshot_failure(self, label: str) -> str:
        return f"{label}.png"


class _MayBeLiveRow(unittest.TestCase):
    """One row whose composer never clears after the final Schedule click."""

    def setUp(self) -> None:
        try:
            from playwright.sync_api import sync_playwright  # noqa: PLC0415
        except ImportError:
            self.skipTest("playwright not installed")
        pw = self.enterContext(sync_playwright())
        try:
            browser = pw.chromium.launch(
                channel="chrome", headless=True, args=["--host-resolver-rules=MAP * ~NOTFOUND"]
            )
        except Exception as exc:  # noqa: BLE001 - no Chrome installed is a skip, not a failure
            self.skipTest(f"Chrome is not available: {exc}")
        self.addCleanup(browser.close)
        self.page = browser.new_page()
        self.list_html = _list_page()
        self.page.route("**/*", self._serve)
        out = Path(self.enterContext(tempfile.TemporaryDirectory()))

        self.caption = CAPTION
        row = ScheduleRow("p1", date(2026, 12, 12), ["i"], CAPTION, None)
        # The real waits are 15 s for the list to render and 2.5 s per scroll.
        self.enterContext(mock.patch.object(scheduled, "LIST_RENDER_TIMEOUT_MS", 1500))
        self.enterContext(mock.patch.object(scheduled, "PANEL_LOAD_MS", 300))
        for name, value in {
            "parse_args": lambda: argparse.Namespace(
                live=True, dry_run=False, all_wip=True, date=None, week_start=None,
                force=False, debug=False),
            "configure_logger": mock.Mock(),
            "load_twitter_config": lambda: CFG,
            "load_notion_token": lambda: "tok",
            "fetch_wip_tw_rows": lambda *a: [row],
            "resolve_payload": lambda *a: PostPayload(image_path=out / "img.png", caption=self.caption),
            "TwitterSession": lambda _cfg: _FixtureSession(self.page),
            "results_dir": lambda _name: out,
            "return_to_home": mock.Mock(),
            "dismiss_blocking_modals": mock.Mock(),
            "cancel_composer": mock.Mock(),
            "click_compose_area": mock.Mock(),
            "type_caption": mock.Mock(),
            "upload_image": mock.Mock(),
            "click_schedule_toolbar": mock.Mock(),
            "set_schedule_modal": mock.Mock(),
            "click_confirm_in_modal": mock.Mock(),
            "click_final_schedule_action": mock.Mock(),
            "wait_composer_clears": mock.Mock(return_value=False),
        }.items():
            self.enterContext(mock.patch.object(tw, name, value))
        self.enterContext(mock.patch.object(sm, "notion_or_none", return_value=SimpleNamespace()))
        self.set_field = self.enterContext(mock.patch.object(sm, "set_field"))

    def _serve(self, route) -> None:
        if urlsplit(route.request.url).path == LIST_PATH:
            route.fulfill(status=200, content_type="text/html; charset=utf-8", body=self.list_html)
        else:
            route.fulfill(status=200, content_type="text/html", body="<!doctype html><body></body>")

    def run_row(self) -> tuple[int, dict]:
        code, results = tw.main()
        self.assertEqual(len(results), 1)
        return code, results[0]


class ListedPostTests(_MayBeLiveRow):
    def test_a_post_listed_at_the_row_date_and_time_is_live_and_unticked(self) -> None:
        self.list_html = _list_page((SAME_OPENING_HEADER, CAPTION), (ROW_HEADER, CAPTION))
        code, result = self.run_row()
        self.assertEqual((code, str(result["status"])), (0, "LIVE"))
        self.assertIn("scheduled list", result["detail"])
        self.set_field.assert_called_once()
        self.assertEqual(self.set_field.call_args.args[1:4], ("p1", "wip_checkbox", False))

    def test_a_row_mounted_only_on_scroll_is_still_found(self) -> None:
        filler = [("Will send on Wed, Dec 9, 2026 at 3:00 PM", f"Filler {n}") for n in range(6)]
        late = _list_page((ROW_HEADER, CAPTION)).split("overflow:auto\">")[1].split("</div></div></body>")[0]
        self.list_html = _list_page(*filler) + (
            "<script>const box = document.querySelector('[style]'); let done = false;"
            "box.addEventListener('scroll', () => { if (done) return; done = true;"
            f"box.insertAdjacentHTML('beforeend', {late!r}); }});</script>"
        )
        self.assertEqual(str(self.run_row()[1]["status"]), "LIVE")

    def test_emoji_and_curly_quotes_match_what_x_draws(self) -> None:
        self.caption = "Don\u2019t rush \U0001F331 the river said, twice over."
        page = _list_page((ROW_HEADER, "Don't rush EMOJI the river said, twice over."))
        self.list_html = page.replace("EMOJI", '<img alt="\U0001F331">')
        self.assertEqual(str(self.run_row()[1]["status"]), "LIVE")


class AbsentPostTests(_MayBeLiveRow):
    def _assert_plain_fail(self) -> None:
        code, result = self.run_row()
        self.assertEqual((code, str(result["status"])), (11, "FAIL"))
        self.assertIn("not in X's scheduled list", result["detail"])
        self.set_field.assert_not_called()

    def test_a_post_the_list_does_not_hold_stays_fail_and_ticked(self) -> None:
        self.list_html = _list_page((ROW_HEADER, "Another post altogether."))
        self._assert_plain_fail()

    def test_the_same_text_on_another_day_does_not_match(self) -> None:
        self.list_html = _list_page((SAME_OPENING_HEADER, CAPTION))
        self._assert_plain_fail()

    def test_the_same_text_at_another_time_does_not_match(self) -> None:
        self.list_html = _list_page(("Will send on Sat, Dec 12, 2026 at 7:00 PM", CAPTION))
        self._assert_plain_fail()


class UnreadableListTests(_MayBeLiveRow):
    def _assert_unconfirmed(self) -> None:
        code, result = self.run_row()
        self.assertEqual((code, str(result["status"])), (11, "UNCONFIRMED"))
        self.assertTrue(result["detail"].startswith("POST MAY BE LIVE, WIP-TW stays ticked"))
        self.assertIn("check on X before the next run", result["detail"])
        self.set_field.assert_not_called()
        counts = PlatformResult(name="Twitter", rows=[result]).status_counts
        self.assertEqual((counts["UNCONFIRMED"], counts["LIVE"], counts["FAIL"]), (1, 0, 0))
        # A timeout in the detail must not make the row heal-eligible.
        self.assertEqual(classify(result["status"], result["detail"]), "other")

    def test_a_login_wall(self) -> None:
        self.list_html = (
            "<!doctype html><body><script>history.replaceState(null, '', '/i/flow/login')</script></body>"
        )
        self._assert_unconfirmed()

    def test_a_dialog_that_never_renders(self) -> None:
        self.list_html = "<!doctype html><body><p>Something went wrong.</p></body>"
        self._assert_unconfirmed()

    def test_a_list_with_no_entry(self) -> None:
        self.list_html = _list_page()
        self._assert_unconfirmed()

    def test_a_date_header_the_driver_does_not_understand(self) -> None:
        self.list_html = _list_page(("Se enviar\u00e1 el 12 dic 2026 a las 15:00", CAPTION))
        self._assert_unconfirmed()


if __name__ == "__main__":
    unittest.main()

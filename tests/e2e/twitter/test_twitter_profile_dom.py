"""``fetch_profile`` and ``fetch_posts`` read X's markup that carries no ``data-testid``.

X dropped the ``data-testid`` hooks from its profile page, so every scraped post
read 0 likes, 0 comments and 0 reposts, and the follower tooltip lost its role,
leaving only the rounded link text.

The fixtures below are structure-only copies of the current markup with invented
ids, handle, text and counts. The tests drive the real scraper against them in
headless Chrome, so a selector that does not match fails here as in production.

Run: & .\\.venv\\Scripts\\python.exe -m unittest tests.e2e.twitter.test_twitter_profile_dom -v
"""

from __future__ import annotations

import unittest
from unittest import mock

from tools.planning.twitter.twitter_session import TwitterSession
from tools.reporting.scrape_client import twitter as tw
from tools.reporting.scrape_client.base import ScrapeError

HANDLE = "someone"
ID_BUSY = "2000000000000000001"
ID_QUIET = "2000000000000000002"
ID_SINGLE = "2000000000000000003"
ID_FOREIGN = "2000000000000000004"
ID_UNREADABLE = "2000000000000000005"


def _article(status_id: str, *, labels: tuple[str, ...], author: str = "Someone", media: str = "") -> str:
    buttons = "".join(f'<button type="button" aria-label="{label}"></button>' for label in labels)
    return f"""
    <article>
      <a href="/{author}/status/{status_id}">Jan 1</a>
      <button type="button" aria-label="More"></button>
      <div>A post with 7 Likes. in its text.</div>
      {media}
      <div role="group" aria-label="3 reposts, 99 likes, 1 bookmarks, 999 views">
        {buttons}
        <a href="/{author}/status/{status_id}/analytics" aria-label="999 views. View post analytics">999</a>
        <button type="button" aria-label="Bookmark"></button>
      </div>
    </article>"""


BUSY = _article(
    ID_BUSY,
    labels=("12 Replies. Reply", "3 reposts. Reposted", "1,204 Likes. Liked"),
    media="<video></video>",
)
QUIET = _article(ID_QUIET, labels=("0 Replies. Reply", "0 reposts. Repost", "0 Likes. Like"))
SINGLE = _article(ID_SINGLE, labels=("1 Reply. Reply", "1 repost. Repost", "1 Like. Like"))
FOREIGN = _article(ID_FOREIGN, labels=("5 Replies. Reply", "5 reposts. Repost", "5 Likes. Like"), author="other")
# Reply and repost are readable; the like label is in a shape the scraper does not know.
UNREADABLE = _article(ID_UNREADABLE, labels=("2 Replies. Reply", "2 reposts. Repost", "1.2K Likes. Like"))

# Followers link with its hover tooltip, rendered in a portal that has no role.
FOLLOWERS_LINK = f"""
<div data-base-ui-portal=""><div role="presentation">Unrelated menu</div></div>
<a href="/Someone/verified_followers" id="followers"><div><span>17.4K</span> <span>Followers</span></div></a>
"""
TOOLTIP_ON_HOVER = """
<script>
document.getElementById('followers').addEventListener('mouseenter', () => {
  const portal = document.createElement('div');
  portal.setAttribute('data-base-ui-portal', '');
  portal.innerHTML = '<div role="presentation"><div data-open="">17,382</div></div>';
  document.body.appendChild(portal);
});
</script>
"""


def _page_html(body: str) -> str:
    return f"<!doctype html><html><body><main>{body}</main></body></html>"


def _session_factory(page):
    class _FakeSession(TwitterSession):
        def __init__(self, _cfg: dict) -> None:
            self._page = page
            self.logger = mock.Mock()

        def __enter__(self) -> "_FakeSession":
            return self

        def __exit__(self, *_exc) -> None:
            return None

        def goto_with_login_check(self, _url: str, **_kwargs) -> None:
            return None

        def screenshot_failure(self, _label: str) -> None:
            return None

    return _FakeSession


class TwitterProfileDomTest(unittest.TestCase):
    def setUp(self) -> None:
        try:
            from playwright.sync_api import sync_playwright  # noqa: PLC0415
        except ImportError:
            self.skipTest("playwright not installed")
        pw = self.enterContext(sync_playwright())
        try:
            browser = pw.chromium.launch(channel="chrome", headless=True)
        except Exception as exc:  # noqa: BLE001 - no Chrome installed is a skip, not a failure
            self.skipTest(f"Chrome is not available: {exc}")
        self.addCleanup(browser.close)
        self.page = browser.new_page()
        self.enterContext(mock.patch.object(tw, "SCROLLS", 0))
        self.enterContext(mock.patch.object(tw, "TOOLTIP_WAIT_MS", 1000, create=True))

    def _fetch(self, fetch, body: str):
        self.page.set_content(_page_html(body))
        with mock.patch.object(tw, "TwitterSession", _session_factory(self.page)), \
                mock.patch.object(tw, "load_twitter_config", return_value={}), \
                mock.patch.object(tw, "_get_handle", return_value=HANDLE):
            return fetch("2030-01-01")

    def _posts(self, body: str) -> dict:
        records = self._fetch(tw.fetch_posts, body)["posts"]
        return {r["post_id"].rsplit("/", 1)[-1]: r for r in records}

    @staticmethod
    def _counts(record: dict) -> tuple[int, int, int]:
        return record["num_likes"], record["num_comments"], record["num_reshares"]

    def test_counts_are_read_from_the_button_labels(self) -> None:
        posts = self._posts(BUSY + SINGLE + FOREIGN)

        self.assertEqual(set(posts), {ID_BUSY, ID_SINGLE})
        self.assertEqual(self._counts(posts[ID_BUSY]), (1204, 12, 3))
        self.assertEqual(self._counts(posts[ID_SINGLE]), (1, 1, 1))
        self.assertEqual((posts[ID_BUSY]["is_video"], posts[ID_SINGLE]["is_video"]), (1, 0))

    def test_a_labelled_zero_is_a_real_zero(self) -> None:
        self.assertEqual(self._counts(self._posts(QUIET)[ID_QUIET]), (0, 0, 0))

    def test_a_post_with_one_unreadable_count_is_skipped_not_saved_as_zero(self) -> None:
        self.assertEqual(set(self._posts(UNREADABLE + SINGLE)), {ID_SINGLE})

    def test_no_readable_post_fails_the_scrape(self) -> None:
        with self.assertRaises(ScrapeError) as ctx:
            self._posts(UNREADABLE)
        self.assertIn("no post had a readable", str(ctx.exception))

    def test_follower_count_is_the_exact_tooltip_value(self) -> None:
        result = self._fetch(tw.fetch_profile, FOLLOWERS_LINK + TOOLTIP_ON_HOVER)
        self.assertEqual(result, {"num_followers": 17382})

    def test_without_a_tooltip_the_rounded_link_text_is_used_with_a_warning(self) -> None:
        with self.assertLogs(tw.logger, level="WARNING"):
            result = self._fetch(tw.fetch_profile, FOLLOWERS_LINK)
        self.assertEqual(result, {"num_followers": 17400})


if __name__ == "__main__":
    unittest.main()

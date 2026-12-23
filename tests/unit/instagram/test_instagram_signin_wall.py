"""A session held at a ``/challenge/`` page reports "sign-in needed", not a missing element.

Meta can serve an account security step in place of the profile or a permalink.
Nothing on it holds a grid or a post date, so without a sign-in check the scrape
reads as selector drift.

The pages below are hand-written, structure-only stand-ins with invented names.
The tests drive the real scraper in headless Chrome with every request answered
from them and name resolution disabled, so nothing can reach the live site.

Run: & .\\.venv\\Scripts\\python.exe -m unittest tests.unit.instagram.test_instagram_signin_wall -v
"""

from __future__ import annotations

import functools
import unittest
from unittest import mock
from urllib.parse import urlsplit

from tools.planning.instagram.instagram_session import InstagramSession
from tools.reporting.scrape_client import instagram as ig
from tools.reporting.scrape_client.base import ScrapeError

HANDLE = "someone"
SITE = "https://www.instagram.com"
PROFILE_PATH = f"/{HANDLE}/"
POST_PATHS = (f"/{HANDLE}/p/AAA111/", f"/{HANDLE}/reel/BBB222/", f"/{HANDLE}/p/CCC333/")

_WALL_BODY = '<div role="dialog"><h2>Security check</h2><button>Get started</button></div>'
# The URL is already the challenge one when the page finishes loading.
WALL_AT_LOAD = f"<!doctype html><html><body>{_WALL_BODY}<script>history.replaceState(null, '', '/challenge/check/');</script></body></html>"
# The redirect lands after ``domcontentloaded``, past the check made on navigation.
WALL_LATE = f"""<!doctype html><html><body><script>setTimeout(() => {{
  history.replaceState(null, '', '/challenge/check/');
  document.body.innerHTML = '{_WALL_BODY}';
}}, 300);</script></body></html>"""

PROFILE = f"""<!doctype html><html><body>
<header><a href="/{HANDLE}/followers/"><span title="1,234">1.2K</span> followers</a></header>
<main>{"".join(f'<a href="{path}">12 3</a>' for path in POST_PATHS)}</main></body></html>"""

DATED_POST = '<!doctype html><html><body><article><time datetime="2026-12-02T10:00:00.000Z">1d</time></article></body></html>'
UNDATED_POST = "<!doctype html><html><body><article><p>A post.</p></article></body></html>"
EMPTY_PROFILE = "<!doctype html><html><body><main><h2>No posts yet</h2></main></body></html>"


def _session_factory(page):
    class _FixtureSession(InstagramSession):
        """The real navigation and sign-in checks on a page served from fixtures."""

        def __init__(self, _cfg: dict) -> None:
            self._page = page
            self.logger = mock.Mock()

        def __enter__(self) -> "_FixtureSession":
            return self

        def __exit__(self, *_exc) -> None:
            return None

        def screenshot_failure(self, _label: str) -> None:
            return None

    return _FixtureSession


class _BrowserCase(unittest.TestCase):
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
        self.pages: dict[str, str] = {}
        self.requested: list[str] = []
        self.page.route("**/*", self._serve)
        # Keep the failure paths quick: the real waits are 20 s and 8 s.
        self.enterContext(mock.patch.object(ig, "SCROLLS", 0))
        self.enterContext(mock.patch.object(ig, "PAGE_WAIT_MS", 1500, create=True))
        self.enterContext(mock.patch.object(
            ig, "_scrape_permalink", functools.partial(ig._scrape_permalink, timeout_ms=800)
        ))
        self.logger = self.enterContext(mock.patch.object(ig, "logger"))

    def _serve(self, route) -> None:
        path = urlsplit(route.request.url).path
        body = self.pages.get(path)
        if body is None:
            route.fulfill(status=404, body="")
            return
        self.requested.append(path)
        route.fulfill(status=200, content_type="text/html", body=body)

    def _run(self, fetch):
        with mock.patch.object(ig, "InstagramSession", _session_factory(self.page)), \
                mock.patch.object(ig, "load_instagram_config", return_value={}), \
                mock.patch.object(ig, "_get_handle", return_value=HANDLE):
            return fetch("2026-12-03")

    def _failure(self, fetch) -> str:
        with self.assertRaises(ScrapeError) as ctx:
            self._run(fetch)
        return str(ctx.exception)


class SignInWallTest(_BrowserCase):
    def test_wall_on_navigation_is_sign_in_needed(self) -> None:
        self.pages[PROFILE_PATH] = WALL_AT_LOAD
        for fetch in (ig.fetch_posts, ig.fetch_profile):
            with self.subTest(fetch=fetch.__name__):
                message = self._failure(fetch)
                self.assertIn("sign-in needed", message)
                self.assertIn("bootstrap_session", message)

    def test_late_wall_on_the_profile_is_sign_in_needed(self) -> None:
        self.pages[PROFILE_PATH] = WALL_LATE
        for fetch in (ig.fetch_posts, ig.fetch_profile):
            with self.subTest(fetch=fetch.__name__):
                message = self._failure(fetch)
                self.assertIn("sign-in needed", message)
                self.assertNotIn("never appeared", message)
                self.assertNotIn("No tiles", message)

    def test_wall_on_a_permalink_stops_the_walk_as_sign_in_needed(self) -> None:
        self.pages[PROFILE_PATH] = PROFILE
        self.pages.update({path: WALL_LATE for path in POST_PATHS})
        self.assertIn("sign-in needed", self._failure(ig.fetch_posts))
        self.assertEqual(
            set(self.requested) - {PROFILE_PATH}, {POST_PATHS[0]},
            "the remaining permalinks would only meet the same wall",
        )

    def test_a_page_with_no_grid_keeps_its_own_message(self) -> None:
        self.pages[PROFILE_PATH] = EMPTY_PROFILE
        message = self._failure(ig.fetch_posts)
        self.assertIn("No tiles appeared", message)
        self.assertNotIn("sign-in needed", message)

    def test_a_challenge_query_marker_on_a_normal_page_is_not_a_wall(self) -> None:
        self.pages[PROFILE_PATH] = PROFILE
        session = _session_factory(self.page)({})
        session.goto_with_login_check(f"{SITE}{PROFILE_PATH}?next=/challenge/&__coig_challenge_redirected=1")


class UndatedPermalinksTest(_BrowserCase):
    def _error_lines(self) -> list[str]:
        return [call.args[0] for call in self.logger.error.call_args_list]

    def test_every_permalink_undated_is_logged_as_its_own_error(self) -> None:
        self.pages[PROFILE_PATH] = PROFILE
        self.pages.update({path: UNDATED_POST for path in POST_PATHS})
        posts = self._run(ig.fetch_posts)["posts"]
        self.assertEqual([p["posted_at"] for p in posts], [None] * len(POST_PATHS))
        (line,) = self._error_lines()
        self.assertIn("no post date on any", line)

    def test_one_undated_newest_post_is_not_reported_as_all_of_them(self) -> None:
        self.pages[PROFILE_PATH] = PROFILE
        self.pages.update({path: DATED_POST for path in POST_PATHS})
        self.pages[POST_PATHS[0]] = UNDATED_POST
        self._run(ig.fetch_posts)
        (line,) = self._error_lines()
        self.assertIn("newest post", line)
        self.assertNotIn("no post date on any", line)


if __name__ == "__main__":
    unittest.main()

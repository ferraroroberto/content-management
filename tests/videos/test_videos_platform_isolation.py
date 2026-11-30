"""One video platform's crash must not take the other platforms down with it.

The real ``main`` and the real ``_run_driver`` dispatch run here; only the four
drivers' ``run`` functions are fakes, so no browser opens and nothing is posted.

Run: & .\\.venv\\Scripts\\python.exe -m unittest discover tests -v
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from tools.planning import _session_base  # noqa: E402
from tools.planning._failure import classify  # noqa: E402
from tools.planning.videos import schedule_videos_posts as svp  # noqa: E402
from tools.planning.videos import (  # noqa: E402
    videos_instagram,
    videos_linkedin,
    videos_threads,
    videos_twitter,
)
from tools.planning.videos.videos_ledger import TagAlongLedger  # noqa: E402

_DRIVERS = {
    "li": videos_linkedin,
    "ig": videos_instagram,
    "tw": videos_twitter,
    "th": videos_threads,
}


class PlatformIsolationTests(unittest.TestCase):

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ledger = TagAlongLedger(Path(tmp.name) / "tag_along_scheduled.json")
        self.calls: list[str] = []
        self.rows = [
            svp._RowState(
                page_id=f"page-{day}", day=date(2030, 1, day), payload=None,
                link_status={p: None for p in ("li", "ig", "tw", "th", "sb")},
                in_scope={p: True for p in svp.PLATFORMS_SCHEDULED},
            )
            for day in (1, 8)
        ]

    def _fake_run(self, platform: str, crash: Exception | None):
        def run(eligible, cfg, *, dry_run):
            self.calls.append(platform)
            if crash is not None:
                raise crash
            return [{"day": r.day_title, "status": "LIVE", "detail": "ok"} for r in eligible]
        return run

    def _main(self, crashes: dict[str, Exception]):
        args = SimpleNamespace(debug=False, force=False, skip_li=False,
                               skip_ig=False, skip_tw=False, skip_th=False)
        scope = SimpleNamespace(dry_run=False, target_days=None)
        cfg = {"editorial_db_id": "0" * 32, "editorial_columns": {}, "clip_columns": {}}
        patches = [
            mock.patch.object(svp, "parse_args", return_value=args),
            mock.patch.object(svp, "_configure_loggers"),
            mock.patch.object(svp, "load_videos_config", return_value=cfg),
            mock.patch.object(svp, "resolve_scope", return_value=scope),
            mock.patch.object(svp, "load_notion_token", return_value="token"),
            mock.patch.object(svp, "notion_or_none", return_value=mock.MagicMock()),
            mock.patch.object(svp, "fetch_wip_video_rows", return_value=self.rows),
            mock.patch.object(svp, "TagAlongLedger", return_value=self.ledger),
            mock.patch.object(svp, "set_field"),
        ]
        patches += [
            mock.patch.object(module, "run", self._fake_run(p, crashes.get(p)))
            for p, module in _DRIVERS.items()
        ]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)
        return svp.main()

    def test_a_crashed_platform_does_not_skip_the_ones_after_it(self):
        # NameError: outside everything a driver's own row loop catches.
        with self.assertLogs("videos_schedule", level="ERROR") as logs:
            code, summary = self._main({"ig": NameError("name 'WAIT_MS' is not defined")})

        self.assertEqual(self.calls, ["li", "ig", "tw", "th"])
        self.assertEqual(code, 11)
        self.assertEqual([r["day"] for r in summary], ["20300101", "20300108"])
        for entry in summary:
            self.assertEqual(entry["status"], "PARTIAL")
            self.assertIn("LI:LIVE, IG:FAIL, TW:LIVE, TH:LIVE", entry["detail"])
            self.assertIn("IG driver crashed", entry["detail"])
            self.assertIn("NameError: name 'WAIT_MS' is not defined", entry["detail"])
            self.assertIn("not confirmed", entry["detail"])
        self.assertTrue(
            any("Traceback" in line and "20300101, 20300108" in line for line in logs.output),
            logs.output,
        )

    def test_the_platforms_that_ran_are_still_marked_scheduled(self):
        """Without this a re-run would post them a second time."""
        with self.assertLogs("videos_schedule", level="ERROR"):
            self._main({"ig": RuntimeError("boom")})

        for row in self.rows:
            self.assertTrue(row.link_status["tw"])
            self.assertTrue(self.ledger.is_scheduled("th", row.day_title))
            self.assertIsNone(row.link_status["ig"])

    def test_every_platform_crashing_still_reaches_the_summary(self):
        crashes = {p: ValueError(f"{p} broke\nsecond line") for p in svp.PLATFORMS_SCHEDULED}
        with self.assertLogs("videos_schedule", level="ERROR"):
            code, summary = self._main(crashes)

        self.assertEqual(self.calls, ["li", "ig", "tw", "th"])
        self.assertEqual(code, 11)
        self.assertEqual({r["status"] for r in summary}, {"FAIL"})
        self.assertNotIn("second line", summary[0]["detail"])

    def test_the_failure_class_comes_from_the_error_not_the_wrapper_text(self):
        """/schedule-autoheal edits selectors only for ``ui-drift`` rows."""
        for error, expected in (("boom", "other"), ("strict mode violation", "ui-drift")):
            with self.subTest(error=error):
                self.setUp()
                with self.assertLogs("videos_schedule", level="ERROR"):
                    _, summary = self._main({"tw": Exception(error)})
                self.assertEqual(classify(summary[0]["status"], summary[0]["detail"]), expected)


class FailedSessionStartTests(unittest.TestCase):

    def test_a_browser_that_never_launches_leaves_no_playwright_running(self):
        """A Playwright left running would fail the next platform's ``start()``."""
        playwright = mock.MagicMock()
        session = _session_base.PlatformSession.__new__(_session_base.PlatformSession)
        session.user_data_dir = Path("unused")
        session.headless = False
        session.platform_name = "twitter"
        session.session_display = None
        session.logger = mock.MagicMock()
        session._playwright = session._context = session._page = None
        with mock.patch.object(_session_base, "_user_data_dir_initialized", return_value=True), \
                mock.patch.object(_session_base, "sync_playwright") as sync_playwright, \
                mock.patch.object(_session_base, "launch_persistent_context_with_lock_wait",
                                  side_effect=RuntimeError("profile locked")):
            sync_playwright.return_value.start.return_value = playwright
            with self.assertRaisesRegex(RuntimeError, "profile locked"):
                session.__enter__()

        playwright.stop.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()

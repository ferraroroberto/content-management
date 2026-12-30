"""A platform whose scraped posts all lack a date fails the run under its own heading.

Posts-coverage matches posts by date, so a scrape that reads no date at all would
otherwise be reported as one planned post that is missing. The raw files are
synthetic and no network is touched.

Run: & .\\.venv\\Scripts\\python.exe -m unittest tests.unit.reporting.test_undated_posts -v
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from tools.reporting import reporting_pipeline as rp

from .test_coverage_rule import _FakeConnection, row_missing_only

DATE = "2026-11-10"
CONFIG = {"instagram_posts": {"api_url": "x"}, "twitter_posts": {"api_url": "x"}}
HEADING = "No post date on any scraped post (platform):"


def _post(posted_at: str | None) -> dict:
    return {"post_id": "p", "posted_at": posted_at, "is_video": 0, "num_likes": 3, "num_comments": 1}


class _RawFileCase(unittest.TestCase):
    def setUp(self) -> None:
        rp.logger = MagicMock()
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.files: dict[str, Path] = {}
        self.write("instagram", [_post(None), _post(None)])
        self.write("twitter", [_post(None), _post(DATE)])
        self.enterContext(patch.object(rp, "check_file_exists_for_date", self._exists))

    def write(self, platform: str, posts: list[dict]) -> None:
        path = self.tmp / f"{platform}_posts_{DATE}.json"
        path.write_text(json.dumps({"date": DATE, "data": {"posts": posts}}), encoding="utf-8")
        self.files[f"{platform}_posts"] = path

    def _exists(self, platform_key: str, _config: dict, _date: str) -> tuple[bool, str]:
        path = self.files.get(platform_key)
        return (path is not None, str(path))

    def check(self) -> "rp.PipelineFailures":
        failures = rp.PipelineFailures()
        rp.check_undated_posts(CONFIG, DATE, failures)
        return failures


class UndatedPostsTest(_RawFileCase):
    def test_only_the_wholly_undated_platform_is_recorded_under_its_heading(self) -> None:
        failures = self.check()

        self.assertEqual(failures.undated_platforms, ["instagram (no date on any of 2 scraped posts)"])
        self.assertTrue(failures.any())
        message = rp._build_alert_message(failures, DATE)
        self.assertIn(f"{HEADING}\n• instagram", message)

    def test_records_without_a_posted_at_key_are_not_judged(self) -> None:
        self.write("instagram", [{"post_id": "p", "taken_at": 1}])

        self.assertEqual(self.check().undated_platforms, [])

    def test_an_unreadable_raw_file_is_not_confirmed(self) -> None:
        self.files["instagram_posts"].write_text("{not json", encoding="utf-8")

        failures = self.check()

        self.assertEqual(failures.undated_platforms, [])
        (entry,) = failures.unverified
        self.assertIn("instagram_posts", entry)

    def test_coverage_does_not_report_an_undated_platform_as_a_missing_post(self) -> None:
        failures = self.check()
        connection = _FakeConnection(*row_missing_only("instagram"))
        with patch("tools.reporting.process.supabase_uploader.get_db_connection", return_value=connection), \
                patch.object(rp, "_planned_post", return_value=True) as planned:
            rp.check_posts_coverage(DATE, failures)

        planned.assert_not_called()
        self.assertEqual(failures.missing_post_metrics, [])
        self.assertFalse(any("all 5 platforms" in str(c) for c in rp.logger.info.call_args_list))

    def test_the_run_exits_non_zero_naming_the_platform(self) -> None:
        argv = ["reporting_pipeline", "-p", "-a", "-c", "-n", "-b", "--date", DATE]
        with patch.object(sys, "argv", argv), \
                patch.object(rp, "_load_config", return_value=CONFIG), \
                patch.object(rp, "run_social_api_client", MagicMock(return_value=None)), \
                patch.object(rp, "configure_logger"), \
                patch.object(rp, "configure_social_logger"), \
                patch.object(rp, "check_endpoint_coverage"), \
                patch.object(rp, "check_planning_run"), \
                patch.object(rp, "check_policy_drift_coverage"), \
                patch.object(rp, "send_failure_alert") as alert, \
                self.assertRaises(SystemExit) as ctx:
            rp.main()

        self.assertEqual(ctx.exception.code, 1)
        self.assertEqual(len(alert.call_args.args[0].undated_platforms), 1)


if __name__ == "__main__":
    unittest.main()

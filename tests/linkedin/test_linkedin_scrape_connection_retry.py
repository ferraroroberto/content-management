"""A short DNS blip must not fail the whole LinkedIn comment scrape.

The scheduled run died on its first remote query with ``httpx.ConnectError``
(``getaddrinfo failed``) and stayed dead until the next schedule. Every remote
service here is faked: nothing touches the network, Notion or the database.

Run: & .\\.venv\\Scripts\\python.exe -m pytest tests/linkedin/test_linkedin_scrape_connection_retry.py -q
"""

from __future__ import annotations

import socket
import unittest
from unittest import mock

import httpx

import tools.engagement.linkedin.scrape_comments as scrape_comments
from tools.engagement.linkedin.connection_retry import (
    ConnectionRetryExhausted,
    call_with_connection_retry,
)

DNS_ERROR = httpx.ConnectError("[Errno 11001] getaddrinfo failed")
LI_CFG = {
    "editorial_db_id": "db",
    "editorial_columns": {"post_url": "link LI", "date": "Date", "title_day": "Day"},
}
ROW = {
    "properties": {
        "link LI": {"rich_text": [{"plain_text": "https://example.test/post/1"}]},
        "Date": {"date": {"start": "2026-12-17"}},
    }
}


def fetch_posts(side_effects: list, sleeps: list) -> list[dict]:
    """Run ``fetch_recent_li_posts`` with a faked Notion query that raises or returns per call."""
    query = mock.MagicMock(side_effect=side_effects)
    with mock.patch.object(scrape_comments, "load_linkedin_config", return_value=LI_CFG), \
            mock.patch.object(scrape_comments, "load_config", return_value={"notion": {"api_token": "x"}}), \
            mock.patch.object(scrape_comments, "init_notion_client", return_value=mock.MagicMock()), \
            mock.patch.object(scrape_comments, "query_rows_by_filter", query), \
            mock.patch.object(scrape_comments, "get_field", side_effect=lambda row, role, cols: (
                "https://example.test/post/1" if role == "post_url" else "")), \
            mock.patch("tools.engagement.linkedin.connection_retry.time.sleep", sleeps.append):
        return scrape_comments.fetch_recent_li_posts(1)


class FirstQueryRetryTests(unittest.TestCase):
    def test_run_continues_after_one_or_two_blips(self) -> None:
        for blips in (1, 2):
            sleeps: list = []
            posts = fetch_posts([DNS_ERROR] * blips + [[ROW]], sleeps)
            self.assertEqual(len(posts), 1)
            self.assertEqual(len(sleeps), blips)

    def test_every_attempt_failing_raises_the_distinct_message(self) -> None:
        sleeps: list = []
        with self.assertRaises(ConnectionRetryExhausted) as ctx:
            fetch_posts([DNS_ERROR] * 3, sleeps)
        self.assertIn("name resolution failed after 3 attempts", str(ctx.exception))
        self.assertEqual(sleeps, [5.0, 15.0])

    def test_http_errors_are_not_retried(self) -> None:
        sleeps: list = []
        err = httpx.HTTPStatusError("503", request=mock.MagicMock(), response=mock.MagicMock())
        with self.assertRaises(httpx.HTTPStatusError):
            fetch_posts([err], sleeps)
        self.assertEqual(sleeps, [])


class PersistRetryTests(unittest.TestCase):
    def test_a_blip_during_the_upsert_does_not_lose_the_scrape(self) -> None:
        upsert = mock.MagicMock(side_effect=[DNS_ERROR, None])
        with mock.patch.object(scrape_comments, "migrate_fallback_ids_to_urn"), \
                mock.patch.object(scrape_comments, "upsert_commenters"), \
                mock.patch.object(scrape_comments, "upsert_comments", upsert), \
                mock.patch.object(scrape_comments, "mark_replied_as_ignored", return_value=0), \
                mock.patch("tools.engagement.classify.rules.classify_pending", return_value={}), \
                mock.patch("tools.engagement.linkedin.connection_retry.time.sleep"):
            written = scrape_comments._persist([{"comment_id": "c1"}], {})
        self.assertEqual(written, [{"comment_id": "c1"}])
        self.assertEqual(upsert.call_count, 2)


class HelperTests(unittest.TestCase):
    def test_each_retry_logs_one_info_line_naming_attempt_and_wait(self) -> None:
        fn = mock.MagicMock(side_effect=[DNS_ERROR, DNS_ERROR, "ok"])
        with self.assertLogs("engagement.linkedin.scrape", level="INFO") as logs:
            self.assertEqual(call_with_connection_retry(fn, label="probe", sleep=lambda _s: None), "ok")
        self.assertEqual(len(logs.records), 2)
        self.assertIn("attempt 1/3", logs.output[0])
        self.assertIn("retrying in 5s", logs.output[0])
        self.assertIn("attempt 2/3", logs.output[1])
        self.assertIn("retrying in 15s", logs.output[1])

    def test_a_non_dns_connect_failure_gets_its_own_message(self) -> None:
        fn = mock.MagicMock(side_effect=httpx.ConnectError("connection refused"))
        with self.assertRaises(ConnectionRetryExhausted) as ctx:
            call_with_connection_retry(fn, label="probe", sleep=lambda _s: None)
        self.assertIn("connection failed after 3 attempts", str(ctx.exception))
        self.assertNotIn("name resolution", str(ctx.exception))

    def test_a_gaierror_cause_counts_as_name_resolution(self) -> None:
        err = httpx.ConnectError("all connection attempts failed")
        err.__cause__ = socket.gaierror(11001, "getaddrinfo failed")
        fn = mock.MagicMock(side_effect=err)
        with self.assertRaises(ConnectionRetryExhausted) as ctx:
            call_with_connection_retry(fn, label="probe", sleep=lambda _s: None)
        self.assertIn("name resolution failed", str(ctx.exception))

    def test_a_timeout_after_connecting_is_not_retried(self) -> None:
        fn = mock.MagicMock(side_effect=httpx.ReadTimeout("slow"))
        with self.assertRaises(httpx.ReadTimeout):
            call_with_connection_retry(fn, label="probe", sleep=lambda _s: None)
        fn.assert_called_once()


if __name__ == "__main__":
    unittest.main()

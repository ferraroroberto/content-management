"""Every hub request names its caller, and a model the hub does not list is skipped.

Runs the real clients against a local stand-in hub and reads the headers it received.
"""

from __future__ import annotations

import json
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Tuple
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from common import hub_client  # noqa: E402
from src.safe_outbound import OutboundRefused  # noqa: E402
from tools.engagement.classify import llm_fallback  # noqa: E402
from tools.newsletter import llm  # noqa: E402


class RecordingHub:
    """Lists ``models`` and answers every generation; ``seen`` is ``(method, path, X-Client-Id)``."""

    def __init__(self, models: List[str], *, list_status: int = 200) -> None:
        self.seen: List[Tuple[str, str, str]] = []
        hub = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_a: Any) -> None:
                pass

            def _send(self, status: int, body: Dict[str, Any]) -> None:
                hub.seen.append((self.command, self.path, self.headers.get("X-Client-Id", "")))
                raw = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self) -> None:  # noqa: N802
                self._send(list_status, {"data": [{"id": m} for m in models]})

            def do_POST(self) -> None:  # noqa: N802
                self.rfile.read(int(self.headers["content-length"]))
                self._send(200, {"id": "msg_1", "type": "message", "role": "assistant", "model": "m",
                                 "content": [{"type": "text", "text": "ok"}], "stop_reason": "end_turn",
                                 "stop_sequence": None, "usage": {"input_tokens": 1, "output_tokens": 1}})

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self._server.server_address[1]}"
        threading.Thread(target=self._server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()


class HubClientTests(unittest.TestCase):
    def setUp(self) -> None:
        # a new hub can reuse a freed port, so no answer may survive from the previous test
        hub_client._listed.cache_clear()

    def _hub(self, models: List[str], **kwargs: Any) -> RecordingHub:
        hub = RecordingHub(models, **kwargs)
        self.addCleanup(hub.close)
        return hub

    def test_the_model_list_and_the_generation_both_name_the_caller(self) -> None:
        hub = self._hub(["claude_haiku"])
        llm.call(base_url=hub.url, model="claude_haiku", prompt="hi", feature="probe")
        self.assertEqual(hub.seen, [("GET", "/v1/models", "content-management/probe"),
                                    ("POST", "/v1/messages", "content-management/probe")])

    def test_two_features_on_one_hub_keep_their_own_names(self) -> None:
        hub = self._hub(["claude_haiku"])
        for feature in ("one", "two"):
            llm.call(base_url=hub.url, model="claude_haiku", prompt="hi", feature=feature)
        self.assertEqual([c for m, _p, c in hub.seen if m == "POST"],
                         ["content-management/one", "content-management/two"])

    def test_an_unlisted_model_is_skipped_with_one_line_and_no_generation(self) -> None:
        hub = self._hub(["claude_haiku"])
        with self.assertLogs("common.hub_client", "ERROR") as logs:
            for _ in range(3):
                with self.assertRaises(hub_client.ModelNotServed):
                    llm.call(base_url=hub.url, model="gone", prompt="hi", feature="probe")
            self.assertFalse(llm.health_check(base_url=hub.url, model="gone", feature="probe"))
        self.assertEqual(len(logs.output), 1)
        self.assertIn("probe", logs.output[0])
        self.assertEqual([m for m, _p, _c in hub.seen], ["GET"])

    def test_an_unreadable_model_list_is_not_confirmed_and_the_call_goes_ahead(self) -> None:
        hub = self._hub([], list_status=500)
        with self.assertLogs("common.hub_client", "WARNING") as logs:
            self.assertEqual(llm.call(base_url=hub.url, model="claude_haiku", prompt="hi", feature="probe"), "ok")
        self.assertIn("not confirmed", logs.output[0])

    def test_a_hub_url_that_names_the_lan_is_refused_without_a_request(self) -> None:
        # a private address is refused before any connection, so no timeout is waited out
        with self.assertRaises(OutboundRefused) as raised:
            hub_client.listed_model_ids("http://192.168.0.10:8000", feature="probe")
        self.assertEqual(raised.exception.reason, "private_address")

    def test_an_error_status_from_the_model_list_raises(self) -> None:
        hub = self._hub([], list_status=500)
        with self.assertRaises(RuntimeError):
            hub_client.listed_model_ids(hub.url, feature="probe")

    def test_the_engagement_classifier_names_itself_and_skips_an_unlisted_model(self) -> None:
        for models, posts in ((["claude_haiku"], 1), (["other"], 0)):
            with self.subTest(models=models):
                hub_client._listed.cache_clear()
                llm_fallback._client.cache_clear()
                hub = self._hub(models)
                cfg = {"enabled": True, "base_url": hub.url, "model": "claude_haiku", "timeout_seconds": 5,
                       "cache_path": "unused.json"}
                with mock.patch.object(llm_fallback, "_fallback_cfg", return_value=cfg), \
                        mock.patch.object(llm_fallback, "_load_cache", return_value={}), \
                        mock.patch.object(llm_fallback, "_save_cache"):
                    self.assertIsNone(llm_fallback.classify_one({"text": "nice post"}))
                self.assertEqual({c for _m, _p, c in hub.seen}, {"content-management/engagement-classify"})
                self.assertEqual(sum(m == "POST" for m, _p, _c in hub.seen), posts)
        llm_fallback._client.cache_clear()


if __name__ == "__main__":
    unittest.main()

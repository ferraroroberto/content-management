"""The recorder's Cloudflare relay credentials (issue #342), against a stubbed Cloudflare."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from starlette.testclient import TestClient  # noqa: E402

from src.safe_outbound import OutboundRefused, Response  # noqa: E402
from tools.recorder import (  # noqa: E402
    recorder_server,  # noqa: E402
    server,
    turn,
)
from tools.recorder.store import ChunkStore  # noqa: E402

KEY_ID, TOKEN = "example-key-id", "example-api-token"
MINTED = [{"urls": ["stun:stun.example:3478"]},
          {"urls": ["turn:relay.example:3478?transport=udp"], "username": "u", "credential": "c"}]
STUN = [{"urls": ["stun:fallback.example:3478"]}]


def _reply(status: int = 201, body: object = None):
    return Response(status, {}, json.dumps({"iceServers": MINTED} if body is None else body).encode(), "", [])


class TurnTests(unittest.TestCase):
    def setUp(self) -> None:
        self.minter = turn.CloudflareTurn(KEY_ID, TOKEN)
        self.post = self.enterContext(mock.patch.object(turn.safe_outbound, "fetch", return_value=_reply()))

    def test_the_request_carries_the_token_and_a_life_cloudflare_accepts(self) -> None:
        self.assertEqual(self.minter.mint(), MINTED)
        (url,), sent = self.post.call_args
        self.assertEqual((sent["method"], sent["max_redirects"]), ("POST", 0))
        self.assertTrue(url.endswith(f"/keys/{KEY_ID}/credentials/generate-ice-servers"))
        self.assertEqual(sent["headers"]["Authorization"], f"Bearer {TOKEN}")
        self.assertTrue(60 <= json.loads(sent["body"])["ttl"] <= 172800)

    def test_each_side_gets_its_own_and_a_reconnect_loop_reuses_it(self) -> None:
        for side in ("host", "host", "guest"):
            answer = self.minter.ice_for(side, STUN)
            self.assertEqual((answer["iceServers"], answer["relay"]), (MINTED, "ready"))
        self.assertEqual(self.post.call_count, 2)
        with mock.patch.object(turn, "REUSE_S", -1):
            self.minter.ice_for("host", STUN)
        self.assertEqual(self.post.call_count, 3)
        self.assertLess(answer["refresh_s"], turn.TTL_S)

    def test_every_failure_falls_back_to_stun_names_its_cause_and_leaks_nothing(self) -> None:
        leaky = OSError(f"https://rtc.example/keys/{KEY_ID} Bearer {TOKEN}")
        cases = {
            "could not be reached": {"side_effect": leaky},
            "(OutboundRefused)": {"side_effect": OutboundRefused("too_many_redirects", KEY_ID)},
            "refused the TURN key": {"return_value": _reply(401)},
            "HTTP 500": {"return_value": _reply(500)},
            "no relay credential": {"return_value": _reply(body={"iceServers": STUN})},
            "held no relay": {"return_value": _reply(body=["unexpected"])},
        }
        for cause, behaviour in cases.items():
            with self.subTest(cause):
                self.post.configure_mock(**{"side_effect": None, **behaviour})
                with self.assertLogs("recorder.turn", "WARNING") as logs:
                    answer = self.minter.ice_for("host", STUN)
                self.assertEqual((answer["iceServers"], answer["relay"]), (STUN, "unavailable"))
                self.assertIn(cause, logs.output[0])
                self.assertNotIn(KEY_ID, str(logs.output))
                self.assertNotIn(TOKEN, str(logs.output))
        self.post.configure_mock(side_effect=None, return_value=_reply())
        self.assertEqual(self.minter.ice_for("host", STUN)["relay"], "ready", "a failure is not remembered")

    def test_half_a_configuration_is_reported_and_off(self) -> None:
        self.assertIsNone(turn.from_env({}))
        self.assertIsInstance(turn.from_env({turn.KEY_ID_ENV: KEY_ID, turn.API_TOKEN_ENV: TOKEN}), turn.CloudflareTurn)
        with self.assertLogs("recorder.turn", "WARNING") as logs:
            self.assertIsNone(turn.from_env({turn.KEY_ID_ENV: KEY_ID, turn.API_TOKEN_ENV: " "}))
        self.assertIn(turn.API_TOKEN_ENV, logs.output[0])

    def test_the_start_up_line_tells_a_working_relay_from_a_refused_key(self) -> None:
        self.assertIn("✅", recorder_server.relay_status(self.minter, STUN))
        self.post.return_value = _reply(403)
        self.assertIn("NOT working", recorder_server.relay_status(self.minter, STUN))
        self.assertIn("STUN only", recorder_server.relay_status(None, STUN))

    def test_the_route_serves_the_minted_list_only_to_a_valid_link(self) -> None:
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        links = server.ensure_links(folder)
        client = TestClient(server.create_app(folder, ChunkStore(folder / "s"), links, STUN, turn=self.minter))
        self.assertEqual(client.get("/api/nope/ice").status_code, 404)
        self.post.assert_not_called()
        reply = client.get(f"/api/{next(iter(links))}/ice")
        self.assertEqual(reply.json()["iceServers"], MINTED)
        self.assertEqual(reply.headers["cache-control"], "no-store")
        self.assertNotIn(KEY_ID, reply.text)
        self.assertNotIn(TOKEN, reply.text)


if __name__ == "__main__":
    unittest.main()

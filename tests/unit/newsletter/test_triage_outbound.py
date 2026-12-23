"""A link taken from an email never reaches this PC or its network, not even through a redirect.

A real local HTTP server answers the first hop (a public-looking host name is pointed at it) with a
redirect to an internal address; the second hop must be refused before any connection is made.
No internet, no Gmail, no Notion.

Run: `& .\\.venv\\Scripts\\python.exe -m unittest tests.unit.newsletter.test_triage_outbound -v`
"""

from __future__ import annotations

import socket
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[3]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from src import safe_outbound  # noqa: E402
from tools.newsletter.normalize_url import NotionURLNormalizer  # noqa: E402
from tools.newsletter.triage import fetch as tf  # noqa: E402
from tools.newsletter.triage import gmail as gm  # noqa: E402

PUBLIC_HOST = "redirector.example"
PUBLIC_ADDRESS = "93.184.216.34"
_REAL_CREATE_CONNECTION = socket.create_connection
# Where the first hop's redirect points; {port} is the local server's own port.
INTERNAL_TARGETS = (
    "http://127.0.0.1:{port}/secret",
    "http://[::1]:{port}/secret",
    "http://10.0.0.5/admin",
    "http://192.168.1.1/",
    "http://169.254.169.254/latest/meta-data/",
)


class _Redirector(BaseHTTPRequestHandler):
    def _answer(self) -> None:
        self.server.seen.append(self.path)
        if self.path.startswith("/go"):
            self.send_response(302)
            self.send_header("Location", self.server.target)
        else:
            self.send_response(200)
        self.send_header("Content-Length", "0")
        self.end_headers()

    do_GET = do_HEAD = _answer

    def log_message(self, *args) -> None:  # silence the per-request stderr line
        pass


class UntrustedUrlFetchTests(unittest.TestCase):
    """Every fetch path of an untrusted URL goes through safe_outbound, redirects included."""

    def _serve(self, target_template: str) -> HTTPServer:
        server = HTTPServer(("127.0.0.1", 0), _Redirector)
        server.seen = []
        server.target = target_template.format(port=server.server_address[1])
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 5)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server

    def _wire(self, server: HTTPServer):
        """Resolve the public host name to a public address, but dial the local server whatever address is asked."""
        port = server.server_address[1]
        return (
            mock.patch.object(safe_outbound, "_system_resolver", lambda host, _port: [PUBLIC_ADDRESS]),
            mock.patch.object(safe_outbound.socket, "create_connection",
                              lambda _address, timeout=None: _REAL_CREATE_CONNECTION(("127.0.0.1", port), timeout)),
        )

    def _refused_everywhere(self, probe) -> None:
        for template in INTERNAL_TARGETS:
            with self.subTest(target=template):
                server = self._serve(template)
                resolver, connection = self._wire(server)
                with resolver, connection:
                    probe(f"http://{PUBLIC_HOST}/go")
                self.assertEqual(server.seen, ["/go"], "only the first hop may reach the wire")

    def test_link_resolver_refuses_a_redirect_to_an_internal_address(self) -> None:
        self._refused_everywhere(lambda url: self.assertEqual(gm.resolve_one(url, timeout=3), ("", "http-fail")))

    def test_page_fetch_refuses_a_redirect_to_an_internal_address(self) -> None:
        def probe(url: str) -> None:
            fetched = tf.fetch_one(mock.Mock(), url, timeout=3)
            self.assertFalse(fetched.ok)
            self.assertTrue(fetched.error.startswith("refused:"), fetched.error)
        self._refused_everywhere(probe)

    def test_url_check_refuses_a_redirect_to_an_internal_address(self) -> None:
        normalizer = NotionURLNormalizer.__new__(NotionURLNormalizer)  # the check reads no instance state

        def probe(url: str) -> None:
            ok, message = normalizer._check_url_validity(url)
            self.assertFalse(ok)
            self.assertTrue(message.startswith("Refused:"), message)
        self._refused_everywhere(probe)

    def test_a_redirect_between_public_hosts_still_resolves(self) -> None:
        server = self._serve(f"http://{PUBLIC_HOST}/landed")
        resolver, connection = self._wire(server)
        with resolver, connection:
            result = gm.resolve_one(f"http://{PUBLIC_HOST}/go", timeout=3)
        self.assertEqual(result, (f"http://{PUBLIC_HOST}/landed", "http"))


if __name__ == "__main__":
    unittest.main()

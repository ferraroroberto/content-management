"""A failed request never puts an API credential in the log.

``requests`` quotes the URL in a connection error and the header value in an
invalid-header error, so the clients log the exception class only. No network:
the pooled request is a fake that raises.

Run: & .\\.venv\\Scripts\\python.exe -m pytest tests/unit/check_ip/test_client_log_redaction.py -q
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

import requests

from tools.check_ip import imgur, lens

SECRET = "SENTINEL-CREDENTIAL"


def _raises(*_args, **_kwargs):
    raise requests.ConnectionError(f"Max retries exceeded with url: /x?api_key={SECRET}")


class ClientLogRedactionTest(unittest.TestCase):
    def _assert_redacted(self, captured) -> None:
        text = "\n".join(captured.output)
        self.assertNotIn(SECRET, text)
        self.assertIn("ConnectionError", text)

    def test_search_client(self):
        client = lens.LensClient(SECRET)
        with mock.patch.object(lens, "pooled_request", _raises), \
                self.assertLogs(lens.logger, "ERROR") as captured:
            self.assertFalse(client.validate())
            self.assertIsNone(client.search(None, "https://i/x.png", "x.png"))
        self._assert_redacted(captured)

    def test_upload_client(self):
        client = imgur.ImgurClient("id", SECRET)
        with tempfile.TemporaryDirectory() as tmp:
            image = Path(tmp) / "x.png"
            image.write_bytes(b"x")
            with mock.patch.object(imgur, "pooled_request", _raises), \
                    mock.patch.object(imgur.time, "sleep"), \
                    self.assertLogs(imgur.logger, "WARNING") as captured:
                self.assertFalse(client.validate())
                self.assertIsNone(client.upload(image, retries=1))
        self._assert_redacted(captured)


if __name__ == "__main__":
    unittest.main()

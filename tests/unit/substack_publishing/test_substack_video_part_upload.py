"""A video part URL that Substack's response names never reaches this PC or its network.

``_upload_video`` PUTs each part to a presigned URL taken from the API response, so the URL is not
this code's own. A real local HTTP server answers the part PUT (a public-looking host name is pointed
at it) with a redirect to an internal address; the second hop must be refused before any connection
is made, and a part URL that names an internal address outright is refused before the first.

No internet, no Substack.

Run: & .\\.venv\\Scripts\\python.exe -m pytest tests/unit/substack_publishing/test_substack_video_part_upload.py -q
"""

from __future__ import annotations

import socket
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest import mock

import pytest

from src import safe_outbound
from tools.planning.substack import api_client

PUBLIC_HOST = "uploads.example"
PUBLIC_ADDRESS = "93.184.216.34"
_REAL_CREATE_CONNECTION = socket.create_connection
INTERNAL_TARGETS = (
    "http://127.0.0.1:{port}/secret",
    "http://[::1]:{port}/secret",
    "http://10.0.0.5/admin",
    "http://192.168.1.1/",
    "http://169.254.169.254/latest/meta-data/",
)


class _PartServer(BaseHTTPRequestHandler):
    def _answer(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        self.rfile.read(length)
        self.server.seen.append((self.command, self.path))
        if self.path.startswith("/go"):
            self.send_response(307)
            self.send_header("Location", self.server.target)
        else:
            self.send_response(200)
            self.send_header("ETag", '"abc123"')
        self.send_header("Content-Length", "0")
        self.end_headers()

    do_PUT = _answer

    def log_message(self, *args) -> None:  # silence the per-request stderr line
        pass


def _serve(target_template: str) -> HTTPServer:
    server = HTTPServer(("127.0.0.1", 0), _PartServer)
    server.seen = []
    server.target = target_template.format(port=server.server_address[1])
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server


def _stop(server: HTTPServer) -> None:
    server.shutdown()
    server.server_close()


def _wire(server: HTTPServer):
    """Resolve the public host name to a public address, but dial the local server whatever address is asked."""
    port = server.server_address[1]
    return (
        mock.patch.object(safe_outbound, "_system_resolver", lambda host, _port: [PUBLIC_ADDRESS]),
        mock.patch.object(safe_outbound.socket, "create_connection",
                          lambda _address, timeout=None: _REAL_CREATE_CONNECTION(("127.0.0.1", port), timeout)),
    )


def _session_naming(part_url: str) -> mock.Mock:
    """A session whose /video/upload answer carries one part URL; any later call is a test failure."""
    first = mock.Mock(status_code=200)
    first.json.return_value = {
        "mediaUpload": {"id": "media-1"},
        "multipartUploadId": "multi-1",
        "multipartUploadUrls": [part_url],
    }
    session = mock.Mock()
    session.post.side_effect = [first, AssertionError("the transcode call must not follow a refused part")]
    return session


@pytest.fixture
def video(tmp_path):
    path = tmp_path / "clip.mp4"
    path.write_bytes(b"not really a video")
    return path


@pytest.mark.parametrize("template", INTERNAL_TARGETS)
def test_part_redirect_to_an_internal_address_is_refused(video, template) -> None:
    server = _serve(template)
    try:
        resolver, connection = _wire(server)
        with resolver, connection, pytest.raises(safe_outbound.OutboundRefused):
            api_client._upload_video(_session_naming(f"http://{PUBLIC_HOST}/go"), video, 1.0)
        assert server.seen == [("PUT", "/go")], "only the first hop may reach the wire"
    finally:
        _stop(server)


@pytest.mark.parametrize("part_url", [
    "http://127.0.0.1/part",
    "http://[::1]/part",
    "http://10.0.0.5/part",
    "http://169.254.169.254/latest/meta-data/",
])
def test_part_url_naming_an_internal_address_is_refused(video, part_url) -> None:
    with pytest.raises(safe_outbound.OutboundRefused):
        api_client._upload_video(_session_naming(part_url), video, 1.0)


def test_a_public_part_url_uploads_and_returns_the_media_id(video) -> None:
    server = _serve("http://unused.example/")
    try:
        first = mock.Mock(status_code=200)
        first.json.return_value = {
            "mediaUpload": {"id": "media-1"},
            "multipartUploadId": "multi-1",
            "multipartUploadUrls": [f"http://{PUBLIC_HOST}/part"],
        }
        transcode = mock.Mock(status_code=200)
        session = mock.Mock()
        session.post.side_effect = [first, transcode]
        resolver, connection = _wire(server)
        with resolver, connection:
            assert api_client._upload_video(session, video, 1.0) == "media-1"
        assert server.seen == [("PUT", "/part")]
        assert '"abc123"' in str(session.post.call_args_list[1])
    finally:
        _stop(server)

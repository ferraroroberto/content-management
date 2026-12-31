"""The recorder's call end to end (issue #342): two pages, one per side, in
Playwright's Chromium with fake camera and mic, against a local server.

It checks what the room tests in ``test_recorder.py`` cannot: the call
connects, the call picture is capped near 720p while each side records its
full-resolution stream, and both sides upload a main recording plus a
reference of the other side's voice. Skipped when ffmpeg or Playwright's
Chromium is missing.
"""

from __future__ import annotations

import json
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import uvicorn  # noqa: E402

from common.no_window import NO_WINDOW  # noqa: E402
from tools.recorder import server  # noqa: E402
from tools.recorder.store import ChunkStore  # noqa: E402

FFMPEG = shutil.which("ffmpeg") and shutil.which("ffprobe")
CHROME_ARGS = [
    "--use-fake-device-for-media-stream",
    "--use-fake-ui-for-media-stream",
    "--autoplay-policy=no-user-gesture-required",
    # Plain host candidates: headless Chromium cannot always resolve the
    # mDNS names it hides local addresses behind.
    "--disable-features=WebRtcHideLocalIpsWithMdns",
]
# An unreachable local STUN keeps the test off the network; host candidates connect.
ICE = [{"urls": ["stun:127.0.0.1:9"]}]
RECORD_S = 4
TIMEOUT_S = 60

# The call's video sender, from the page's own RTCPeerConnection: the cap it
# was given and the picture it is sending.
CALL_SENDER_JS = """async () => {
  const sender = pc.getSenders().find((s) => s.track && s.track.kind === "video");
  const [encoding] = sender.getParameters().encodings;
  let height = null;
  for (const r of (await sender.getStats()).values()) {
    if (r.type === "outbound-rtp" && r.frameHeight) height = r.frameHeight;
  }
  return { scale: encoding.scaleResolutionDownBy, maxBitrate: encoding.maxBitrate, height };
}"""


# Records every AudioContext the page creates, to count the ones a take opens.
COUNT_CONTEXTS_JS = """
window.__contexts = [];
const Native = window.AudioContext;
window.AudioContext = class extends Native { constructor(...a) { super(...a); window.__contexts.push(this); } };
"""


def _probe(path: Path) -> dict:
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,width,height:format=duration",
                          "-of", "json", str(path)], check=True, capture_output=True, text=True,
                         creationflags=NO_WINDOW).stdout
    return json.loads(out)


class _Server:
    """The recorder app on an ephemeral loopback port, in a thread."""

    def __init__(self, app) -> None:
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.port = self.sock.getsockname()[1]
        self.server = uvicorn.Server(uvicorn.Config(app, log_level="warning"))
        self.thread = threading.Thread(target=self.server.run, kwargs={"sockets": [self.sock]}, daemon=True)

    def __enter__(self) -> "_Server":
        self.thread.start()
        deadline = time.monotonic() + 10
        while not self.server.started:
            if time.monotonic() > deadline:
                raise RuntimeError("the test server did not start")
            time.sleep(0.05)
        return self

    def __exit__(self, *exc) -> None:
        self.server.should_exit = True
        self.thread.join(10)
        self.sock.close()


@unittest.skipUnless(FFMPEG, "ffmpeg/ffprobe not on PATH")
class CallInTheBrowserTests(unittest.TestCase):
    def setUp(self) -> None:
        try:
            from playwright.sync_api import sync_playwright  # noqa: PLC0415
        except ImportError:
            self.skipTest("playwright not installed")
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.episode = Path(self.tmp.name) / "Some Episode"
        self.episode.mkdir()
        links = server.ensure_links(self.episode)
        self.token = {side: tok for tok, side in links.items()}
        self.pw = self.enterContext(sync_playwright())
        try:
            self.browser = self.pw.chromium.launch(args=CHROME_ARGS)
        except Exception as exc:  # noqa: BLE001 - no browser installed is a skip, not a failure
            self.skipTest(f"Playwright's Chromium is not available: {exc}")
        self.addCleanup(self.browser.close)
        # Started last so it stops first, closing the pages' sockets itself.
        app = server.create_app(self.episode, ChunkStore(Path(self.tmp.name) / "staging"), links, ICE)
        self.web = self.enterContext(_Server(app))

    def _open(self, side: str, init_script: str = ""):
        page = self.browser.new_context().new_page()
        if init_script:
            page.add_init_script(init_script)
        page.goto(f"http://127.0.0.1:{self.web.port}/r/{self.token[side]}")
        return page

    def _wait(self, pages: dict, what: str, check) -> dict:
        """Poll each page's ``window.__recorder`` until ``check`` holds on all of them."""
        deadline = time.monotonic() + TIMEOUT_S
        while True:
            states = {side: page.evaluate("window.__recorder || null") for side, page in pages.items()}
            if all(state and check(state) for state in states.values()):
                return states
            if time.monotonic() > deadline:
                self.fail(f"timed out waiting for {what}: {states}")
            time.sleep(0.5)

    def test_the_call_connects_and_both_sides_upload_a_recording_and_a_reference(self) -> None:
        pages = {side: self._open(side) for side in server.SIDES}
        self._wait(pages, "the call to connect", lambda s: s["call"] == "connected")
        cap_height, cap_bps = page_constant("CALL_HEIGHT"), page_constant("CALL_BPS")
        captured = {}
        for side, page in pages.items():
            page.wait_for_function("!document.getElementById('start').disabled", timeout=TIMEOUT_S * 1000)
            captured[side] = page.evaluate("document.getElementById('preview').videoHeight")
            self.assertGreater(captured[side], cap_height, f"{side} camera must capture above the call's cap")
            sender = page.evaluate(CALL_SENDER_JS)
            self.assertEqual(sender["maxBitrate"], cap_bps, side)
            self.assertAlmostEqual(captured[side] / sender["scale"], cap_height, delta=1, msg=side)
        for page in pages.values():
            page.click("#start")
        self._wait(pages, "both sides to record", lambda s: s["recording"])
        time.sleep(RECORD_S)
        for side, page in pages.items():
            # A few seconds in, the call has ramped up; it never sends above the cap.
            self.assertLessEqual(page.evaluate(CALL_SENDER_JS)["height"] or 0, cap_height, side)
            page.click("#stop")
        states = self._wait(pages, "both uploads to finish",
                            lambda s: not s["recording"] and s["results"] and s["refs"] and not s["pending"])
        for side, state in states.items():
            self.assertEqual(state["errors"], [], side)

        out = self.episode / server.OUTPUT_DIR
        for side in server.SIDES:
            mains = [json.loads(p.read_text(encoding="utf-8")) for p in out.glob(f"recorder - {side} - *.json")]
            refs = [json.loads(p.read_text(encoding="utf-8")) for p in out.glob(f"recorder - {side} remote-ref - *.json")]
            self.assertEqual(len(mains), 1, f"{side} main recording")
            self.assertGreaterEqual(len(refs), 1, f"{side} reference")
            main, ref = mains[0], refs[0]
            # The sync stage pairs a reference with its main recording by id (#343).
            self.assertEqual((ref["kind"], ref["main"]), ("ref", main["rid"]))
            self.assertGreaterEqual(ref["offset_in_main_s"], 0)
            video = [s for s in _probe(out / main["file"])["streams"] if s["codec_type"] == "video"]
            self.assertEqual(video[0]["height"], captured[side], f"{side} records at its full capture height")
            self.assertGreater(main["duration_s"], RECORD_S - 1, f"{side} main duration")
            ref_probe = _probe(out / ref["file"])
            self.assertEqual([s["codec_type"] for s in ref_probe["streams"]], ["audio"], f"{side} reference streams")
            self.assertGreater(float(ref_probe["format"]["duration"]), RECORD_S - 2, f"{side} reference duration")

    def _record_one_take(self, page) -> None:
        page.wait_for_function("!document.getElementById('start').disabled", timeout=TIMEOUT_S * 1000)
        page.click("#start")
        page.wait_for_function("window.__recorder && window.__recorder.recording", timeout=TIMEOUT_S * 1000)

    def test_a_take_shows_the_level_strip_on_one_audio_context_and_releases_it(self) -> None:
        page = self._open("host", COUNT_CONTEXTS_JS)
        self._record_one_take(page)
        page.wait_for_selector("#wave[data-rec-wave=on] .rec-wave", timeout=TIMEOUT_S * 1000)
        self.assertEqual(page.evaluate("window.__contexts.length"), 1, "one AudioContext for the take")
        page.click("#stop")
        page.wait_for_function("!document.querySelector('#wave[data-rec-wave]')", timeout=TIMEOUT_S * 1000)
        page.wait_for_function("window.__contexts.every((c) => c.state === 'closed')", timeout=TIMEOUT_S * 1000)

    def test_the_page_reports_a_missing_relay_then_picks_up_a_fresh_credential(self) -> None:
        relay = {"urls": ["turn:127.0.0.1:9"], "username": "fresh", "credential": "c"}
        answers = [{"iceServers": ICE, "relay": "unavailable", "refresh_s": 3},
                   {"iceServers": [*ICE, relay], "relay": "ready", "refresh_s": 3600}]
        page = self.browser.new_context().new_page()
        page.route("**/ice", lambda route: route.fulfill(json=answers.pop(0) if len(answers) > 1 else answers[0]))
        page.goto(f"http://127.0.0.1:{self.web.port}/r/{self.token['host']}")
        page.wait_for_function("document.getElementById('call').textContent.includes('relay unavailable')",
                               timeout=TIMEOUT_S * 1000)
        page.evaluate("startPeer()")
        page.wait_for_function("pc.getConfiguration().iceServers.some((s) => s.username === 'fresh')",
                               timeout=TIMEOUT_S * 1000)
        page.wait_for_function("!document.getElementById('call').textContent.includes('relay unavailable')",
                               timeout=TIMEOUT_S * 1000)

    def test_the_device_pickers_are_borderless_rows(self) -> None:
        page = self._open("host")
        page.wait_for_selector("#camera option", state="attached", timeout=TIMEOUT_S * 1000)
        rows = page.evaluate("""['camera', 'mic'].map((id) => {
            const field = document.getElementById(id), style = getComputedStyle(field);
            return { border: style.borderTopWidth, fill: style.backgroundColor,
                     height: field.closest('.row-control').getBoundingClientRect().height };
        })""")
        for row in rows:
            self.assertEqual((row["border"], row["fill"]), ("0px", "rgba(0, 0, 0, 0)"))
            self.assertGreaterEqual(row["height"], 44)

    def test_the_page_ends_with_one_build_footer(self) -> None:
        page = self._open("host")
        page.wait_for_function("document.getElementById('buildReadout').textContent.startsWith('Build: ')",
                               timeout=TIMEOUT_S * 1000)
        self.assertEqual(page.evaluate("document.querySelectorAll('footer.page-foot').length"), 1)
        self.assertTrue(page.evaluate("document.querySelector('main.app').lastElementChild.matches('footer.page-foot')"))

    def test_the_chosen_theme_and_text_size_survive_a_reload(self) -> None:
        page = self._open("host")
        page.wait_for_selector("#themeToggle")
        before = page.evaluate("document.documentElement.dataset.theme")
        page.click("#themeToggle")
        page.click("[data-textsize=large]")
        page.reload()
        page.wait_for_selector("[data-textsize=large][aria-pressed=true]", timeout=TIMEOUT_S * 1000)

        root = page.evaluate("({...document.documentElement.dataset})")
        self.assertNotEqual(root["theme"], before)
        self.assertEqual(root["textsize"], "large")
        self.assertEqual(page.evaluate("getComputedStyle(document.documentElement).fontSize"), "18px")
        unresolved = page.evaluate("[...document.querySelectorAll('svg use')]"
                                   ".filter((u) => !document.querySelector(u.getAttribute('href'))).length")
        self.assertEqual(unresolved, 0, "every glyph the page draws is in its sprite")

    def test_a_take_records_without_audio_context(self) -> None:
        page = self._open("host", "delete window.AudioContext; delete window.webkitAudioContext;")
        self._record_one_take(page)
        page.wait_for_selector("#wave[data-rec-wave=on] .rec-wave", timeout=TIMEOUT_S * 1000)
        time.sleep(1)
        page.click("#stop")
        state = self._wait({"host": page}, "the upload to finish", lambda s: not s["recording"] and s["results"])
        self.assertEqual(state["host"]["errors"], [])


def page_constant(name: str) -> int:
    """A numeric constant of recorder.js (``CALL_HEIGHT``, ``CALL_BPS``)."""
    js = (Path(server.STATIC) / "recorder.js").read_text(encoding="utf-8")
    return int(js.split(f"const {name} = ", 1)[1].split(";", 1)[0])


if __name__ == "__main__":
    unittest.main()

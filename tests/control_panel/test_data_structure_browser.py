r"""Settings > Data structure, opened in a real browser against the real control panel.

The viewer's own behaviour is proven in project-scaffolding; this proves the
wiring: the section, the list, the diagram, Copy Mermaid and Try again, and that
opening it adds no file beside a database and shows no row of one.

The panel is reached by a made-up host name over plain http, so the page is no
secure context and has no clipboard API: Copy Mermaid has to work there. Both
databases are temporary ones, and the two live reads (Google, the metrics
store) are replaced. Skipped when Playwright's Chromium is missing.

Run: & .\.venv\Scripts\python.exe -m unittest tests.control_panel.test_data_structure_browser -v
"""

from __future__ import annotations

import os
import socket
import sqlite3
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
import urllib.request
from contextlib import closing
from pathlib import Path

from config.no_window import NO_WINDOW
from src.runtime_data import app_dir_env_var
from src.schema_routes import read_schema
from tools.check_ip import db

REPO_ROOT = Path(__file__).resolve().parents[2]
HOST = "plain-http.test"
FRAME = 'iframe[title="tools.app.data_structure.data_structure"]'
ROW_MARKER = "zz-row-marker-never-shown"
BOOT_TIMEOUT_S = 60
STEP_TIMEOUT_MS = 30_000

# Runs the panel's own app.py with the check IP store moved and the live reads replaced.
HARNESS = textwrap.dedent("""
    import runpy, sys
    from pathlib import Path
    sys.path.insert(0, {repo!r})
    from tools.app import tab_reporting, tab_settings
    from tools.check_ip import db
    db.store_dir = lambda: Path({store!r})
    tab_reporting.run = lambda: None
    tab_settings._read = lambda: None
    runpy.run_path({app!r}, run_name="__main__")
""")

# What a copy takes is the focused field's selection; recorded as it happens.
RECORD_COPY = """() => document.addEventListener('copy', () => {
  const field = document.activeElement;
  window.__copied = (field.value || '').slice(field.selectionStart, field.selectionEnd);
})"""


# True once nothing of the panel lies over the open sheet's header controls.
HEADER_UNCOVERED = """(selector) => {
  const frame = document.querySelector(selector);
  return ['.schema-copy', '.schema-close'].every((part) => {
    const control = frame.contentDocument.querySelector('.data-structure-sheet[open] ' + part);
    if (!control) return false;
    const inner = control.getBoundingClientRect(), outer = frame.getBoundingClientRect();
    return document.elementFromPoint(outer.left + inner.left + inner.width / 2,
                                     outer.top + inner.top + inner.height / 2) === frame;
  });
}"""


def _free_port() -> int:
    with closing(socket.socket()) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _names(folder: Path) -> list[str]:
    return sorted(entry.name for entry in folder.iterdir())


class DataStructureInThePanelTests(unittest.TestCase):
    def setUp(self) -> None:
        try:
            from playwright.sync_api import sync_playwright  # noqa: PLC0415
        except ImportError:
            self.skipTest("playwright not installed")
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        # A closed WAL database with a row in it: the case where a careless read
        # leaves -wal and -shm behind.
        self.store = self.root / "check_ip"
        with closing(db.connect(self.store / "check_ip.db")) as conn:
            db.set_meta(conn, ROW_MARKER, ROW_MARKER)
            conn.commit()
        self.tables = len(read_schema(self.store / "check_ip.db")["tables"])
        # The usage log is not there yet.
        self.usage = self.root / "recorder"
        self.usage.mkdir()
        playwright = self.enterContext(sync_playwright())
        try:
            browser = playwright.chromium.launch(
                args=[f"--host-resolver-rules=MAP {HOST} 127.0.0.1", "--no-proxy-server"])
        except Exception as exc:  # noqa: BLE001 - no browser installed is a skip, not a failure
            self.skipTest(f"Playwright's Chromium is not available: {exc}")
        self.addCleanup(browser.close)
        self.page = browser.new_page(viewport={"width": 1280, "height": 900})
        self.page.set_default_timeout(STEP_TIMEOUT_MS)
        self.port = self._serve()

    def _serve(self) -> int:
        harness = self.root / "panel_under_test.py"
        harness.write_text(
            HARNESS.format(repo=str(REPO_ROOT), store=str(self.store), app=str(REPO_ROOT / "tools" / "app" / "app.py")),
            encoding="utf-8")
        port = _free_port()
        log = (self.root / "panel.log").open("w", encoding="utf-8")
        self.addCleanup(log.close)
        server = subprocess.Popen(
            [sys.executable, "-m", "streamlit", "run", str(harness), "--server.headless=true",
             "--server.address=127.0.0.1", f"--server.port={port}", "--browser.gatherUsageStats=false"],
            cwd=REPO_ROOT, env={**os.environ, app_dir_env_var("recorder"): str(self.usage)},
            stdout=log, stderr=subprocess.STDOUT, creationflags=NO_WINDOW)
        self.addCleanup(server.wait, BOOT_TIMEOUT_S)
        self.addCleanup(server.terminate)
        deadline = time.monotonic() + BOOT_TIMEOUT_S
        while True:
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/_stcore/health", timeout=2):
                    return port
            except OSError:
                if server.poll() is not None or time.monotonic() > deadline:
                    self.fail("the panel did not start: " + (self.root / "panel.log").read_text(encoding="utf-8"))
                time.sleep(0.25)

    def test_settings_shows_each_database_and_copies_its_mermaid_over_plain_http(self) -> None:
        from playwright.sync_api import expect  # noqa: PLC0415

        before = _names(self.store)
        page = self.page
        page.goto(f"http://{HOST}:{self.port}/")
        # The nav draws a section's emoji as its own icon node, so only the word matches.
        page.locator(".st-key-app-section").get_by_text("settings", exact=True).click()
        frame = page.frame_locator(FRAME)
        rows = frame.locator(".data-structure-row")
        expect(rows).to_have_count(2, timeout=STEP_TIMEOUT_MS)
        expect(rows.nth(0)).to_contain_text("Check IP matches")
        expect(rows.nth(0)).to_contain_text(f"{self.tables} tables")
        expect(rows.nth(1)).to_contain_text("Recorder usage log")
        expect(rows.nth(1)).to_contain_text("Unknown")
        closed_height = page.locator(FRAME).bounding_box()["height"]

        rows.nth(0).click()
        sheet = frame.locator(".data-structure-sheet")
        expect(sheet.locator(".schema-row")).to_have_count(self.tables)
        # The frame grew with the sheet, so the sheet is not cut to the rows' height.
        expect(sheet.locator(".schema-done")).to_be_in_viewport()
        self.assertGreater(page.locator(FRAME).bounding_box()["height"], closed_height)

        body = frame.locator("body")
        self.assertTrue(body.evaluate("() => !window.isSecureContext && !navigator.clipboard"))
        body.evaluate(RECORD_COPY)
        sheet.locator(".schema-copy").click()
        expect(sheet.locator(".schema-status")).to_have_text("Mermaid copied")
        copied = body.evaluate("() => window.__copied || ''")
        self.assertTrue(copied.startswith("erDiagram"), repr(copied))
        self.assertIn("screen_history", copied)

        sheet.locator('[data-view="diagram"]').click()
        expect(sheet.locator(".schema-box")).to_have_count(self.tables)
        sheet.locator('.schema-box[data-table="meta"]').click()
        expect(sheet.locator(".schema-title")).to_have_text("meta")
        expect(sheet.locator(".schema-column").first).to_be_visible()
        self.assertNotIn(ROW_MARKER, body.inner_html())
        sheet.locator(".schema-done").click()
        expect(sheet).to_be_hidden()
        self.assertEqual(_names(self.store), before)
        self.assertEqual(_names(self.usage), [])

        # Try again asks the panel for a new read, which finds the log written since.
        rows.nth(1).click()
        expect(sheet).to_contain_text("does not exist yet, or was moved")
        with closing(sqlite3.connect(self.usage / "usage.sqlite3")) as conn:
            conn.execute("CREATE TABLE events (id INTEGER PRIMARY KEY)")
        sheet.locator(".schema-retry").click()
        # The sheet keeps the view it was left on, so the new table is a box.
        expect(sheet.locator('.schema-box[data-table="events"]')).to_be_visible()
        sheet.locator(".schema-done").click()
        self.assertEqual(_names(self.usage), ["usage.sqlite3"])

        # The panel's own light/dark toggle reaches into the frame.
        expect(frame.locator("html")).to_have_attribute("data-theme", "dark")
        page.locator(".st-key-theme-toggle button").first.click()
        expect(frame.locator("html")).to_have_attribute("data-theme", "light")

        # On a phone the panel's sticky nav takes the top of the screen.
        page.set_viewport_size({"width": 390, "height": 844})
        rows.nth(0).click()
        page.wait_for_function(HEADER_UNCOVERED, arg=FRAME, timeout=5_000)


if __name__ == "__main__":
    unittest.main()

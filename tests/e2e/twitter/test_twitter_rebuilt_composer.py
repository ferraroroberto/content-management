"""Regression tests for X's rebuilt composer, schedule popover, and scheduled list.

Exercises the real Playwright helpers against structure-only local HTML
stand-ins with zero ``data-testid`` attributes: side-rail ``a[href="/compose/post"]``,
native ``<textarea aria-label="What's happening?">``, calendar-day button grid
with month navigation + ``<input type="time">``, the popover's ``Schedule``
confirmation returning to the composer dialog, ``videos_twitter._primary_button_enabled``,
and the rebuilt ``svg[data-icon="icon-calendar-schedule"]`` scheduled list.
"""

from __future__ import annotations

import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path

from tools.planning.row_outcome import RowStatus
from tools.planning.twitter import twitter_composer as tc
from tools.planning.twitter import twitter_scheduled_list as tsl
from tools.planning.videos.videos_twitter import _primary_button_enabled

_REBUILT_HOME_HTML = """<!doctype html>
<html><body>
  <nav>
    <a href="/compose/post" aria-label="Post" id="open-compose">Post</a>
  </nav>
  <main>
    <textarea aria-label="What's happening?" placeholder="What's happening?"></textarea>
    <button disabled>Post</button>
  </main>
  <script>
    const openLink = document.getElementById('open-compose');
    openLink.addEventListener('click', (e) => {
      e.preventDefault();
      if (document.getElementById('compose-dlg')) return;
      const dlg = document.createElement('div');
      dlg.id = 'compose-dlg';
      dlg.setAttribute('role', 'dialog');
      dlg.innerHTML = `
        <button aria-label="Close" id="close-compose"></button>
        <div id="schedule-banner"></div>
        <textarea aria-label="What's happening?" placeholder="What's happening?" id="compose-ta"></textarea>
        <div id="preview-box"></div>
        <input type="file" id="compose-file" accept=".png,.mp4">
        <button aria-label="Add media"></button>
        <button aria-label="Schedule post" id="open-sched"></button>
        <button id="primary-btn" disabled>Post</button>
      `;
      document.body.appendChild(dlg);
      const ta = dlg.querySelector('#compose-ta');
      const primary = dlg.querySelector('#primary-btn');
      ta.addEventListener('input', () => {
        primary.disabled = ta.value.trim().length === 0;
      });
      dlg.querySelector('#compose-file').addEventListener('change', () => {
        const img = document.createElement('img');
        img.src = 'blob:https://x.com/preview-1';
        dlg.querySelector('#preview-box').appendChild(img);
      });
      dlg.querySelector('#open-sched').addEventListener('click', () => {
        if (document.getElementById('sched-dlg')) return;
        const sd = document.createElement('div');
        sd.id = 'sched-dlg';
        sd.setAttribute('role', 'dialog');
        let monthIdx = 0; // 0 = December 2026, 1 = January 2027
        let pickedDay = 'Monday, December 14, 2026';
        function renderCal() {
          const monthLabel = monthIdx === 0 ? 'December 2026' : 'January 2027';
          const dayAria = monthIdx === 0
            ? 'Monday, December 14, 2026'
            : 'Monday, January 4, 2027';
          const dayNum = monthIdx === 0 ? '14' : '4';
          sd.innerHTML = `
            <button aria-label="Previous month" id="prev-mo"></button>
            <button aria-label="${monthLabel}">${monthLabel}</button>
            <button aria-label="Next month" id="next-mo"></button>
            <button aria-label="${dayAria}" id="day-btn">${dayNum}</button>
            <input type="time" aria-label="Enter a time" id="sched-time" value="21:30">
            <button id="sched-confirm">Schedule</button>
          `;
          sd.querySelector('#next-mo').addEventListener('click', () => { monthIdx = 1; renderCal(); });
          sd.querySelector('#prev-mo').addEventListener('click', () => { monthIdx = 0; renderCal(); });
          sd.querySelector('#day-btn').addEventListener('click', () => { pickedDay = dayAria; });
          sd.querySelector('#sched-confirm').addEventListener('click', () => {
            const tv = sd.querySelector('#sched-time').value;
            dlg.querySelector('#schedule-banner').textContent =
              'Will send on ' + pickedDay + ' at ' + tv;
            primary.textContent = 'Schedule';
            sd.remove();
          });
        }
        renderCal();
        document.body.appendChild(sd);
      });
      primary.addEventListener('click', () => {
        if (primary.textContent === 'Schedule' && !primary.disabled) {
          window.__scheduledBanner = dlg.querySelector('#schedule-banner').textContent;
          window.__scheduledText = ta.value;
          dlg.remove();
        }
      });
    });
  </script>
</body></html>
"""

# The month grid draws the neighbouring months' days too, disabled, under the
# same accessible names those days carry in their own month.
_SPILL_OVER_CALENDAR_HTML = """<!doctype html>
<html><body>
  <div role="dialog">
    <button aria-label="Previous month"></button>
    <button aria-label="December 2026" id="header">December 2026</button>
    <button aria-label="Next month" id="next-mo"></button>
    <button aria-label="Thursday, December 31, 2026" id="dec31">31</button>
    <button aria-label="Friday, January 1, 2027" id="jan1" disabled
            style="pointer-events:none">1</button>
    <button aria-label="Saturday, January 2, 2027" disabled>2</button>
    <input type="time" aria-label="Enter a time">
  </div>
  <script>
    document.getElementById('next-mo').addEventListener('click', () => {
      const header = document.getElementById('header');
      header.textContent = 'January 2027';
      header.setAttribute('aria-label', 'January 2027');
      document.getElementById('dec31').disabled = true;
      const jan1 = document.getElementById('jan1');
      jan1.disabled = false;
      jan1.style.pointerEvents = 'auto';
      jan1.addEventListener('click', () => { window.__picked = jan1.getAttribute('aria-label'); });
    });
  </script>
</body></html>
"""

_REBUILT_SCHEDULED_LIST_HTML = """<!doctype html>
<html><body>
  <div role="dialog" aria-modal="true">
    <h2>Drafts</h2>
    <div role="tablist">
      <a href="/compose/post/unsent/drafts" role="tab" aria-selected="false">Unsent posts</a>
      <a href="/compose/post/unsent/scheduled" role="tab" aria-selected="true">Scheduled</a>
    </div>
    <div style="height:300px;overflow:auto">
      <div class="flex flex-col gap-1">
        <div class="text-secondary flex items-center gap-1">
          <svg data-icon="icon-calendar-schedule"></svg>
          <span>Will send on Mon, Dec 14, 2026 at 3:00 PM</span>
        </div>
        <div>An easy and proven way to never be wrong: do nothing!</div>
      </div>
    </div>
  </div>
</body></html>
"""


class RebuiltXComposerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        try:
            from playwright.sync_api import sync_playwright  # noqa: PLC0415
        except ImportError as exc:
            raise unittest.SkipTest("playwright not installed") from exc
        cls._pw = sync_playwright().start()
        try:
            cls._browser = cls._pw.chromium.launch(
                channel="chrome", headless=True,
                args=["--host-resolver-rules=MAP * ~NOTFOUND"],
            )
        except Exception as exc:  # noqa: BLE001
            cls._pw.stop()
            raise unittest.SkipTest(f"Chrome not available: {exc}") from exc

    @classmethod
    def tearDownClass(cls) -> None:
        cls._browser.close()
        cls._pw.stop()

    def setUp(self) -> None:
        self.page = self._browser.new_page()
        self.addCleanup(self.page.close)

    def test_full_rebuilt_composer_and_month_navigation_flow(self) -> None:
        self.page.set_content(_REBUILT_HOME_HTML)
        tc.click_compose_area(self.page)
        # Empty composer has primary button disabled; videos_twitter detects False.
        self.assertIs(_primary_button_enabled(self.page), False)

        tc.type_caption(self.page, "Hello rebuilt X")
        self.assertIs(_primary_button_enabled(self.page), True)

        # While the modal textarea holds text, wait_composer_clears must NOT return True.
        self.assertFalse(tc.wait_composer_clears(self.page, timeout_ms=400))

        with tempfile.TemporaryDirectory() as tmp:
            img = Path(tmp) / "pic.png"
            img.write_bytes(b"\x89PNG\r\n\x1a\n")
            tc.upload_image(self.page, img)

        tc.click_schedule_toolbar(self.page)
        # Navigate forward one month from December 2026 to January 4, 2027.
        tc.set_schedule_modal(self.page, date(2027, 1, 4), 15, 0)
        tc.click_confirm_in_modal(self.page)

        # Still open until final Schedule click.
        self.assertFalse(tc.wait_composer_clears(self.page, timeout_ms=400))
        tc.click_final_schedule_action(self.page)
        self.assertTrue(tc.wait_composer_clears(self.page, timeout_ms=3000))

        self.assertEqual(self.page.evaluate("() => window.__scheduledText"), "Hello rebuilt X")
        self.assertIn("January 4, 2027", self.page.evaluate("() => window.__scheduledBanner"))
        self.assertIn("15:00", self.page.evaluate("() => window.__scheduledBanner"))

    def test_next_year_day_drawn_disabled_is_picked_in_its_own_month(self) -> None:
        self.page.set_content(_SPILL_OVER_CALENDAR_HTML)
        tc.set_schedule_modal(self.page, date(2027, 1, 1), 15, 0)
        self.assertEqual(self.page.evaluate("() => window.__picked"), "Friday, January 1, 2027")

    def test_day_that_enables_after_the_header_changes_is_picked(self) -> None:
        late = _SPILL_OVER_CALENDAR_HTML.replace(
            "jan1.disabled = false;", "setTimeout(() => { jan1.disabled = false; }, 800);"
        )
        self.page.set_content(late)
        tc.set_schedule_modal(self.page, date(2027, 1, 1), 15, 0)
        self.assertEqual(self.page.evaluate("() => window.__picked"), "Friday, January 1, 2027")

    def test_day_disabled_in_its_own_month_raises_date_not_selectable(self) -> None:
        self.page.set_content(_SPILL_OVER_CALENDAR_HTML)
        with self.assertRaisesRegex(RuntimeError, "date not selectable"):
            tc.set_schedule_modal(self.page, date(2027, 1, 2), 15, 0)

    def test_rebuilt_scheduled_list_reads_entries_without_testids(self) -> None:
        self.page.set_content(_REBUILT_SCHEDULED_LIST_HTML)

        class _StubSession:
            def __init__(self, page) -> None:
                self.page = page

            def goto_with_login_check(self, _url: str) -> None:
                return None

        status, detail = tsl.check_scheduled_list(
            _StubSession(self.page),
            datetime(2026, 12, 14, 15, 0),
            "An easy and proven way to never be wrong: do nothing!",
        )
        self.assertEqual(status, RowStatus.LIVE, detail)


class MonthStepTests(unittest.TestCase):
    def test_steps_cross_month_and_year_boundaries(self) -> None:
        self.assertEqual(tc.months_between(date(2026, 11, 1), date(2026, 12, 1)), 1)
        self.assertEqual(tc.months_between(date(2026, 12, 1), date(2027, 1, 3)), 1)
        self.assertEqual(tc.months_between(date(2027, 1, 1), date(2026, 12, 31)), -1)
        self.assertEqual(tc.months_between(date(2026, 12, 1), date(2026, 12, 28)), 0)


if __name__ == "__main__":
    unittest.main()

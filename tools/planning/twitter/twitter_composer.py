"""X (Twitter) composer helpers shared between the photo scheduler and the
video driver.

This module owns the ``/home`` composer steps that ``schedule_twitter_posts``
(the photo/CLI scheduler) and ``tools/planning/videos/videos_twitter.py`` both drive
identically — dismiss blocking modals, open the composer, type the caption,
attach media, open + fill the Schedule modal, confirm it, click the final
Schedule action, and wait for the composer to clear (or best-effort cancel
it). Living here (instead of inside the scheduler module) means a rename or
signature change to any of these is a visible public-API change instead of an
invisible break of the video path, which used to import them as ``_private``
names straight out of ``schedule_twitter_posts``.

All are pure Playwright drivers; nothing in here is route-specific (the photo
vs. video difference is only which file gets uploaded and what happens after
the schedule modal is set).
"""

from __future__ import annotations

import logging
from datetime import date, datetime
from pathlib import Path

from playwright.sync_api import Page
from playwright.sync_api import TimeoutError as PWTimeoutError

from tools.planning._session_base import (
    CLICK_SETTLE_MS,
    DIALOG_MOUNT_MS,
    FIELD_FOCUS_MS,
    FILL_COMMIT_MS,
    MENU_ITEM_MS,
    POLL_FAST_MS,
    POLL_MS,
    POPUP_DISMISS_MS,
)
from tools.planning._waits import (
    CLICK_TIMEOUT_MS,
    click_until_effect,
    wait_for_first_ready,
)
from tools.planning.twitter.twitter_labels import (
    CANCEL_CLOSE_BTN_RES,
    CONFIRM_BTN_RE,
    DISCARD_BTN_RES,
    DISMISS_DIALOG_BTN_RES,
    FINAL_SCHEDULE_BTN_RE,
    MONTH_HEADER_RE,
    NEXT_MONTH_BTN_RE,
    PREV_MONTH_BTN_RE,
    PRIMARY_ACTION_BTN_RE,
    SCHEDULE_TOOLBAR_BTN_RE,
)

logger = logging.getLogger("twitter_composer")


def dismiss_blocking_modals(page: Page) -> bool:
    """X sometimes pops onboarding / 'try premium' modals. Scope dismissals
    to ``[role="dialog"]`` so we don't accidentally click the side-rail
    'Close' button or similar always-visible chrome.
    """
    dismissed = False
    dialog = page.locator('[role="dialog"]')
    if not dialog.count():
        return False
    for name_re in DISMISS_DIALOG_BTN_RES:
        try:
            btn = dialog.first.get_by_role("button", name=name_re)
            if btn.count():
                btn.first.click(timeout=2500)
                page.wait_for_timeout(FILL_COMMIT_MS)
                dismissed = True
                logger.info("ℹ️ Dismissed dialog via %r button.", name_re.pattern)
                break
        except Exception:
            pass
    return dismissed


def click_compose_area(page: Page) -> None:
    """Open a clean composer modal via the side-rail 'Post' button.

    X's side-rail button has the stable testid ``SideNav_NewTweet_Button``.
    Clicking it opens a full-screen modal composer whose textarea is
    ``[data-testid="tweetTextarea_0"]`` inside ``[role="dialog"]``. Preferred
    over the inline composer because the inline one can carry stale draft
    state between sessions.

    Probing each candidate with a bare ``count()`` does not wait — so a row that arrived while X was still showing its splash screen
    found nothing mounted, exhausted all four probes in milliseconds and
    raised, while its siblings on the same warm page all succeeded.
    ``click_until_effect`` re-resolves until the composer is genuinely on
    screen, so a cold app shell costs a few extra seconds instead of the row.
    """
    # The effect must be the textarea *inside the dialog*, never a bare
    # ``tweetTextarea_0``: X renders an inline composer on the home timeline,
    # so the looser selector is already satisfied on arrival and the modal
    # would never be opened at all.
    try:
        click_until_effect(
            page,
            [
                ("side-rail compose link", page.locator('a[href="/compose/post"]')),
                ("side-rail testid", page.locator('[data-testid="SideNav_NewTweet_Button"]')),
                ("side-rail anchor", page.locator('a[data-testid="SideNav_NewTweet_Button"]')),
                ("aria Post button", page.locator('[aria-label="Post" i][role="button"]')),
            ],
            effect=page.locator('[role="dialog"] textarea, [role="dialog"] [data-testid="tweetTextarea_0"]'),
            label="X compose modal",
        )
        return
    except RuntimeError as err:
        logger.warning("⚠️ Compose modal did not open (%s) — trying the inline composer.", err)

    # Fallback: the inline composer. Kept strictly behind the modal routes
    # because it can carry stale draft state between sessions.
    ta = wait_for_first_ready(
        page,
        [
            ("inline textarea", page.locator('textarea[aria-label*="What\'s happening" i]')),
            ("legacy inline textarea", page.locator('[data-testid="tweetTextarea_0"]')),
        ],
        label="X inline composer",
        timeout_ms=4000,
    )
    try:
        ta.scroll_into_view_if_needed(timeout=2000)
    except Exception:
        pass
    ta.click(timeout=CLICK_TIMEOUT_MS)
    logger.debug("📝 Clicked inline composer area (fallback).")


def _first_present(page: Page, *selectors: str):
    """Return the first locator in priority order that matches at least one element.

    CSS comma-lists match in DOM order rather than selector order, so a
    page-wide inline fallback earlier in ``<body>`` would beat a modal selector
    appended at the end of ``<body>``. Checking each selector in order keeps
    modal controls strictly ahead of inline fallbacks.
    """
    for sel in selectors:
        loc = page.locator(sel).first
        if loc.count():
            return loc
    return page.locator(selectors[0]).first


def type_caption(page: Page, caption: str) -> None:
    """Type into the active composer textarea (native textarea or Lexical)."""
    if not caption:
        return
    ta = _first_present(
        page,
        '[role="dialog"] textarea',
        '[role="dialog"] [data-testid="tweetTextarea_0"]',
        '[data-testid="tweetTextarea_0"]',
        'textarea[aria-label*="What\'s happening" i]',
    )
    try:
        ta.click(timeout=4000)
        page.wait_for_timeout(FIELD_FOCUS_MS)
    except Exception:
        pass
    # Keyboard typing fires input/onChange handlers on both native textarea and Lexical.
    page.keyboard.type(caption, delay=4)
    page.wait_for_timeout(FILL_COMMIT_MS)
    _dismiss_mention_typeahead(page)
    logger.debug("📝 Caption typed (%d chars).", len(caption))


def _dismiss_mention_typeahead(page: Page) -> None:
    """Close X's mention typeahead if it's open.

    A caption ending in an unterminated ``@handle`` leaves the typeahead open —
    the caret sits right after the handle, so nothing dismisses it. It reopens
    whenever focus returns to the textarea (e.g. after the Schedule modal
    closes), and it overlays the composer's primary Schedule button, failing
    ``click_final_schedule_action``. Escape closes it
    without altering the caption (verified: "@handle" stays as literal text,
    which X still linkifies on publish).

    Guarded by the typeahead's own presence: a bare Escape on a clean composer
    can pop the discard-draft prompt. The typeahead is a body-level portal (NOT
    inside the composer dialog) with a stable id prefix ``typeaheadDropdown``,
    so we match it precisely rather than via a bare ``[role="listbox"]``.
    """
    try:
        if page.locator('[role="listbox"][id^="typeaheadDropdown"]').count() > 0:
            page.keyboard.press("Escape")
            page.wait_for_timeout(POPUP_DISMISS_MS)
            logger.debug("⌨️ Dismissed mention typeahead.")
    except Exception:
        pass


def _click_through_cover(
    page: Page,
    loc,
    *,
    label: str,
    verify=None,
    timeout_ms: int = 5000,
) -> bool:
    """Click ``loc``, surviving the composer's intermittent full-cover overlay.

    After an image is attached the action toolbar relocates low in the modal
    (probed y≈810 at 1280×900) and an absolutely-positioned full-cover ``<div>``
    (``r-1p0dtai/-1d2f490/-1xcajam/-zchlnj`` ≈ top/left/bottom/right:0) shares
    that stacking context. It is normally *behind* the buttons, but X's
    hit-testing intermittently routes the pointer to the cover and Playwright
    reports the subtree "intercepts pointer events" even though the button is
    visible/enabled/stable.

    Scroll into view, try a normal click (which polls actionability — cheap on
    a warm composer), then fall back to a JS ``el.click()`` that bypasses
    pointer-event hit-testing and reliably lands. When ``verify`` is given,
    return True only once it reports success, so a slow UI transition isn't
    mistaken for a failed click and re-clicked.
    """
    try:
        loc.scroll_into_view_if_needed(timeout=2000)
        page.wait_for_timeout(POLL_FAST_MS)
    except Exception:
        pass
    try:
        loc.click(timeout=timeout_ms)
        if verify is None or verify():
            return True
    except PWTimeoutError:
        logger.info(
            "ℹ️ %s click intercepted by the cover overlay — "
            "falling back to JS click (issue #63).", label,
        )
    except Exception:
        pass
    try:
        loc.evaluate("el => el.click()")
        if verify is None or verify():
            return True
    except Exception:
        pass
    return False


def upload_image(page: Page, path: Path) -> None:
    """Upload a single image or video through the composer's file input."""
    file_input = _first_present(
        page,
        '[role="dialog"] input[type="file"]',
        'input[data-testid="fileInput"]',
        'input[type="file"]',
    )
    try:
        if file_input.count():
            file_input.set_input_files(str(path))
            logger.debug("📤 Uploaded %s via file input.", path.name)
        else:
            raise RuntimeError("no fileInput")
    except Exception:
        # Fallback: click the media button and intercept the FileChooser.
        photo_btn = _first_present(
            page,
            '[role="dialog"] button[aria-label="Add media" i]',
            'button[data-testid="fileButton"]',
            'div[role="button"][aria-label="Media" i]',
            'div[role="button"][aria-label*="photo" i]',
        )
        with page.expect_file_chooser(timeout=12000) as fc:
            photo_btn.click(timeout=5000)
        fc.value.set_files(str(path))
        logger.debug("📤 Uploaded %s via FileChooser.", path.name)

    # Wait for the preview thumbnail or video element to render inside the composer.
    for _ in range(40):
        if (
            page.locator(
                '[role="dialog"] img[src^="blob:"], '
                '[role="dialog"] video, '
                '[data-testid="attachments"], '
                'div[aria-label*="image" i] img[src^="blob:"], '
                'img[alt*="Image" i][src^="blob:"]'
            ).count()
            > 0
        ):
            break
        page.wait_for_timeout(POLL_MS)
    page.wait_for_timeout(DIALOG_MOUNT_MS)


def _schedule_popover_dialog(page: Page):
    """Locator for X's open Schedule dialog (calendar popover or 6-select modal)."""
    return page.locator('[role="dialog"]').filter(
        has=page.locator(
            'input[type="time"], select, [data-testid="scheduledConfirmationPrimaryAction"]'
        )
    )


def _schedule_modal_open(page: Page, timeout_ms: int = 2500) -> bool:
    """Poll until the Schedule dialog's time input or 6 native selects mount."""
    for _ in range(max(1, timeout_ms // 150)):
        try:
            if (
                page.locator('[role="dialog"] input[type="time"]').count() > 0
                or page.locator('[role="dialog"] select').count() >= 6
            ):
                return True
        except Exception:
            pass
        page.wait_for_timeout(FIELD_FOCUS_MS)
    return False


def click_schedule_toolbar(page: Page) -> None:
    """Open the Schedule modal via the composer's calendar-clock toolbar button."""
    candidates = [
        lambda: page.locator('[role="dialog"] button[aria-label="Schedule post" i]'),
        lambda: page.locator('button[data-testid="scheduleOption"]'),
        lambda: page.locator('[aria-label="Schedule post"]'),
        lambda: page.locator('[role="dialog"]').get_by_role("button", name=SCHEDULE_TOOLBAR_BTN_RE),
        lambda: page.get_by_role("button", name=SCHEDULE_TOOLBAR_BTN_RE),
    ]
    for find in candidates:
        try:
            loc = find().first
        except Exception:
            continue
        if not loc.count():
            continue
        if _click_through_cover(
            page, loc, label="Schedule toolbar",
            verify=lambda: _schedule_modal_open(page),
        ):
            logger.debug("📅 Opened Schedule modal.")
            return
    raise RuntimeError("Could not open the Schedule modal (toolbar button).")


#: How long a day of the month on show may stay disabled before it counts as not selectable.
DAY_ENABLE_TIMEOUT_MS = 5000


class DateNotSelectableError(RuntimeError):
    """The calendar shows the target's month and still will not take the day."""


def months_between(shown: date, target: date) -> int:
    """Months to step from ``shown``'s month to ``target``'s; negative is backwards."""
    return (target.year - shown.year) * 12 + target.month - shown.month


def _shown_month(dialog) -> date:
    """First day of the month the calendar is showing, read from its header button."""
    header = dialog.get_by_role("button", name=MONTH_HEADER_RE).first
    if not header.count():
        raise RuntimeError("Schedule calendar: month header not found.")
    label = header.get_attribute("aria-label") or header.inner_text(timeout=2000)
    return datetime.strptime(label.strip(), "%B %Y").date()


def _show_month(dialog, page: Page, target: date) -> None:
    """Step the calendar to ``target``'s month.

    A day button alone does not show the month: the grid also draws the
    neighbouring months' days, disabled, under the same accessible names.
    """
    steps = months_between(_shown_month(dialog), target)
    nav_re = NEXT_MONTH_BTN_RE if steps > 0 else PREV_MONTH_BTN_RE
    for _ in range(abs(steps)):
        dialog.get_by_role("button", name=nav_re).first.click(timeout=4000)
        page.wait_for_timeout(POLL_FAST_MS)
    shown = _shown_month(dialog)
    if months_between(shown, target):
        raise RuntimeError(
            f"Schedule calendar: still on {shown:%B %Y} after stepping towards {target:%B %Y}."
        )


def _becomes_enabled(button, page: Page) -> bool:
    """Whether ``button`` enables in time: a month's header changes before its days do."""
    for _ in range(DAY_ENABLE_TIMEOUT_MS // POLL_FAST_MS):
        if button.is_enabled():
            return True
        page.wait_for_timeout(POLL_FAST_MS)
    return button.is_enabled()


def _set_calendar_schedule_modal(
    dialog, page: Page, target: date, hour: int, minute: int,
) -> None:
    """Drive X's rebuilt calendar-grid + native time-input Schedule popover."""
    day_label = f"{target.strftime('%A')}, {target.strftime('%B')} {target.day}, {target.year}"
    day_btn = dialog.locator(f'button[aria-label="{day_label}"]')

    _show_month(dialog, page, target)
    if not day_btn.count():
        raise RuntimeError(f"Schedule calendar: day button {day_label!r} not found.")
    if not _becomes_enabled(day_btn.first, page):
        raise DateNotSelectableError(
            f"Schedule calendar: date not selectable — {day_label!r} is disabled in its own month."
        )

    day_btn.first.click(timeout=5000)
    page.wait_for_timeout(FILL_COMMIT_MS)

    time_str = f"{hour:02d}:{minute:02d}"
    time_input = dialog.locator('input[type="time"]').first
    time_input.fill(time_str, timeout=4000)
    page.wait_for_timeout(FILL_COMMIT_MS)
    observed = time_input.input_value(timeout=2000)
    if observed != time_str:
        raise RuntimeError(f"Schedule time input read back {observed!r}, expected {time_str!r}.")
    logger.debug("📅 Calendar popover set %s at %s.", day_label, time_str)


def _set_select_schedule_modal(dialog, target: date, hour: int, minute: int) -> None:
    """Fill legacy X's 6 native <select> dropdowns (Month/Day/Year/Hour/Min/AM-PM)."""
    h12 = hour % 12 or 12
    mer = "AM" if hour < 12 else "PM"
    fields = [
        ("Month", str(target.month)),
        ("Day", str(target.day)),
        ("Year", str(target.year)),
        ("Hour", str(h12)),
        ("Minute", str(minute)),
        ("AM/PM", mer),
    ]
    selects = dialog.locator('select')
    nsel = selects.count()
    if nsel < 6:
        raise RuntimeError(f"Schedule modal: expected ≥6 selects, found {nsel}.")
    for idx, (label, value) in enumerate(fields):
        sel = selects.nth(idx)
        try:
            sel.select_option(value=value, timeout=4000)
            logger.debug("📅 [%d] %s ← %s", idx, label, value)
            continue
        except Exception:
            pass
        try:
            label_value = f"{int(value):02d}" if label == "Minute" else value
            sel.select_option(label=label_value, timeout=4000)
            logger.debug("📅 [%d] %s ← (label) %s", idx, label, label_value)
            continue
        except Exception as err:
            raise RuntimeError(f"Could not set Schedule {label}={value}: {err}")


def set_schedule_modal(page: Page, target: date, hour: int, minute: int) -> None:
    """Fill X's Schedule modal (rebuilt calendar + time input or legacy selects)."""
    dialog = _schedule_popover_dialog(page).last
    if dialog.count() and dialog.locator('input[type="time"]').count() > 0:
        _set_calendar_schedule_modal(dialog, page, target, hour, minute)
        return
    fallback_dlg = page.locator('[role="dialog"]').last
    _set_select_schedule_modal(fallback_dlg, target, hour, minute)


def click_confirm_in_modal(page: Page) -> None:
    """Click the confirmation button inside the Schedule modal/popover.

    Scoped strictly to the schedule dialog so it cannot click the composer's
    final primary Schedule button by mistake.
    """
    sched_dlg = _schedule_popover_dialog(page).last
    if not sched_dlg.count():
        raise RuntimeError("Schedule modal is not open — cannot confirm schedule.")
    candidates = [
        lambda: sched_dlg.locator('[data-testid="scheduledConfirmationPrimaryAction"]'),
        lambda: sched_dlg.get_by_role("button", name=CONFIRM_BTN_RE),
    ]
    for find in candidates:
        try:
            loc = find().last
            if loc.count():
                loc.click(timeout=5000)
                page.wait_for_timeout(MENU_ITEM_MS)
                logger.debug("✅ Schedule modal confirmed.")
                return
        except Exception:
            continue
    raise RuntimeError("Could not click Confirm/Schedule in Schedule modal.")


def click_final_schedule_action(page: Page) -> None:
    """Click the composer's primary 'Schedule' action button."""
    _dismiss_mention_typeahead(page)
    candidates = [
        lambda: page.locator('[role="dialog"] [data-testid="tweetButton"]'),
        lambda: page.locator('[role="dialog"]').first.get_by_role("button", name=FINAL_SCHEDULE_BTN_RE),
        lambda: page.locator('[data-testid="tweetButton"]'),
        lambda: page.locator('button[data-testid="tweetButtonInline"]'),
        lambda: page.get_by_role("button", name=FINAL_SCHEDULE_BTN_RE),
    ]
    for find in candidates:
        try:
            loc = find().last
        except Exception:
            continue
        if not loc.count():
            continue
        if _click_through_cover(page, loc, label="Final Schedule"):
            page.wait_for_timeout(MENU_ITEM_MS)
            logger.debug("🚀 Final Schedule action clicked.")
            return
    raise RuntimeError("Could not click the final Schedule action button.")


def _composer_has_text(page: Page) -> bool:
    """True when an open composer dialog textarea or legacy textbox still has text."""
    dlg_ta = page.locator('[role="dialog"] textarea').first
    if dlg_ta.count() > 0:
        try:
            if (dlg_ta.input_value(timeout=1000) or "").strip():
                return True
        except Exception:
            return True
    legacy_ta = page.locator('[data-testid="tweetTextarea_0"]').first
    if legacy_ta.count() > 0:
        try:
            if (legacy_ta.inner_text(timeout=1000) or "").strip():
                return True
        except Exception:
            return True
    return False


def wait_composer_clears(page: Page, timeout_ms: int = 20000) -> bool:
    """Wait until the composer closes or reverts to an empty draft."""
    deadline = page.evaluate("() => Date.now()") + timeout_ms
    while page.evaluate("() => Date.now()") < deadline:
        try:
            atts = page.locator(
                '[data-testid="attachments"], '
                '[role="dialog"] img[src^="blob:"], '
                '[role="dialog"] video'
            ).count()
            banner = page.locator('text=/^Will send on/i').count()
            if atts == 0 and banner == 0 and not _composer_has_text(page):
                return True
        except Exception:
            pass
        page.wait_for_timeout(CLICK_SETTLE_MS)
    return False


def cancel_composer(page: Page) -> None:
    """Best-effort: close any open composer and any 'Save draft?' prompt."""
    try:
        close = _first_present(
            page,
            '[role="dialog"] button[aria-label="Close" i]',
            '[data-testid="app-bar-close"]',
            'button[aria-label="Close" i]',
        )
        if close.count():
            close.click(timeout=2000)
            page.wait_for_timeout(FILL_COMMIT_MS)
    except Exception:
        pass
    for name_re in DISCARD_BTN_RES:
        try:
            btn = page.get_by_role("button", name=name_re)
            if btn.count():
                btn.first.click(timeout=2000)
                page.wait_for_timeout(FILL_COMMIT_MS)
        except Exception:
            pass


def primary_action_button_enabled(page: Page) -> bool | None:
    """Tri-state for the composer dialog's primary Post/Schedule button.

    Returns True if enabled, False if present-but-disabled, None if not found.
    Scoped to ``[role="dialog"]`` so the home timeline's permanently-disabled
    inline Post button cannot shadow the modal composer's button.
    """
    loc = page.locator(
        '[role="dialog"] [data-testid="tweetButton"], '
        '[role="dialog"] [data-testid="tweetButtonInline"]'
    ).last
    try:
        if not loc.count():
            loc = page.locator('[role="dialog"]').first.get_by_role(
                "button", name=PRIMARY_ACTION_BTN_RE,
            ).last
        if not loc.count():
            return None
        aria = loc.get_attribute("aria-disabled")
        dis = loc.get_attribute("disabled")
        return aria in (None, "false") and dis is None
    except Exception:
        return None


def close_schedule_modal(page: Page) -> None:
    """Dry-run teardown: close the Schedule popover/modal, then the composer."""
    closed = False
    for name_re in CANCEL_CLOSE_BTN_RES:
        try:
            btn = page.get_by_role("button", name=name_re)
            if btn.count():
                btn.first.click(timeout=2000)
                page.wait_for_timeout(FILL_COMMIT_MS)
                closed = True
                break
        except Exception:
            pass
    if not closed:
        try:
            if page.locator('[role="dialog"] input[type="time"]').count() > 0:
                page.keyboard.press("Escape")
                page.wait_for_timeout(FILL_COMMIT_MS)
        except Exception:
            pass
    cancel_composer(page)


__all__ = [
    "dismiss_blocking_modals",
    "click_compose_area",
    "type_caption",
    "upload_image",
    "click_schedule_toolbar",
    "set_schedule_modal",
    "click_confirm_in_modal",
    "click_final_schedule_action",
    "primary_action_button_enabled",
    "wait_composer_clears",
    "cancel_composer",
    "close_schedule_modal",
]

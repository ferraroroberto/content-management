"""Schedule next week's Instagram + Facebook content via the Meta Business planner.

Reads rows where ``Work in Progress IG`` is checked, then for each in-scope
day drives Meta's content-calendar UI to schedule:

* A **Story** at 10:00 local (Facebook + Instagram, both default-checked) —
  always a single image (the day's first illustration).
* A **Feed Post** at 15:00 local — single image on regular days, or the full
  10-image carousel on Sunday-thread days (read from the ``post IG``
  relation's ``illustration`` field, in user-defined order).

This is a planner, not a bot. No likes, comments, follows, or DMs are
automated. The script only places pre-written, already-illustrated content
into Meta's native scheduler.

CLI mirrors ``planning.linkedin.schedule_linkedin_posts``:

    python -m tools.planning.instagram.schedule_instagram_posts \
        [--week-start YYYY-MM-DD]
        [--date YYYYMMDD]
        [--all-wip]              # schedule every WIP-IG row, no date filter
        [--dry-run | --live]
        [--force]                # ignore link IG idempotency
        [--debug]
"""

from __future__ import annotations

import argparse
import logging
import re
import sys
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Callable, Optional

from playwright.sync_api import Page
from playwright.sync_api import TimeoutError as PWTimeoutError

sys.path.append(str(Path(__file__).parents[3]))
from tools.planning._failure import PostMayBeLiveError  # noqa: E402
from tools.planning._scheduler_main import (  # noqa: E402
    build_scheduler_parser,
    drop_already_scheduled,
    notion_or_none,
    resolve_scope,
    untick_wip,
)
from tools.planning._session_base import (
    CLICK_SETTLE_MS,
    COMPOSER_SETTLE_MS,
    DIALOG_MOUNT_MS,
    FILL_COMMIT_MS,
    MENU_ITEM_MS,
    PLANNER_MOUNT_MS,
    POLL_FAST_MS,
    POLL_MS,
    SHEET_OPEN_MS,
    results_dir,
)  # noqa: E402
from tools.planning._wip_rows import (  # noqa: E402
    IgRow,
    fetch_wip_ig_rows,
    illustration_filename,
    resolve_image_path,
)
from tools.planning.instagram.instagram_composer import (  # noqa: E402
    cancel_composer,
    dismiss_meta_verified_modal,
    fill_input,
    fill_post_text,
    open_day_schedule_menu,
    return_to_planner,
)
from tools.planning.instagram.instagram_labels import (  # noqa: E402
    SCHEDULE_TEXT_RE,
    SET_DATE_TIME_TEXT_RE,
    SUBMITTING_TEXT_RE,
)
from tools.planning.instagram.instagram_session import (  # noqa: E402
    InstagramSession,
    LoginRequiredError,
    configure_logger,
    load_instagram_config,
    load_notion_token,
)
from tools.planning.instagram.instagram_upload import upload_files  # noqa: E402
from tools.planning.row_outcome import RowStatus, derive_row_status, is_failure  # noqa: E402
from tools.reporting.notion.editorial import retrieve_page  # noqa: E402
from tools.reporting.notion.notion_update import format_database_id  # noqa: E402

logger = logging.getLogger("instagram_schedule")


@dataclass
class PostPayload:
    """Resolved files + caption ready to feed to the Meta UI."""

    image_paths: list[Path] = field(default_factory=list)
    caption: str = ""


# ---------- Notion query / payload resolution ----------

def resolve_post_payload(notion, cfg: dict, row: IgRow) -> PostPayload:
    """Build the (image paths, caption) for the day's 15:00 feed post."""
    illust_cols = cfg["illustration_columns"]
    posts_cols = cfg["posts_columns"]
    folder = cfg["illustrations_folder"]

    if row.thread_ig:
        if not row.post_ig_ids:
            raise RuntimeError(
                f"{row.day_title}: thread IG checked but post IG is empty."
            )
        post_page = retrieve_page(notion, row.post_ig_ids[0])
        illust_rels = (
            post_page.get("properties", {})
            .get(posts_cols["illustration_rel"], {})
            .get("relation", []) or []
        )
        if not illust_rels:
            raise RuntimeError(
                f"{row.day_title}: thread post has no illustration relations."
            )
        paths: list[Path] = []
        missing = 0
        for rel in illust_rels:
            fname = illustration_filename(notion, rel["id"], illust_cols)
            try:
                paths.append(resolve_image_path(folder, fname))
            except FileNotFoundError as err:
                missing += 1
                logger.warning("⚠️  %s: carousel illustration missing, skipping: %s", row.day_title, err)
        if missing:
            logger.info(
                "🖼️ %s: carousel built with %d/%d images (%d missing illustration(s) skipped).",
                row.day_title, len(paths), len(illust_rels), missing,
            )
        if len(paths) < 2:
            raise RuntimeError(
                f"{row.day_title}: carousel has only {len(paths)} surviving illustration(s) "
                f"(IG requires at least 2)."
            )
        return PostPayload(image_paths=paths, caption=row.text_ig)

    if not row.illustration_ig_ids:
        raise RuntimeError(f"{row.day_title}: illustration IG is empty.")
    fname = illustration_filename(notion, row.illustration_ig_ids[0], illust_cols)
    return PostPayload(
        image_paths=[resolve_image_path(folder, fname)],
        caption=row.text_ig,
    )


def resolve_story_payload(notion, cfg: dict, row: IgRow) -> PostPayload:
    """Story is always 1 image — the day's first illustration (no caption)."""
    illust_cols = cfg["illustration_columns"]
    folder = cfg["illustrations_folder"]

    if row.illustration_ig_ids:
        first_id = row.illustration_ig_ids[0]
    elif row.post_ig_ids:
        # Sunday row whose illustration IG was never back-filled — fall back
        # to the post's first illustration.
        posts_cols = cfg["posts_columns"]
        post_page = retrieve_page(notion, row.post_ig_ids[0])
        rels = (
            post_page.get("properties", {})
            .get(posts_cols["illustration_rel"], {})
            .get("relation", []) or []
        )
        if not rels:
            raise RuntimeError(f"{row.day_title}: no illustration to use for story.")
        first_id = rels[0]["id"]
    else:
        raise RuntimeError(f"{row.day_title}: nothing to use for story.")
    fname = illustration_filename(notion, first_id, illust_cols)
    return PostPayload(image_paths=[resolve_image_path(folder, fname)])


# ---------- Meta planner UI helpers ----------

def _ensure_set_date_toggle_on(page: Page) -> None:
    """The post composer needs the 'Set date and time' toggle on (image 13).

    Confirmed via DOM probe: it's an ``<input type="checkbox"
    aria-label="Set date and time">`` whose ``value`` reads "false"/"true".
    Real-checkbox inputs in React + Meta's design system don't always
    respond to a programmatic ``check()`` on the input itself (the visible
    UI is a separate clickable element). Strategy:
      1. If the underlying checkbox already reports value="true", noop.
      2. Otherwise click the closest visible label / styled-toggle parent
         via the checkbox's parent chain (just .click() on the input often
         works because Meta wires onChange on the input).
    """
    cb = page.locator('input[type="checkbox"][aria-label="Set date and time"]').first
    try:
        cb.wait_for(state="attached", timeout=4000)
    except Exception:
        return
    # Already on?
    try:
        if (cb.input_value(timeout=2000) or "").lower() == "true":
            return
    except Exception:
        pass
    # Try clicking the checkbox directly (Meta wires the change handler on it).
    try:
        cb.click(force=True, timeout=4000)
        page.wait_for_timeout(DIALOG_MOUNT_MS)
        if (cb.input_value(timeout=1000) or "").lower() == "true":
            page.wait_for_timeout(DIALOG_MOUNT_MS)
            return
    except Exception:
        pass
    # Fallback: click the visible label text.
    try:
        page.get_by_text(SET_DATE_TIME_TEXT_RE).first.click(timeout=4000)
        page.wait_for_timeout(SHEET_OPEN_MS)
    except Exception:
        pass
    # Final scroll so the (now-mounted) date/time row is in viewport.
    try:
        page.get_by_text(SCHEDULE_TEXT_RE).last.scroll_into_view_if_needed(timeout=2000)
        page.wait_for_timeout(FILL_COMMIT_MS)
    except Exception:
        pass


def _click_action_button(page: Page, name: str, exact: bool = True) -> None:
    """Click a top-level composer action button (Save / Schedule / Cancel)."""
    pattern = re.compile(rf"^{re.escape(name)}$", re.I) if exact else re.compile(name, re.I)
    try:
        page.get_by_role("button", name=pattern).last.click(timeout=10000)
    except Exception as err:
        raise RuntimeError(f"Could not click action button '{name}': {err}")


def wait_action_button_enabled(
    page: Page, name: str, *, exact: bool = True, timeout_ms: int = 90000,
    poll_ms: int = 500,
) -> None:
    """Wait until the composer's action button is no longer ``aria-disabled``.

    Meta's composer keeps Schedule / Share now ``aria-disabled="true"`` while
    the uploaded media is still processing server-side. Clicking through a
    disabled button is a no-op that only surfaces 30 s later as a misleading
    "composer did not close" timeout, so ``schedule_story`` / ``schedule_post``
    call this first. Returns as soon as the button is enabled (the common case
    costs nothing). If the locator cannot resolve at all — a Meta relabel —
    ``get_attribute`` raises after Playwright's default action timeout and the
    guard falls through to the click, so a relabel costs one bounded delay
    rather than turning the guard into a blocker.
    Raises ``RuntimeError`` if the button stays disabled past ``timeout_ms``.
    """
    pattern = re.compile(rf"^{re.escape(name)}$", re.I) if exact else re.compile(name, re.I)
    btn = page.get_by_role("button", name=pattern).last
    deadline = page.evaluate("() => Date.now()") + timeout_ms
    last_state = None
    while page.evaluate("() => Date.now()") < deadline:
        try:
            disabled = btn.get_attribute("aria-disabled")
        except Exception:
            disabled = None
        if disabled in (None, "false"):
            return
        if disabled != last_state:
            logger.debug("⏳ '%s' button still aria-disabled=%s, polling…", name, disabled)
            last_state = disabled
        page.wait_for_timeout(poll_ms)
    raise RuntimeError(
        f"Action button '{name}' stayed aria-disabled after {timeout_ms} ms — "
        f"media upload likely did not finish."
    )


# How long a composer may stay open after Schedule, and the ceiling while Meta's
# "Scheduling your…" overlay shows the submit is still being processed.
_COMPOSER_CLOSE_TIMEOUT_MS = 30000
_SUBMITTING_CEILING_MS = 180000


def _submit_in_progress(page: Page) -> bool:
    """Whether the submit overlay is showing; an unreadable page counts as not."""
    try:
        return page.get_by_text(SUBMITTING_TEXT_RE).first.is_visible()
    except Exception:
        return False


def _wait_composer_closes(
    page: Page, planner_url: str, *, timeout_ms: int = _COMPOSER_CLOSE_TIMEOUT_MS,
) -> bool:
    """Wait until the URL leaves /composer/ (meaning the composer finished
    and Meta navigated back to the planner).

    While the submit overlay shows, the deadline keeps ``timeout_ms`` ahead, up
    to ``_SUBMITTING_CEILING_MS`` in total.

    Meta can pop an upsell modal (such as "Simplify how you earn from
    Facebook") right after Schedule succeeds, holding the browser on
    ``/composer`` until the dialog is dismissed.
    """
    start = page.evaluate("() => Date.now()")
    deadline = start + timeout_ms
    while (now := page.evaluate("() => Date.now()")) < deadline:
        url = (page.url or "").lower()
        if "/composer" not in url and "/composer/?" not in url:
            return True
        if dismiss_meta_verified_modal(page):
            logger.info("ℹ️ Dismissed post-Schedule modal while waiting for composer to close.")
            continue
        if _submit_in_progress(page):
            deadline = max(deadline, min(now + timeout_ms, start + _SUBMITTING_CEILING_MS))
        page.wait_for_timeout(CLICK_SETTLE_MS)
    return False


def _submit_schedule(page: Page, planner_url: str, *, kind: str, fail_shot: Path) -> None:
    """Click the composer's Schedule button and wait for the composer to close.

    Raises ``PostMayBeLiveError`` for anything from the click onward that does
    not end with a closed composer: Meta may hold the submit all the same.
    """
    wait_action_button_enabled(page, "Schedule")
    try:
        _click_action_button(page, "Schedule")
        closed = _wait_composer_closes(page, planner_url)
    except Exception as err:
        raise PostMayBeLiveError(f"{kind} submit could not be read: {err}") from err
    if closed:
        return
    try:
        page.screenshot(path=str(fail_shot), full_page=False)
    except Exception as err:
        logger.warning("⚠️ Screenshot %s not captured: %s", fail_shot.name, err)
    raise PostMayBeLiveError(f"{kind} composer did not close — see {fail_shot}")


# ---------- High-level per-action drivers ----------

def _dismiss_initial_schedule_submodal(page: Page) -> None:
    """When the Create story / Create post composer opens, Meta pops a
    'Schedule story' / 'Schedule post' SUB-modal with default date+time that
    are rarely what we want. Click its Cancel so we can drive the main
    composer's own date+time inputs instead.

    Both the sub-modal AND the main composer expose a Cancel button — so
    page-wide "first Cancel" can hit the wrong one. We locate Cancel via the
    sub-modal's heading ancestor by walking up the DOM from the heading until
    we find an ancestor that contains BOTH the heading AND a Cancel button.
    """
    title_loc = page.locator(
        'h1:has-text("Schedule story"), h1:has-text("Schedule post"), '
        'div[role="heading"]:has-text("Schedule story"), '
        'div[role="heading"]:has-text("Schedule post")'
    )
    appeared = False
    for _ in range(20):
        if title_loc.count():
            appeared = True
            break
        page.wait_for_timeout(POLL_FAST_MS)

    if not appeared:
        logger.debug("No initial schedule sub-modal appeared — proceeding.")
        return

    # Walk up from the heading to find a panel that contains a Cancel button.
    # This guarantees we click the sub-modal's Cancel, not the main composer's.
    js = r"""
() => {
    const titles = [
        ...document.querySelectorAll('h1, [role="heading"], div'),
    ].filter(el => {
        const t = (el.innerText || '').trim();
        return t === 'Schedule story' || t === 'Schedule post';
    });
    if (!titles.length) return false;
    let node = titles[0];
    for (let depth = 0; depth < 30 && node; depth++) {
        const cancel = [...(node.querySelectorAll ? node.querySelectorAll('div[role="button"], button') : [])]
            .find(b => (b.innerText || '').trim() === 'Cancel');
        if (cancel) {
            cancel.click();
            return true;
        }
        node = node.parentElement;
    }
    return false;
}
"""
    clicked = False
    try:
        clicked = bool(page.evaluate(js))
    except Exception as err:
        logger.debug("Sub-modal Cancel via JS failed: %s", err)

    if not clicked:
        # Fallback: Escape (the sub-modal has no unsaved input so no discard
        # prompt fires).
        try:
            page.keyboard.press("Escape")
        except Exception:
            pass
    page.wait_for_timeout(MENU_ITEM_MS)

    # Confirm the sub-modal really went away.
    for _ in range(15):
        if title_loc.count() == 0:
            logger.debug("✅ Schedule sub-modal dismissed.")
            return
        page.wait_for_timeout(POLL_FAST_MS)
    logger.warning("⚠️ Schedule sub-modal still present after dismissal attempt.")


# Date+time sets each composer mounts: the story one per platform (Facebook,
# Instagram), the post one for both.
STORY_DATE_TIME_SETS = 2
POST_DATE_TIME_SETS = 1

# The fields render after the upload's re-layout, which a slow Meta load stretches.
_DATE_FIELDS_TIMEOUT_MS = 30000

_DATE_INPUT_SELECTOR = 'input[placeholder="mm/dd/yyyy"]'
_TIME_INPUT_SELECTORS = tuple(
    f'input[aria-label="{name}"]' for name in ("hours", "minutes", "meridiem")
)


def _wait_date_time_fields(page: Page, sets: int) -> tuple[int, int]:
    """Wait for ``sets`` date inputs and time triplets; return both counts.

    Raises ``RuntimeError`` when they do not mount: a composer scheduled without
    them creates nothing on the target day.
    """
    selectors = (_DATE_INPUT_SELECTOR, *_TIME_INPUT_SELECTORS)
    n_dates = n_times = 0
    for _ in range(_DATE_FIELDS_TIMEOUT_MS // POLL_MS):
        n_dates, *per_part = [page.locator(sel).count() for sel in selectors]
        n_times = min(per_part)
        if n_dates >= sets and n_times >= sets:
            return n_dates, n_times
        page.wait_for_timeout(POLL_MS)
    raise RuntimeError(
        f"Date/time fields did not mount within {_DATE_FIELDS_TIMEOUT_MS // 1000}s: "
        f"expected {sets} set(s), found {n_dates} date input(s) and "
        f"{n_times} time triplet(s)."
    )


# A date input takes "MM/DD/YYYY" but reads back as Meta renders it ("Jan 5, 2027").
_DATE_READ_BACK_FORMATS = ("%b %d, %Y", "%m/%d/%Y")


def _read_date(value: str) -> Optional[date]:
    """The date a date input shows, or ``None`` when it is not a known format."""
    for fmt in _DATE_READ_BACK_FORMATS:
        try:
            return datetime.strptime(value, fmt).date()
        except ValueError:
            continue
    return None


def _check_dates_read_back(page: Page, target: date) -> None:
    """Raise ``RuntimeError`` unless every date input reads ``target``."""
    date_inputs = page.locator(_DATE_INPUT_SELECTOR)
    for i in range(date_inputs.count()):
        value = (date_inputs.nth(i).input_value(timeout=4000) or "").strip()
        if _read_date(value) != target:
            raise RuntimeError(
                f"Date input #{i} reads {value!r} after filling, expected {target.isoformat()}."
            )


def _set_all_visible_date_time(
    page: Page,
    target: date,
    hour: int,
    minute: int,
    *,
    sets: int,
) -> None:
    """Update every visible date+time input set on the open composer.

    Raises ``RuntimeError`` when fewer than ``sets`` sets mount or a date input
    does not read the target date afterwards, so the caller never clicks Schedule
    on a composer holding the wrong date.

    Confirmed via DOM probe: Meta uses real <input type="text"> elements
    (not button-styled divs). The shape per "set" is:

    - 1 date input: ``placeholder="mm/dd/yyyy"`` — fill with "MM/DD/YYYY".
    - 3 time inputs (split): ``aria-label="hours"``, ``aria-label="minutes"``,
      ``aria-label="meridiem"`` — fill with "H" (1-12), "MM", "AM" or "PM".

    The story composer surfaces 2 sets (Facebook + Instagram); the post
    composer surfaces 1 set (only after 'Set date and time' is on).
    """
    try:
        page.get_by_text(SCHEDULE_TEXT_RE).last.scroll_into_view_if_needed(timeout=2000)
        page.wait_for_timeout(CLICK_SETTLE_MS)
    except Exception:
        pass

    n_dates, n_hours = _wait_date_time_fields(page, sets)

    # Date inputs.
    date_inputs = page.locator(_DATE_INPUT_SELECTOR)
    date_str = f"{target.month:02d}/{target.day:02d}/{target.year}"
    for i in range(n_dates):
        try:
            fill_input(page, date_inputs.nth(i), date_str)
            page.keyboard.press("Tab")  # confirm value
            page.wait_for_timeout(POLL_FAST_MS)
        except Exception as err:
            logger.warning("⚠️ Could not set date input #%d: %s", i, err)

    # Time inputs come in triplets (hours/minutes/meridiem) per platform.
    hours, minutes, meridiems = (page.locator(sel) for sel in _TIME_INPUT_SELECTORS)
    h12 = hour % 12 or 12
    mer = "AM" if hour < 12 else "PM"
    for i in range(n_hours):
        try:
            fill_input(page, hours.nth(i), str(h12))
            fill_input(page, minutes.nth(i), f"{minute:02d}")
            fill_input(page, meridiems.nth(i), mer)
            page.keyboard.press("Tab")
            page.wait_for_timeout(POLL_FAST_MS)
        except Exception as err:
            logger.warning("⚠️ Could not set time triplet #%d: %s", i, err)

    _check_dates_read_back(page, target)
    logger.info(
        "🕒 Updated %d date input(s) and %d time triplet(s) → %s %d:%02d %s",
        n_dates, n_hours, date_str, h12, minute, mer,
    )


# ---------- Reels composer ----------
#
# The Reels composer driver ("Create reel" in the day's
# Schedule ▾ menu, the only path that accepts vertical 9:16 video) lives in
# ``instagram_reels.py``: it is a self-contained full-page
# wizard flow with its own dozen-function lifecycle that shares nothing with
# the feed-post/story driver below beyond the page session and ``fill_input``.
# Consumed by ``tools/planning/videos/videos_instagram.py``, not by this module.


def schedule_story(
    session: InstagramSession,
    cfg: dict,
    row: IgRow,
    story: PostPayload,
    *,
    dry_run: bool,
) -> str:
    """Open the day's Schedule menu → Schedule story → close sub-modal →
    upload image → set date+time → Schedule.

    Both Facebook story and Instagram story are default-checked in the main
    composer (image 8); we leave the share-to selection alone.
    """
    page = session.page
    label = row.day_title
    open_day_schedule_menu(page, row.day, "Schedule story")
    _dismiss_initial_schedule_submodal(page)
    upload_files(page, story.image_paths)
    _set_all_visible_date_time(
        page, row.day, cfg["story_hour_local"], cfg["story_minute_local"],
        sets=STORY_DATE_TIME_SETS,
    )

    out_dir = results_dir("instagram")
    out_dir.mkdir(parents=True, exist_ok=True)

    if dry_run:
        shot = out_dir / f"{label}-story-dryrun.png"
        page.screenshot(path=str(shot), full_page=False)
        logger.info("✅ DRY-RUN %s story: composer ready, screenshot → %s", label, shot)
        cancel_composer(page)
        return "story:DRY-OK"

    # Story composer's primary action: 'Schedule' (greys out 'Share now').
    _submit_schedule(page, cfg["feed_url"], kind="Story",
                     fail_shot=out_dir / f"{label}-story-FAIL.png")
    page.wait_for_timeout(COMPOSER_SETTLE_MS)
    logger.info("✅ LIVE %s story scheduled", label)
    return "story:LIVE"


def schedule_post(
    session: InstagramSession,
    cfg: dict,
    row: IgRow,
    post: PostPayload,
    *,
    dry_run: bool,
) -> str:
    """Open the day's Schedule menu → Schedule post → close sub-modal →
    upload → caption → ensure 'Set date and time' on → set date/time →
    Schedule.
    """
    page = session.page
    label = row.day_title
    open_day_schedule_menu(page, row.day, "Schedule post")
    _dismiss_initial_schedule_submodal(page)
    upload_files(page, post.image_paths)
    fill_post_text(page, post.caption)
    _ensure_set_date_toggle_on(page)
    _set_all_visible_date_time(
        page, row.day, cfg["post_hour_local"], cfg["post_minute_local"],
        sets=POST_DATE_TIME_SETS,
    )

    out_dir = results_dir("instagram")
    out_dir.mkdir(parents=True, exist_ok=True)

    if dry_run:
        shot = out_dir / f"{label}-post-dryrun.png"
        page.screenshot(path=str(shot), full_page=False)
        logger.info(
            "✅ DRY-RUN %s post: %d image(s), %d-char caption — screenshot → %s",
            label, len(post.image_paths), len(post.caption), shot,
        )
        cancel_composer(page)
        return "post:DRY-OK"

    _submit_schedule(page, cfg["feed_url"], kind="Post",
                     fail_shot=out_dir / f"{label}-post-FAIL.png")
    page.wait_for_timeout(COMPOSER_SETTLE_MS)
    logger.info("✅ LIVE %s post scheduled (%d image(s))", label, len(post.image_paths))
    return "post:LIVE"


# ---------- Main ----------

def parse_args() -> argparse.Namespace:
    return build_scheduler_parser(
        "Schedule Instagram + Facebook content via the Meta planner.",
        all_wip_help=("Schedule every WIP-IG row in the editorial DB, no date filter "
                         "(supports multi-week planning runs)."),
        dry_run_help="Walk the flow up to Schedule; do NOT submit.",
        live_help="Actually click Save/Schedule.",
        force_help="Schedule even if link IG is already populated.",
    ).parse_args()


def _resolve_plans(notion, cfg: dict, rows: list[IgRow]
                   ) -> tuple[list[tuple[IgRow, PostPayload, PostPayload]], list[dict]]:
    """Each row with its story and post payloads, plus a FAIL result for every row that did not resolve."""
    plans: list[tuple[IgRow, PostPayload, PostPayload]] = []
    results: list[dict] = []
    for row in rows:
        try:
            story = resolve_story_payload(notion, cfg, row)
            post = resolve_post_payload(notion, cfg, row)
        except (RuntimeError, FileNotFoundError) as err:
            logger.error("❌ %s payload resolution failed: %s", row.day_title, err)
            results.append({"day": row.day_title, "status": RowStatus.FAIL, "detail": f"payload resolution: {err}"})
            continue
        logger.info(
            "🖼️ %s: story=1 image, post=%d image(s), caption=%d chars",
            row.day_title, len(post.image_paths), len(post.caption),
        )
        plans.append((row, story, post))
    return plans, results


def _run_leg(
    session: InstagramSession,
    cfg: dict,
    row: IgRow,
    leg: str,
    run: Callable[[], str],
    *,
    ok: RowStatus,
) -> tuple[str, RowStatus]:
    """Run one leg (story or post) from the planner; returns its status text and outcome."""
    return_to_planner(session.page, cfg["feed_url"])
    try:
        return run(), ok
    except PostMayBeLiveError as err:
        shot = session.screenshot_failure(f"{row.day_title}-{leg}-unconfirmed")
        logger.error(
            "❓ %s %s unconfirmed — it may be scheduled, check the Planner before re-running "
            "(WIP-IG stays ticked): %s (screenshot %s)", row.day_title, leg, err, shot,
        )
        # No Cancel: it could abort a submit Meta is still processing.
        return_to_planner(session.page, cfg["feed_url"])
        return (f"{leg}:UNCONFIRMED(may be scheduled, check the Planner before re-running: {err})",
                RowStatus.UNCONFIRMED)
    except (RuntimeError, PWTimeoutError) as err:
        shot = session.screenshot_failure(f"{row.day_title}-{leg}-error")
        logger.error("❌ %s %s failed: %s (screenshot %s)", row.day_title, leg, err, shot)
        cancel_composer(session.page)
        return_to_planner(session.page, cfg["feed_url"])
        return f"{leg}:FAIL({err})", RowStatus.FAIL


def main() -> tuple[int, list[dict]]:
    args = parse_args()
    configure_logger("instagram_schedule", debug=args.debug)
    cfg = load_instagram_config()

    scope = resolve_scope(args, cfg, wip_label="WIP-IG", log=logger)
    if scope is None:
        return 2, []
    dry_run = scope.dry_run
    target_days = scope.target_days

    notion = notion_or_none(load_notion_token(), log=logger)
    if notion is None:
        return 3, []

    db_id = format_database_id(cfg["editorial_db_id"])
    rows = fetch_wip_ig_rows(notion, db_id, cfg["editorial_columns"], target_days, logger=logger)
    if not rows:
        logger.warning("⚠️ No WIP-IG rows in target range. Nothing to do.")
        return 0, []

    logger.info("📋 %d in-scope row(s):", len(rows))
    for r in rows:
        logger.info("   - %s (page=%s, thread=%s, link IG=%s)",
                    r.day_title, r.page_id, r.thread_ig, r.existing_post_url or "(empty)")

    rows = drop_already_scheduled(rows, force=args.force, link_label="IG", log=logger)
    if not rows:
        logger.info("ℹ️ Nothing left to schedule after dedup. Done.")
        return 0, []

    # Pre-resolve payloads BEFORE launching Chrome — fail fast on missing files.
    plans, results = _resolve_plans(notion, cfg, rows)

    if not plans:
        logger.warning("⚠️ All rows failed payload resolution. Nothing to do.")
        return 11, results

    statuses: list[str] = []
    with InstagramSession(cfg) as session:
        try:
            session.goto_with_login_check(cfg["feed_url"])
        except LoginRequiredError as err:
            logger.error("❌ %s", err)
            for row, _, _ in plans:
                results.append({"day": row.day_title, "status": RowStatus.LOGIN_REQUIRED, "detail": str(err)})
            return 4, results
        # Let the planner SPA fully mount.
        session.page.wait_for_timeout(PLANNER_MOUNT_MS)
        # Dismiss any first-load upsell modal (e.g. 'Get Meta Verified').
        dismiss_meta_verified_modal(session.page)
        session.page.wait_for_timeout(CLICK_SETTLE_MS)

        for row, story, post in plans:
            day_statuses: list[str] = []
            legs: list[RowStatus] = []
            leg_ok = RowStatus.DRY if dry_run else RowStatus.LIVE
            for leg, payload, schedule in (
                ("story", story, schedule_story), ("post", post, schedule_post),
            ):
                status_text, outcome = _run_leg(
                    session, cfg, row, leg,
                    lambda: schedule(session, cfg, row, payload, dry_run=dry_run),
                    ok=leg_ok,
                )
                day_statuses.append(status_text)
                legs.append(outcome)

            line = f"{row.day_title}: " + ", ".join(day_statuses)
            statuses.append(line)

            row_status = derive_row_status(legs, dry_run)
            results.append({"day": row.day_title, "status": row_status, "detail": ", ".join(day_statuses)})

            # Untick WIP IG only on a fully-successful LIVE day (both story+post).
            if row_status is RowStatus.LIVE:
                untick_wip(notion, row.page_id, cfg["editorial_columns"],
                           day_title=row.day_title, wip_label="WIP-IG", log=logger)

    logger.info("══════════ Summary ══════════")
    for s in statuses:
        logger.info("   %s", s)
    failed = [r for r in results if is_failure(r["status"])]
    return (0 if not failed else 11), results


if __name__ == "__main__":
    raise SystemExit(main()[0])

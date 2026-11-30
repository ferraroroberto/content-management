"""Weekly cross-platform video orchestrator.

Schedules the weekly video clip across LinkedIn, Instagram, Twitter, and
Threads at 19:00 Europe/Madrid on the editorial row's date. Substack is
deliberately NOT in this orchestrator — it is posted by the daily Substack
pipeline as a branch on video days (no native scheduler).

Reads editorial rows where ``Work in Progress Video`` is checked, follows
each row's per-platform ``clip <P>(v)`` relations to the shared clip page,
and dispatches to one ``planning.videos.videos_<P>`` driver per platform.
The clip page is fetched once per row; its ``Text`` property feeds IG/TW/TH/SB
captions, and its page body feeds the LinkedIn long caption.

The ``Work in Progress Video`` checkbox is unticked **only** when all four
scheduled platforms succeed AND ``link SB(v)`` is populated by the daily
Substack pipeline. Re-runnable: a second invocation after Substack posts
will skip the already-scheduled four (idempotent via ``link <P>(v)``
presence, or via the tag-along ledger for platforms that have no such
column — see ``planning.videos.videos_ledger``) and just untick.

CLI:
    python -m tools.planning.videos.schedule_videos_posts \\
        [--week-start YYYY-MM-DD]
        [--date YYYYMMDD]
        [--all-wip]             # every WIP-Video row, no date filter
        [--dry-run | --live]
        [--force]               # schedule even if already marked scheduled
        [--debug]
        [--skip-li] [--skip-ig] [--skip-tw] [--skip-th]
"""

from __future__ import annotations

import argparse
import logging
import sys
from datetime import date
from pathlib import Path
from typing import Optional

sys.path.append(str(Path(__file__).parents[3]))
from tools.planning._dates import date_to_day_title  # noqa: E402
from tools.planning._scheduler_main import (  # noqa: E402
    build_scheduler_parser,
    notion_or_none,
    resolve_scope,
    untick_wip,
)
from tools.planning._wip_rows import iter_wip_pages  # noqa: E402
from tools.planning.row_outcome import RowStatus, derive_row_status, is_failure  # noqa: E402
from tools.planning.videos.videos_ledger import TagAlongLedger  # noqa: E402
from tools.planning.videos.videos_session import (  # noqa: E402
    ClipPayload,
    VideoRow,
    configure_logger,
    load_clip_payload,
    load_notion_token,
    load_videos_config,
)
from tools.reporting.notion.editorial import (  # noqa: E402
    set_field,
)
from tools.reporting.notion.notion_update import format_database_id  # noqa: E402

logger = logging.getLogger("videos_schedule")

PLATFORMS_SCHEDULED = ("li", "ig", "tw", "th")  # SB is owned by the daily Substack pipeline.
# Platforms that don't have their own ``clip <P>(v)`` column on the editorial DB.
# They are in scope whenever ANY of the other platforms' clip relations is
# populated (i.e. the row has a video planned at all). The shared clip page
# resolves identically regardless of which relation it was followed through.
# Having no column of their own also means no ``link <P>(v)`` to hold the
# idempotency sentinel, so their "already scheduled" marker lives off-column in
# ``planning.videos.videos_ledger`` instead.
PLATFORMS_TAG_ALONG = frozenset({"th"})


class _RowState:
    """In-memory view of one editorial row across the four scheduled platforms.

    Tracks per-platform whether the row is in scope (clip relation
    populated), already scheduled (post URL non-empty), and the result the
    driver returned. Aggregates into a single per-row status the orchestrator
    surfaces in its summary list.
    """

    def __init__(self, page_id: str, day: date, payload: ClipPayload,
                 link_status: dict, in_scope: dict):
        self.page_id = page_id
        self.day = day
        self.payload = payload
        # Per-platform existing link (None = empty, str = already populated).
        self.link_status: dict[str, Optional[str]] = link_status
        # Per-platform in-scope flag (True = clip relation populated for that platform).
        self.in_scope: dict[str, bool] = in_scope
        # Filled by drivers post-run.
        self.driver_status: dict[str, str] = {}  # platform -> a RowStatus value
        self.driver_detail: dict[str, str] = {}
        self.crashes: list[str] = []  # one note per driver that crashed on this row

    @property
    def day_title(self) -> str:
        return date_to_day_title(self.day)


def fetch_wip_video_rows(notion, db_id: str, video_cols: dict,
                         days: Optional[list[date]], clip_cols: dict) -> list[_RowState]:
    """Query the editorial DB for WIP-Video rows in scope.

    If ``days`` is None, returns every WIP-Video row (``--all-wip`` mode).
    Otherwise filters by title-equals for each target day. For each in-scope
    row, follows the first populated ``clip <P>(v)`` relation, resolves the
    shared clip page once, and returns a ``_RowState`` ready to be dispatched.
    Rows whose clip payload fails to resolve (missing clip relation, missing
    .mp4, etc.) are returned with ``payload=None``-style sentinels so the
    orchestrator can surface them as FAIL in the summary.
    """
    rows: list[_RowState] = []
    for r, row_day in iter_wip_pages(
        notion, db_id,
        wip_col=video_cols["wip_checkbox"],
        title_col=video_cols["title_day"],
        days=days,
        logger=logger,
    ):
        # In-scope per platform = the platform-specific clip relation is set,
        # OR the platform is a "tag-along" (no per-platform column on the DB)
        # and ANY other platform's clip relation is populated.
        props = r.get("properties", {})
        in_scope: dict[str, bool] = {}
        any_clip_populated = False
        for p in PLATFORMS_SCHEDULED:
            col = video_cols.get(f"clip_rel_{p}")
            rels = props.get(col, {}).get("relation", []) or [] if col else []
            in_scope[p] = bool(rels)
            if rels:
                any_clip_populated = True
        for p in PLATFORMS_TAG_ALONG:
            if not in_scope.get(p):
                in_scope[p] = any_clip_populated

        # Existing link <P>(v) per platform — drives idempotency.
        link_status: dict[str, Optional[str]] = {}
        for p in PLATFORMS_SCHEDULED + ("sb",):
            col = video_cols.get(f"post_url_{p}")
            if not col:
                link_status[p] = None
                continue
            url_obj = props.get(col, {})
            link_status[p] = url_obj.get("url") if url_obj.get("type") == "url" else None

        # Resolve the shared clip payload via the first populated relation.
        try:
            payload = load_clip_payload(notion, r, video_cols, clip_cols)
        except (RuntimeError, FileNotFoundError) as err:
            logger.error(
                "❌ %s: clip payload resolution failed: %s",
                date_to_day_title(row_day), err,
            )
            # Surface as a state with empty payload so summary shows FAIL.
            state = _RowState(
                page_id=r["id"], day=row_day,
                payload=ClipPayload(
                    title="(unresolved)",
                    video_path=Path(""),
                    caption_short="",
                    caption_long="",
                ),
                link_status=link_status,
                in_scope=in_scope,
            )
            for p in PLATFORMS_SCHEDULED:
                state.driver_status[p] = RowStatus.FAIL
                state.driver_detail[p] = f"payload resolution: {err}"
            rows.append(state)
            continue

        rows.append(_RowState(
            page_id=r["id"], day=row_day, payload=payload,
            link_status=link_status, in_scope=in_scope,
        ))

    rows.sort(key=lambda r: r.day)
    return rows


def _rows_for_platform(rows: list[_RowState], platform: str, force: bool,
                       ledger: TagAlongLedger) -> list:
    """Filter rows to those eligible for the given platform.

    Eligible = clip relation populated for that platform AND not already
    scheduled (per ``link <P>(v)``, or per the tag-along ledger for platforms
    that have no such column) — unless ``--force``. Already-failed
    (payload-failed) rows are excluded since they have nothing to schedule.
    """
    eligible = []
    for row in rows:
        if row.driver_status.get(platform) == RowStatus.FAIL:
            continue
        if not row.in_scope.get(platform):
            row.driver_status[platform] = RowStatus.SKIP
            row.driver_detail[platform] = f"clip {platform.upper()}(v) not set"
            continue
        if row.link_status.get(platform) and not force:
            row.driver_status[platform] = RowStatus.SKIP
            row.driver_detail[platform] = f"link {platform.upper()}(v) already populated"
            continue
        if (platform in PLATFORMS_TAG_ALONG and not force
                and ledger.is_scheduled(platform, row.day_title)):
            at = ledger.recorded_at(platform, row.day_title) or "an earlier run"
            row.driver_status[platform] = RowStatus.SKIP
            row.driver_detail[platform] = (
                f"{platform.upper()} already scheduled in a prior run "
                f"(tag-along ledger, {at})"
            )
            logger.info(
                "⏭️  %s: %s already scheduled on %s (tag-along ledger) — not re-posting.",
                row.day_title, platform.upper(), at,
            )
            continue
        eligible.append(VideoRow(
            page_id=row.page_id,
            day=row.day,
            payload=row.payload,
            existing_post_url=row.link_status.get(platform),
        ))
    return eligible


def _record_driver_results(rows: list[_RowState], platform: str, driver_results: list[dict]) -> None:
    """Merge a driver's per-row results back into the row state."""
    by_day = {r.day_title: r for r in rows}
    for entry in driver_results:
        day = entry["day"]
        state = by_day.get(day)
        if state is None:
            continue
        state.driver_status[platform] = entry["status"]
        state.driver_detail[platform] = entry.get("detail", "")


def _aggregate_row_status(state: _RowState, dry_run: bool) -> tuple[str, str]:
    """Aggregate per-platform results into one row-level status + detail.

    Returns (status, detail); the status comes from ``derive_row_status``.
    """
    statuses = [state.driver_status.get(p, RowStatus.SKIP) for p in PLATFORMS_SCHEDULED]
    parts = [f"{p.upper()}:{s}" for p, s in zip(PLATFORMS_SCHEDULED, statuses)]
    detail = " — ".join([", ".join(parts), *state.crashes])
    return derive_row_status(statuses, dry_run).value, detail


def _maybe_untick_wip(notion, video_cols: dict, state: _RowState, dry_run: bool,
                      ledger: TagAlongLedger) -> tuple[str, str]:
    """Untick Work-in-Progress-Video iff every scheduled platform is OK AND
    link SB is populated.

    "OK" per platform is one of:
      * LIVE                          (just scheduled this run)
      * SKIP with link populated      (idempotent skip — already scheduled in a prior run)
      * SKIP with a tag-along ledger entry (same, for platforms with no link column)
      * SKIP with platform out-of-scope (clip relation deliberately empty)

    SKIP via a ``--skip-<P>`` flag does NOT count — the platform genuinely
    hasn't been scheduled and WIP-Vd must stay checked so the user can
    re-run later. FAIL / LOGIN-REQUIRED also block the untick.

    Tag-along platforms (no ``post_url_<P>`` column on the editorial DB —
    currently TH) carry their idempotency marker off-column in the ledger. The ledger is consulted rather than the SKIP *reason*, so a
    recovery run passing ``--skip-th`` to avoid re-posting still unticks when
    a prior run genuinely scheduled TH — and still keeps WIP-Vd checked when
    it did not.

    Returns ``(action, reason)`` so the end-of-run summary can name the
    WIP-Vd outcome per row. Actions:
      * "unticked"      — checkbox cleared in Notion this run
      * "kept-checked"  — gate blocked the untick (reason names the gate)
      * "untick-failed" — gate passed but Notion write raised
      * "dry-run"       — dry-run mode, no change attempted
    """
    if dry_run:
        return "dry-run", "dry-run mode"

    for p in PLATFORMS_SCHEDULED:
        s = state.driver_status.get(p, "")
        if s == RowStatus.LIVE:
            continue
        if s == RowStatus.SKIP and state.link_status.get(p):
            continue  # idempotent skip
        if (s == RowStatus.SKIP and p in PLATFORMS_TAG_ALONG
                and ledger.is_scheduled(p, state.day_title)):
            logger.info(
                "🧾 %s: %s has no link column but the tag-along ledger records it "
                "as scheduled on %s — counting it as done.",
                state.day_title, p.upper(),
                ledger.recorded_at(p, state.day_title) or "an earlier run",
            )
            continue  # idempotent skip, ledger-backed
        if s == RowStatus.SKIP and not state.in_scope.get(p):
            continue  # out of scope, user opted out
        logger.info(
            "⏳ %s: keeping WIP-Vd checked — %s status is %r (not LIVE / idempotent-skip / out-of-scope).",
            state.day_title, p.upper(), s,
        )
        return "kept-checked", f"{p.upper()}={s or 'MISSING'} (not LIVE / idempotent-skip / out-of-scope)"

    sb_link = state.link_status.get("sb")
    if not sb_link:
        logger.info(
            "⏳ %s: all scheduled platforms OK but link SB not yet populated — "
            "leaving WIP-Vd checked. Daily Substack pipeline will close the loop.",
            state.day_title,
        )
        return "kept-checked", "link SB(v) empty — waiting for daily Substack pipeline"

    err = untick_wip(notion, state.page_id, video_cols,
                     day_title=state.day_title, wip_label="WIP-Video", log=logger)
    if err is not None:
        return "untick-failed", f"Notion write raised: {err}"
    return "unticked", "all platforms OK and link SB(v) populated"


def _set_post_url(notion, page_id: str, video_cols: dict, platform: str,
                  url: str, day_title: str) -> None:
    """Write a per-platform link <P>(v) so re-runs skip this platform."""
    role = f"post_url_{platform}"
    try:
        set_field(notion, page_id, role, url, video_cols, "url")
        logger.debug("🔗 %s: %s set to %s", day_title, role, url)
    except Exception as err:
        logger.warning(
            "⚠️ %s: scheduled OK on %s but could not write %s: %s",
            day_title, platform.upper(), role, err,
        )


def _scheduled_sentinel(platform: str, day_title: str) -> str:
    """Sentinel URL written into link <P>(v) so re-runs skip already-scheduled platforms.

    The data-collection pipeline (``tools/reporting/social_client``) will overwrite
    with the real post URL once the scheduled post goes live. The sentinel
    is a real-looking URL so Notion's url-field validation accepts it.
    """
    return f"https://scheduled.local/{platform}/{day_title}"


def parse_args() -> argparse.Namespace:
    p = build_scheduler_parser(
        "Schedule the weekly video clip across LinkedIn / Instagram / Twitter / Threads.",
        all_wip_help="Schedule every WIP-Video row, no date filter.",
        dry_run_help="Walk each platform's flow up to Schedule; do NOT submit.",
        live_help="Actually schedule on every platform.",
        force_help=("Schedule even if already marked scheduled (link <P>(v) "
                    "populated, or a tag-along ledger entry)."),
    )
    p.add_argument("--skip-li", action="store_true")
    p.add_argument("--skip-ig", action="store_true")
    p.add_argument("--skip-tw", action="store_true")
    p.add_argument("--skip-th", action="store_true")
    return p.parse_args()


def _configure_loggers(debug: bool) -> None:
    # Configure every videos-side logger up front so per-driver log lines
    # propagate (the bare ``getLogger`` calls inside videos_<P>.py inherit
    # whatever the first ``setup_logger`` configured for the root).
    for name in (
        "videos_schedule",
        "videos_session",
        "videos_linkedin",
        "videos_instagram",
        "videos_twitter",
        "videos_threads",
        # upload_files (planning.instagram.instagram_upload) and the
        # Meta-toast / debug helpers in planning.instagram.schedule_instagram_posts
        # log to the "instagram_schedule" logger. Without this line, every 📤 Leg N
        # DEBUG message and every dump_upload_debug screenshot path
        # disappears during a videos run — which is exactly when we need
        # them.
        "instagram_schedule",
        # The LinkedIn schedule dialog, finalize and upload wait log to
        # "linkedin_composer"; without it their INFO lines are dropped.
        "linkedin_composer",
    ):
        configure_logger(name, debug=debug)


def _log_in_scope_rows(rows: list[_RowState]) -> None:
    logger.info("📋 %d in-scope row(s):", len(rows))
    for r in rows:
        scope_summary = " ".join(
            f"{p.upper()}:{'✓' if r.in_scope[p] else '✗'}"
            for p in PLATFORMS_SCHEDULED
        )
        link_summary = " ".join(
            f"{p.upper()}={'set' if r.link_status.get(p) else 'empty'}"
            for p in PLATFORMS_SCHEDULED + ("sb",)
        )
        logger.info("   - %s scope=[%s] links=[%s]",
                    r.day_title, scope_summary, link_summary)


def _mark_skipped(rows: list[_RowState], platform: str, ledger: TagAlongLedger) -> None:
    """Record SKIP for every row on a platform turned off by its --skip-* flag."""
    for state in rows:
        state.driver_status[platform] = RowStatus.SKIP
        state.driver_detail[platform] = "platform skipped via --skip-* flag"
        if (platform in PLATFORMS_TAG_ALONG
                and ledger.is_scheduled(platform, state.day_title)):
            # Same SKIP status, materially different meaning: the flag
            # suppressed a run a *prior* run had already done. Say so
            # here — the untick decision below acts on it, and without
            # this line the log gives no hint why WIP-Vd cleared on a
            # platform that visibly did nothing this run.
            logger.info(
                "🧾 %s: %s was skipped by the flag, but the tag-along ledger "
                "records it as scheduled on %s.",
                state.day_title, platform.upper(),
                ledger.recorded_at(platform, state.day_title) or "an earlier run",
            )


def _run_driver(platform: str, eligible: list[_RowState], cfg: dict, *, dry_run: bool) -> Optional[list[dict]]:
    """Run one platform's driver (each opens its own browser session); None for an unknown platform."""
    if platform == "li":
        from tools.planning.videos.videos_linkedin import run as run_li
        return run_li(eligible, cfg, dry_run=dry_run)
    elif platform == "ig":
        from tools.planning.videos.videos_instagram import run as run_ig
        return run_ig(eligible, cfg, dry_run=dry_run)
    elif platform == "tw":
        from tools.planning.videos.videos_twitter import run as run_tw
        return run_tw(eligible, cfg, dry_run=dry_run)
    elif platform == "th":
        from tools.planning.videos.videos_threads import run as run_th
        return run_th(eligible, cfg, dry_run=dry_run)
    return None


def _record_driver_crash(rows: list[_RowState], platform: str, eligible: list,
                         err: Exception) -> None:
    """Mark every row handed to a crashed driver as FAIL, naming the error.

    A driver that raises returns no results, so a row it had already scheduled
    cannot be told apart from one it never reached; the note says so.
    """
    label = platform.upper()
    days = {row.day_title for row in eligible}
    logger.exception(
        "❌ %s driver crashed on row(s) %s — continuing to the next platform.",
        label, ", ".join(sorted(days)),
    )
    first_line = (str(err).strip().splitlines() or [""])[0]
    note = (f"{label} driver crashed, scheduling not confirmed (check {label} before "
            f"re-running): {type(err).__name__}: {first_line}")
    for state in rows:
        if state.day_title in days:
            state.driver_status[platform] = RowStatus.FAIL
            state.driver_detail[platform] = note
            state.crashes.append(note)


def _mark_live_rows_scheduled(notion, cfg: dict, rows: list[_RowState], platform: str,
                              driver_results: list[dict], ledger: TagAlongLedger) -> None:
    for entry in driver_results:
        if entry["status"] != RowStatus.LIVE:
            continue
        # Find the matching state.
        state = next((s for s in rows if s.day_title == entry["day"]), None)
        if state is None:
            continue
        if platform in PLATFORMS_TAG_ALONG:
            ledger.record(platform, state.day_title,
                          detail=entry.get("detail", ""))
            continue
        sentinel = _scheduled_sentinel(platform, state.day_title)
        _set_post_url(notion, state.page_id, cfg["editorial_columns"],
                      platform, sentinel, state.day_title)
        state.link_status[platform] = sentinel


def _refresh_sb_link(notion, cfg: dict, state: _RowState) -> None:
    # Re-read link SB(v) before deciding untick — daily SB pipeline may
    # have run concurrently.
    try:
        page = notion.pages.retrieve(page_id=state.page_id)
        sb_col = cfg["editorial_columns"].get("post_url_sb")
        if sb_col:
            sb_prop = page.get("properties", {}).get(sb_col, {})
            if sb_prop.get("type") == "url":
                state.link_status["sb"] = sb_prop.get("url")
    except Exception as err:
        logger.warning(
            "⚠️ %s: could not re-read link SB(v) before untick decision: %s",
            state.day_title, err,
        )


def _log_summary(summary_rows: list[dict]) -> None:
    _WIP_GLYPH = {
        "unticked": "✅ unticked",
        "kept-checked": "⏳ kept checked",
        "untick-failed": "⚠️ untick failed",
        "dry-run": "🧪 dry-run",
    }
    logger.info("══════════ Summary ══════════")
    for entry in summary_rows:
        logger.info("   %s: %s | %s", entry["day"], entry["status"], entry["detail"])
        glyph = _WIP_GLYPH.get(entry["wip_action"], entry["wip_action"])
        logger.info("       WIP-Vd: %s — %s", glyph, entry["wip_reason"])


def main() -> tuple[int, list[dict]]:
    args = parse_args()
    _configure_loggers(args.debug)
    cfg = load_videos_config()

    scope = resolve_scope(args, cfg, wip_label="WIP-Video", log=logger)
    if scope is None:
        return 2, []
    dry_run = scope.dry_run
    target_days = scope.target_days

    notion = notion_or_none(load_notion_token(), log=logger)
    if notion is None:
        return 3, []

    db_id = format_database_id(cfg["editorial_db_id"])
    rows = fetch_wip_video_rows(notion, db_id, cfg["editorial_columns"],
                                target_days, cfg["clip_columns"])
    if not rows:
        logger.warning("⚠️ No WIP-Video rows in target range. Nothing to do.")
        return 0, []

    _log_in_scope_rows(rows)

    # Pre-compute eligibility per platform (so we don't waste a session if 0 rows).
    skip = {"li": args.skip_li, "ig": args.skip_ig, "tw": args.skip_tw, "th": args.skip_th}

    # Off-column idempotency for platforms with no ``link <P>(v)`` column.
    ledger = TagAlongLedger()

    # Dispatch per platform. Each driver opens its own browser session.
    for platform in PLATFORMS_SCHEDULED:
        if skip[platform]:
            logger.info("⏭️  Skipping %s (per --skip-%s).", platform.upper(), platform)
            _mark_skipped(rows, platform, ledger)
            continue

        eligible = _rows_for_platform(rows, platform, force=args.force, ledger=ledger)
        if not eligible:
            logger.info("ℹ️  %s: no eligible rows after filtering.", platform.upper())
            continue

        logger.info("━━━━━━━━━━ %s: %d row(s) ━━━━━━━━━━", platform.upper(), len(eligible))
        try:
            driver_results = _run_driver(platform, eligible, cfg, dry_run=dry_run)
        except Exception as err:  # noqa: BLE001 — one platform's crash must not skip the rest
            _record_driver_crash(rows, platform, eligible, err)
            continue
        if driver_results is None:
            continue

        _record_driver_results(rows, platform, driver_results)

        # Mark every LIVE row as scheduled so re-runs skip it. Ordinary
        # platforms get a sentinel in link <P>(v); tag-along platforms (TH)
        # have no such column by design — `_set_post_url` would log a
        # misleading "Role 'post_url_th' not present" warning on every
        # successful TH run — so they get a ledger entry instead.
        if not dry_run:
            _mark_live_rows_scheduled(notion, cfg, rows, platform, driver_results, ledger)

    # Aggregate + coordinate WIP-Video untick per row.
    summary_rows: list[dict] = []
    for state in rows:
        _refresh_sb_link(notion, cfg, state)

        status, detail = _aggregate_row_status(state, dry_run)
        wip_action, wip_reason = _maybe_untick_wip(
            notion, cfg["editorial_columns"], state, dry_run, ledger,
        )
        summary_rows.append({
            "day": state.day_title,
            "status": status,
            "detail": detail,
            "wip_action": wip_action,
            "wip_reason": wip_reason,
        })

    _log_summary(summary_rows)

    # SKIP-only is not a failure (e.g. --skip-* flags or all-already-scheduled).
    failed = [r for r in summary_rows if is_failure(r["status"])]
    return (0 if not failed else 11), summary_rows


if __name__ == "__main__":
    raise SystemExit(main()[0])

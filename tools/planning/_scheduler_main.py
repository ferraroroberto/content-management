"""Shared ``main()`` prelude + single-post row loop for the planning schedulers.

The Twitter, Threads, Instagram, LinkedIn and Videos schedulers each carried a
~60-line copy of the same prelude — dry-run/live resolution, the ``--all-wip``
vs ``--date`` vs ``--week-start`` target-day logic, Notion init and the
"skip rows whose link is already populated" dedup — and Twitter/Threads also
duplicated the whole attempt-row / untick / summary loop, differing only in the
platform label and the "return to start page" callback.

``build_scheduler_parser``, ``resolve_scope``, ``notion_or_none`` and
``drop_already_scheduled`` are the shared prelude every scheduler calls. ``run_single_post_scheduler`` is the
complete ``main()`` body for the one-post-per-row platforms (Twitter, Threads);
the multi-leg schedulers (Instagram story+post, LinkedIn routes, Videos
drivers) keep their own per-row loop and reuse the prelude plus ``untick_wip``,
the shared WIP-checkbox write behind each scheduler's own "day is done" gate.
"""

from __future__ import annotations

import argparse
import logging
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any, Callable, Optional

from playwright.sync_api import TimeoutError as PWTimeoutError

from common.dates import parse_day
from tools.planning._dates import parse_week_start
from tools.planning._failure import PostMayBeLiveError, attempt_row
from tools.planning._session_base import LoginRequiredError
from tools.planning.row_outcome import RowStatus, is_failure
from tools.reporting.notion.editorial import init_notion_client, set_field
from tools.reporting.notion.notion_update import format_database_id


@dataclass(frozen=True)
class RunScope:
    """Resolved run mode + target days. ``target_days`` is None for ``--all-wip``."""

    dry_run: bool
    target_days: Optional[list[date]]


def build_scheduler_parser(
    description: str,
    *,
    all_wip_help: Optional[str],
    dry_run_help: str,
    live_help: str,
    force_help: str,
) -> argparse.ArgumentParser:
    """The ``--week-start/--date/[--all-wip]/--dry-run|--live/--force/--debug``
    parser every scheduler shares (``resolve_scope`` is its only consumer).

    ``all_wip_help=None`` omits ``--all-wip`` (the clone step has no such mode).
    Callers add their own extra flags to the returned parser, then parse.
    """
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument("--week-start", type=str, default=None,
                        help="Monday of the target week (YYYY-MM-DD). Default: next Monday.")
    parser.add_argument("--date", type=str, default=None,
                        help="Single-day mode (YYYYMMDD or YYYY-MM-DD). Overrides --week-start.")
    if all_wip_help is not None:
        parser.add_argument("--all-wip", action="store_true", help=all_wip_help)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help=dry_run_help)
    mode.add_argument("--live", action="store_true", help=live_help)
    parser.add_argument("--force", action="store_true", help=force_help)
    parser.add_argument("--debug", action="store_true", help="Enable debug logging.")
    return parser


def resolve_scope(
    args: argparse.Namespace,
    cfg: dict,
    *,
    wip_label: str,
    log: logging.Logger,
) -> Optional[RunScope]:
    """Resolve dry-run/live and the target days from the parsed CLI args.

    Returns None (after logging the error) when ``--all-wip`` is combined with
    ``--date`` / ``--week-start``; callers exit with code 2.
    """
    if args.live:
        dry_run = False
    elif args.dry_run:
        dry_run = True
    else:
        dry_run = cfg.get("dry_run_default", True)

    # The clone step's parser has no --all-wip flag.
    all_wip = getattr(args, "all_wip", False)
    if all_wip and (args.date or args.week_start):
        log.error("❌ --all-wip is mutually exclusive with --date / --week-start.")
        return None

    if all_wip:
        target_days = None
        log.info("🎯 All-WIP mode: ignoring date filter, scheduling every %s row.", wip_label)
    elif args.date:
        d = parse_day(args.date)
        target_days = [d]
        log.info("🎯 Single-day mode: %s", d.isoformat())
    else:
        monday = parse_week_start(args.week_start)
        target_days = [monday + timedelta(days=i) for i in range(7)]
        log.info("🗓️  Target week: %s → %s",
                 target_days[0].isoformat(), target_days[-1].isoformat())
    return RunScope(dry_run=dry_run, target_days=target_days)


def notion_or_none(token: str, *, log: logging.Logger) -> Any:
    """Init the Notion client; log and return None when it cannot be built."""
    notion = init_notion_client(token)
    if notion is None:
        log.error("❌ Could not initialize Notion client.")
    return notion


def drop_already_scheduled(
    rows: list,
    *,
    force: bool,
    link_label: str,
    log: logging.Logger,
) -> list:
    """Drop rows whose ``existing_post_url`` is set unless ``--force``."""
    if force:
        return rows
    kept = [r for r in rows if not r.existing_post_url]
    if len(kept) != len(rows):
        log.info(
            "⏭️  Skipped %d row(s) whose link %s is already populated (use --force to override).",
            len(rows) - len(kept), link_label,
        )
    return kept


def untick_wip(
    notion: Any,
    page_id: str,
    columns: dict,
    *,
    day_title: str,
    wip_label: str,
    log: logging.Logger,
) -> Optional[Exception]:
    """Clear a scheduled row's WIP checkbox so the next run skips it.

    The caller owns the "is this day done?" gate. A failed Notion write is
    logged and returned, never raised: the post is already scheduled, so it
    must not turn the row into a failure.
    """
    try:
        set_field(notion, page_id, "wip_checkbox", False, columns, "checkbox")
    except Exception as err:  # noqa: BLE001 — a failed untick must not fail the row
        log.warning("⚠️ %s: scheduled OK but failed to untick %s: %s", day_title, wip_label, err)
        return err
    log.info("☑️ %s: %s unticked in Notion", day_title, wip_label)
    return None


def _resolve_plans(rows: list, notion: Any, cfg: dict, resolve_payload: Callable[..., Any],
                   log: logging.Logger) -> tuple[list[tuple[Any, Any]], list[dict]]:
    """Each row paired with its payload, plus a FAIL result for every row whose payload did not resolve."""
    plans: list[tuple[Any, Any]] = []
    results: list[dict] = []
    for row in rows:
        try:
            payload = resolve_payload(notion, cfg, row)
        except (RuntimeError, FileNotFoundError) as err:
            log.error("❌ %s payload resolution failed: %s", row.day_title, err)
            results.append({"day": row.day_title, "status": RowStatus.FAIL, "detail": f"payload resolution: {err}"})
            continue
        log.info(
            "🖼️ %s: image=%s, caption=%d chars",
            row.day_title, payload.image_path.name, len(payload.caption),
        )
        plans.append((row, payload))
    return plans, results


def _settle_may_be_live(
    confirm_may_be_live: Callable[..., tuple[RowStatus, str]],
    session: Any,
    cfg: dict,
    row: Any,
    payload: Any,
    *,
    error: str,
    shot: Any,
    wip_label: str,
) -> tuple[RowStatus, str]:
    """The outcome and detail of a may-be-live row once the platform has been read back."""
    outcome, note = confirm_may_be_live(session, cfg, row, payload)
    if outcome is RowStatus.LIVE:
        return outcome, f"post:LIVE, {note}; the composer had reported: {error}"
    if outcome is RowStatus.UNCONFIRMED:
        return outcome, (f"POST MAY BE LIVE, {wip_label} stays ticked: {note}. "
                         f"The composer had reported: {error} (screenshot {shot})")
    return outcome, f"{error}; {note} (screenshot {shot})"


def _schedule_row(
    session: Any,
    cfg: dict,
    row: Any,
    payload: Any,
    *,
    dry_run: bool,
    schedule_post: Callable[..., str],
    cancel_composer: Callable[[Any], None],
    return_home: Callable[[Any, str], None],
    notion: Any,
    wip_label: str,
    log: logging.Logger,
    confirm_may_be_live: Optional[Callable[..., tuple[RowStatus, str]]],
) -> tuple[str, dict]:
    """Schedule one row with a retry; returns its summary line and its result entry."""
    return_home(session.page, cfg["feed_url"])

    def _reset() -> None:
        """Clean slate between attempts — a half-filled composer left
        by the failed attempt would otherwise capture the retry."""
        cancel_composer(session.page)
        return_home(session.page, cfg["feed_url"])

    try:
        detail = attempt_row(
            lambda: schedule_post(session, cfg, row, payload, dry_run=dry_run),
            label=row.day_title,
            reset=_reset,
        )
        row_status = RowStatus.DRY if dry_run else RowStatus.LIVE
        status_line = f"{row.day_title}: {detail}"
    except (RuntimeError, PWTimeoutError) as err:
        shot = session.screenshot_failure(f"{row.day_title}-error")
        log.error("❌ %s post failed: %s (screenshot %s)", row.day_title, err, shot)
        may_be_live = isinstance(err, PostMayBeLiveError)
        if may_be_live and confirm_may_be_live is None:
            # Nothing can read the platform back, and cancelling or leaving the
            # composer could abort a submit it is still sending.
            row_status = RowStatus.UNCONFIRMED
            detail = (f"POST MAY BE LIVE, {wip_label} stays ticked: check the platform's "
                      f"scheduled posts before re-running. {err} (screenshot {shot})")
        else:
            cancel_composer(session.page)
            row_status, detail = RowStatus.FAIL, f"{err} (screenshot {shot})"
            if may_be_live:
                row_status, detail = _settle_may_be_live(
                    confirm_may_be_live, session, cfg, row, payload,
                    error=str(err), shot=shot, wip_label=wip_label)
                log.info("🔎 %s may-be-live row settled as %s: %s", row.day_title, row_status, detail)
            return_home(session.page, cfg["feed_url"])
        status_line = f"{row.day_title}: post:{row_status}({err})"

    # Untick the WIP checkbox only on a day known to be scheduled.
    if row_status is RowStatus.LIVE:
        untick_wip(notion, row.page_id, cfg["editorial_columns"],
                   day_title=row.day_title, wip_label=wip_label, log=log)
    return status_line, {"day": row.day_title, "status": row_status, "detail": detail}


def run_single_post_scheduler(
    args: argparse.Namespace,
    *,
    platform: str,
    log: logging.Logger,
    cfg: dict,
    load_token: Callable[[], str],
    session_cls: Callable[[dict], Any],
    fetch_rows: Callable[..., list],
    resolve_payload: Callable[..., Any],
    schedule_post: Callable[..., str],
    cancel_composer: Callable[[Any], None],
    return_home: Callable[[Any, str], None],
    after_login: Optional[Callable[[Any], None]] = None,
    login_settle_ms: int = 3500,
    confirm_may_be_live: Optional[Callable[..., tuple[RowStatus, str]]] = None,
) -> tuple[int, list[dict]]:
    """Full ``main()`` body for the one-post-per-row schedulers (Twitter, Threads).

    ``platform`` is the two-letter column label (``"TW"`` / ``"TH"``) used in log
    lines. ``return_home(page, feed_url)`` puts the page back on the composer's
    start view; ``after_login(page)`` is an optional post-login hook.
    ``confirm_may_be_live(session, cfg, row, payload)`` reads the platform back
    for a row that raised ``PostMayBeLiveError`` and returns ``(outcome, note)``;
    without it such a row is ``UNCONFIRMED`` and its composer is left alone.
    """
    wip_label = f"WIP-{platform}"
    link_label = platform

    scope = resolve_scope(args, cfg, wip_label=wip_label, log=log)
    if scope is None:
        return 2, []
    dry_run = scope.dry_run

    notion = notion_or_none(load_token(), log=log)
    if notion is None:
        return 3, []

    db_id = format_database_id(cfg["editorial_db_id"])
    rows = fetch_rows(notion, db_id, cfg["editorial_columns"], scope.target_days)
    if not rows:
        log.warning("⚠️ No %s rows in target range. Nothing to do.", wip_label)
        return 0, []

    log.info("📋 %d in-scope row(s):", len(rows))
    for r in rows:
        log.info("   - %s (page=%s, link %s=%s)",
                 r.day_title, r.page_id, link_label, r.existing_post_url or "(empty)")

    rows = drop_already_scheduled(rows, force=args.force, link_label=link_label, log=log)
    if not rows:
        log.info("ℹ️ Nothing left to schedule after dedup. Done.")
        return 0, []

    # Pre-resolve payloads BEFORE launching Chrome — fail fast on missing files.
    plans, results = _resolve_plans(rows, notion, cfg, resolve_payload, log)

    if not plans:
        log.warning("⚠️ All rows failed payload resolution. Nothing to do.")
        return 11, results

    statuses: list[str] = []
    with session_cls(cfg) as session:
        try:
            session.goto_with_login_check(cfg["feed_url"])
        except LoginRequiredError as err:
            log.error("❌ %s", err)
            for row, _ in plans:
                results.append({"day": row.day_title, "status": RowStatus.LOGIN_REQUIRED, "detail": str(err)})
            return 4, results
        session.page.wait_for_timeout(login_settle_ms)
        if after_login is not None:
            after_login(session.page)

        for row, payload in plans:
            status_line, result = _schedule_row(
                session, cfg, row, payload, dry_run=dry_run, schedule_post=schedule_post,
                cancel_composer=cancel_composer, return_home=return_home,
                notion=notion, wip_label=wip_label, log=log,
                confirm_may_be_live=confirm_may_be_live,
            )
            statuses.append(status_line)
            results.append(result)

    log.info("══════════ Summary ══════════")
    for s in statuses:
        log.info("   %s", s)
    failed = [r for r in results if is_failure(r["status"])]
    return (0 if not failed else 11), results

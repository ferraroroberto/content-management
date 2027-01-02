#!/usr/bin/env python
"""
Initialization script to run the complete data processing pipeline:
1. social_api_client - Fetch data from social media APIs
2. data_processor - Process and transform the raw data
3. profile_aggregator - Aggregate profile data across platforms
4. posts_consolidator - Consolidate posts data across platforms
5. notion_update - Update Notion databases with processed data
6. substack.daily_pipeline - Publish daily Substack Note (follower scrape now lives in tools/reporting/scrape_client/substack.py)
"""

import argparse
import json
import logging
import sys
from dataclasses import dataclass, field, fields
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional

# Console can be cp1252 on Windows; force UTF-8 so emoji in logs don't blow up.
from common.console import force_utf8_stdio  # noqa: E402

force_utf8_stdio()
from common.dates import parse_day  # noqa: E402
from common.loader import load_block, load_full_config  # noqa: E402
from common.logger_config import setup_logger  # noqa: E402
from tools.planning import run_state
from tools.planning.substack.daily_pipeline import (
    EXIT_CODE_NAMES as SUBSTACK_EXIT_CODE_NAMES,
)
from tools.planning.substack.daily_pipeline import (
    main as run_substack_daily_pipeline,
)
from tools.reporting.notion import store_compare
from tools.reporting.notion.calendar_store import store_of
from tools.reporting.notion.notion_update import (
    configure_logger as configure_notion_logger,
)
from tools.reporting.notion.notion_update import main as run_notion_update
from tools.reporting.process.data_processor import (
    configure_logger as configure_data_processor_logger,
)
from tools.reporting.process.data_processor import (
    load_mapping_config,
    process_json_file,
)
from tools.reporting.process.data_processor import (
    main as run_data_processor,
)
from tools.reporting.process.posts_consolidator import (
    configure_logger as configure_posts_logger,
)
from tools.reporting.process.posts_consolidator import main as run_posts_consolidator
from tools.reporting.process.profile_aggregator import (
    configure_logger as configure_profile_logger,
)
from tools.reporting.process.profile_aggregator import main as run_profile_aggregator
from tools.reporting.social_client.social_api_client import (
    check_file_exists_for_date,
)
from tools.reporting.social_client.social_api_client import (
    configure_logger as configure_social_logger,
)
from tools.reporting.social_client.social_api_client import (
    main as run_social_api_client,
)

# Set up logger. Module-scope default is a real (unconfigured) Logger —
# never None — so every `logger.info(...)` call below is a plain Logger
# method call with no Optional to silence. `configure_logger()` replaces it
# with the fully-configured (handlers + formatter) instance before the
# pipeline actually runs.
logger: logging.Logger = logging.getLogger("init")

def configure_logger(debug_mode=False):
    """Set up logger with appropriate level based on debug mode."""
    global logger
    log_level = logging.DEBUG if debug_mode else logging.INFO
    logger = setup_logger("init", file_logging=False, level=log_level)
    return logger

def _kind(heading: str, *, failure: bool = True) -> list:
    """A failure-kind list; ``heading`` is the section title its entries get in the alert.

    ``failure=False`` makes a note: it appears in the alert but does not trip ``any()``.
    """
    return field(default_factory=list, metadata={"heading": heading, "failure": failure})


@dataclass
class PipelineFailures:
    """Accumulates hard failures during a run for one consolidated alert.

    Each field is one failure kind. Its ``heading`` metadata is the alert section
    title and field order is the section order, so ``any()`` and
    ``_build_alert_message`` follow the declarations and a new kind needs only a
    new field here.

    * ``step_failures`` — a pipeline step raised (recorded by ``run_module``).
    * ``missing_endpoints`` — a configured endpoint produced no raw JSON file
      for the processing date (recorded by ``check_endpoint_coverage``); this
      catches the ``None``→no-file case that the per-endpoint loop swallows.
    * ``skipped_platforms`` — a platform's complete source pair was unavailable
      after its own retries. The rest of the reporting run continues, but the
      condition remains alert-worthy and non-zero.
    * ``missing_post_metrics`` — a platform's *consolidated* post metrics are
      absent for the date (recorded by ``check_posts_coverage``); this catches
      the case where the raw file exists but holds no post the consolidator can
      match (e.g. the day's note was dropped before it reached the DB).
    * ``nothing_planned`` — a platform has no post metrics for the day because none
      was planned for it (recorded by ``check_posts_coverage``). A note, not a
      failure: it raises an alert so an unscheduled week is visible at once, but
      the run stays green.
    * ``all_zero_platforms`` — every post a platform's raw scrape holds has 0 likes,
      0 comments and 0 reposts (recorded by ``check_all_zero_posts``); a scraper that
      can no longer read the counts looks exactly like this.
    * ``undated_platforms`` — no post in a platform's raw scrape carries a date
      (recorded by ``check_undated_posts``); a date element that is gone from every
      page looks like this, and is not one missing post.
    * ``policy_drift`` — a public table lost RLS / an ``anon_*_all`` policy, or
      a view lost ``security_invoker`` (recorded by ``check_policy_drift_coverage``);
      this catches Supabase security drift on the project's own clock instead of
      waiting for the weekly security-advisor email.
    * ``interrupted_planning`` — the last weekly planning run was killed before it
      finished, so the stages after the one it died in never scheduled their posts
      (recorded by ``check_planning_run``).
    * ``unverified`` — a coverage/drift check could not run at all (no DB
      connection, or it raised) so its posture is genuinely unknown, not
      "clean". Kept separate from the other lists so a full DB
      outage still trips ``any()`` and the alert/non-zero exit, instead of a
      check that silently couldn't run being folded into a green run.
    """

    step_failures: list[tuple[str, str]] = _kind("Failed steps:")
    missing_endpoints: list[str] = _kind("Missing endpoints:")
    skipped_platforms: list[str] = _kind("Skipped platforms (upstream unavailable):")
    missing_post_metrics: list[str] = _kind("Planned but no post metrics (platform):")
    nothing_planned: list[str] = _kind("Nothing planned (not a failure, schedule the week):", failure=False)
    all_zero_platforms: list[str] = _kind("All posts at 0 likes, 0 comments and 0 reposts (platform):")
    undated_platforms: list[str] = _kind("No post date on any scraped post (platform):")
    policy_drift: list[str] = _kind("RLS/policy drift:")
    interrupted_planning: list[str] = _kind("Planning run interrupted:")
    unverified: list[str] = _kind("Unverified (check could not run):")

    def any(self) -> bool:
        return any(getattr(self, f.name) for f in fields(self) if f.metadata["failure"])


def _load_config() -> dict | None:
    """Load ``config/config.json`` for the coverage checks.

    Wraps ``common.loader.load_full_config`` (the project's single-source
    loader) but, unlike it, degrades to ``None`` on a missing/corrupt
    config.json rather than raising — the coverage checks are best-effort
    here; the failure alert must still fire even if config couldn't be read
    (its destination no longer comes from this file at all).
    """
    try:
        return load_full_config()
    except (FileNotFoundError, json.JSONDecodeError) as e:
        logger.error(f"❌ Could not load config for failure detection: {e}")
        return None


def check_endpoint_coverage(config: dict, processing_date: str, failures: "PipelineFailures") -> None:
    """Record any configured endpoint missing its raw JSON file for the date.

    Uses the same endpoint filter (`config` blocks carrying an ``api_url``) and
    the same ``<platform>_<data_type>_<date>.json`` path logic the social client
    writes with, by reusing ``check_file_exists_for_date``.
    """
    config_endpoints = {k: v for k, v in config.items() if isinstance(v, dict) and 'api_url' in v}
    missing: list[str] = []
    for platform_key in config_endpoints:
        exists, _ = check_file_exists_for_date(platform_key, config, processing_date)
        if not exists:
            missing.append(platform_key)

    threads_endpoints = {"threads_profile", "threads_posts"}
    if threads_endpoints.issubset(missing):
        failures.skipped_platforms.append("threads (profile + posts; upstream unavailable)")
        missing = [endpoint for endpoint in missing if endpoint not in threads_endpoints]
        logger.warning(
            "⚠️ Threads profile + posts unavailable after retries for %s; "
            "skipping Threads and continuing the other platforms",
            processing_date,
        )

    for platform_key in missing:
        failures.missing_endpoints.append(platform_key)
        logger.error(f"❌ Missing expected data file for {platform_key} on {processing_date}")
    if not failures.missing_endpoints and not failures.skipped_platforms:
        logger.info(f"✅ All {len(config_endpoints)} expected endpoint files present for {processing_date}")


def check_all_zero_posts(config: dict, processing_date: str, failures: "PipelineFailures") -> None:
    """Record every platform whose scraped posts all read 0 likes, 0 comments and 0 reposts.

    Reads each ``<platform>_posts`` raw file for the date through the same mapping the
    data processor uses, so the check holds for every source (RapidAPI, Playwright,
    native). A file that cannot be mapped is left to the data processor's own failure;
    a platform with no raw file is already reported by ``check_endpoint_coverage``.
    """
    mapping_config = load_mapping_config()
    if not mapping_config:
        failures.unverified.append("all_zero_posts: mapping config not loaded")
        return
    for platform_key in (k for k, v in config.items() if isinstance(v, dict) and 'api_url' in v):
        if not platform_key.endswith("_posts"):
            continue
        exists, file_path = check_file_exists_for_date(platform_key, config, processing_date)
        records = process_json_file(file_path, mapping_config) if exists else None
        if not records:
            continue
        engagement = (record.get(field) or 0 for record in records
                      for field in ("num_likes", "num_comments", "num_reshares"))
        if not any(engagement):
            platform = platform_key.removesuffix("_posts")
            failures.all_zero_platforms.append(platform)
            logger.error(
                f"❌ {platform}: all {len(records)} scraped posts have 0 likes, 0 comments and "
                f"0 reposts for {processing_date} — the scrape likely stopped reading the counts"
            )


def check_undated_posts(config: dict, processing_date: str, failures: "PipelineFailures") -> None:
    """Record every platform whose scraped posts all lack a date.

    Judged on the raw file, because the data processor drops undated records and
    coverage would then read the gap as one missing post. A source whose records
    carry no ``posted_at`` key is not judged.
    """
    for platform_key in (k for k, v in config.items() if isinstance(v, dict) and 'api_url' in v):
        if not platform_key.endswith("_posts"):
            continue
        exists, file_path = check_file_exists_for_date(platform_key, config, processing_date)
        if not exists:
            continue
        try:
            raw = json.loads(Path(file_path).read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            failures.unverified.append(f"undated_posts: {platform_key} raw file unreadable — {e}")
            logger.error(f"❌ Could not read the {platform_key} raw file to check its post dates: {e}")
            continue
        data = raw.get("data") if isinstance(raw, dict) else None
        posts = data.get("posts") if isinstance(data, dict) else None
        if not isinstance(posts, list) or not posts:
            continue
        if all(isinstance(p, dict) and "posted_at" in p and not p["posted_at"] for p in posts):
            platform = platform_key.removesuffix("_posts")
            failures.undated_platforms.append(f"{platform} (no date on any of {len(posts)} scraped posts)")
            logger.error(
                f"❌ {platform}: none of the {len(posts)} scraped posts has a date for "
                f"{processing_date} — the scrape is not reading post dates"
            )


# Platforms whose consolidated post metrics we expect on every daily run.
COVERAGE_PLATFORMS = ("linkedin", "instagram", "twitter", "threads", "substack")


# Where each platform's planned post text lives: (config block, its role→column map
# key, the role holding the text). A day whose editorial row has text there is a day
# the weekly planning run was meant to schedule a post for.
PLANNED_TEXT_SOURCES = {
    "linkedin": ("linkedin", "editorial_columns", "caption_text"),
    "instagram": ("instagram", "editorial_columns", "caption_text"),
    "twitter": ("twitter", "editorial_columns", "caption_text"),
    "threads": ("threads", "editorial_columns", "caption_text"),
    "substack": ("substack", "notion_columns", "text_body"),
}


def _planned_post(platform: str, day_yyyymmdd: str) -> Optional[bool]:
    """Whether the editorial row of ``day_yyyymmdd`` holds planned post text for ``platform``.

    A missing row or an empty column is ``False`` (nothing planned). ``None``
    means the lookup could not establish the answer — Notion unreachable, config
    missing, or the column absent from the row — and callers must not read it as
    "nothing planned".
    """
    block, columns_key, text_role = PLANNED_TEXT_SOURCES[platform]
    try:
        from tools.reporting.notion.editorial import (
            get_field,
            get_row_by_day,
            init_notion_client,
        )
        cfg = load_block(block)
        token = load_full_config().get("notion", {}).get("api_token")
        notion = init_notion_client(token) if token else None
        if notion is None:
            return None
        columns = cfg[columns_key]
        row = get_row_by_day(notion, cfg["editorial_db_id"], day_yyyymmdd, columns)
        if row is None:
            return False
        text = get_field(row, text_role, columns)
        if text is None:
            return None
        return bool(str(text).strip())
    except Exception as e:
        logger.warning(f"⚠️ Could not verify the planned {platform} post for {day_yyyymmdd}: {e}")
        return None


def _judge_missing_metrics(platform: str, processing_date: str, failures: "PipelineFailures") -> None:
    """File a platform's missing post metrics under the kind its planning state names.

    The metrics cover ``processing_date - 1``. Planned for that day is a failure
    (the schedule step did not run or did not land), not planned is a note, and a
    planning state that cannot be read is unverified, never a pass.
    """
    covered_day = (datetime.strptime(processing_date, "%Y-%m-%d") - timedelta(days=1)).strftime("%Y%m%d")
    planned = _planned_post(platform, covered_day)
    if planned is False:
        failures.nothing_planned.append(f"{platform} (nothing planned for {covered_day})")
        logger.warning(
            f"⚠️ Posts-coverage: {platform} had nothing planned for {covered_day} — "
            f"no post metrics for {processing_date} is expected, not a failure"
        )
    elif planned:
        failures.missing_post_metrics.append(f"{platform} (planned for {covered_day})")
        logger.error(
            f"❌ Posts-coverage: {platform} had a post planned for {covered_day} "
            f"but no post metrics on {processing_date}"
        )
    else:
        failures.unverified.append(
            f"posts_coverage: {platform} planning for {covered_day} not confirmed, no post metrics"
        )
        logger.error(
            f"❌ Posts-coverage: no post metrics for {platform} on {processing_date} "
            f"and its planned post for {covered_day} could not be confirmed"
        )


def check_posts_coverage(processing_date: str, failures: "PipelineFailures") -> None:
    """Record any platform whose consolidated post metrics are absent for the date.

    ``check_endpoint_coverage`` is presence-only — it cannot see this: a raw
    file can exist yet hold no post the consolidator can match (``posted_at =
    date - 1 day``), leaving every ``*_<platform>_*`` column NULL.
    Here we read the consolidated ``posts`` row that actually feeds Notion and
    flag any platform with neither a video nor a non-video ``post_id``. DB
    errors degrade gracefully (logged) — the run is never crashed by the check.

    Every flagged platform is judged by the same rule, ``_judge_missing_metrics``,
    against the editorial calendar.
    """
    try:
        from tools.reporting.process.supabase_uploader import get_db_connection
        connection = get_db_connection()
        if not connection:
            logger.error("❌ Posts-coverage check: no DB connection — could not verify, treating as unverified")
            failures.unverified.append("posts_coverage: no DB connection")
            return
        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT * FROM posts WHERE date = %s LIMIT 1", (processing_date,))
                row = cursor.fetchone()
                columns = [desc[0] for desc in cursor.description] if cursor.description else []
        finally:
            connection.close()

        if not row:
            failures.missing_post_metrics.append("(no consolidated posts row)")
            logger.error(f"❌ Posts-coverage: no consolidated posts row for {processing_date}")
            return

        data = dict(zip(columns, row))
        passed_over = with_metrics = 0
        for platform in COVERAGE_PLATFORMS:
            if any(entry.startswith(platform) for entry in failures.skipped_platforms):
                logger.warning(
                    "⚠️ Posts-coverage: %s metrics skipped for %s because its source endpoints were unavailable",
                    platform,
                    processing_date,
                )
                passed_over += 1
                continue
            if any(entry.startswith(platform) for entry in failures.undated_platforms):
                logger.warning(
                    "⚠️ Posts-coverage: %s not judged for %s because none of its scraped posts has a date",
                    platform,
                    processing_date,
                )
                passed_over += 1
                continue
            if data.get(f"post_id_{platform}_no_video") or data.get(f"post_id_{platform}_video"):
                with_metrics += 1
                continue
            _judge_missing_metrics(platform, processing_date, failures)
        # The all-clear rests on metrics seen for every platform, never on empty failure lists.
        total = len(COVERAGE_PLATFORMS)
        if with_metrics == total:
            logger.info(f"✅ Posts-coverage: all {total} platforms have post metrics for {processing_date}")
        else:
            logger.info(
                f"ℹ️ Posts-coverage: judged {total - passed_over} of {total} platforms for {processing_date}; "
                f"{with_metrics} have post metrics"
            )
    except Exception as e:
        logger.error(f"❌ Posts-coverage check failed: {e}")
        failures.unverified.append(f"posts_coverage: check raised — {e}")


def check_planning_run(failures: "PipelineFailures") -> None:
    """Record a weekly planning run that was killed before it finished.

    A killed process cannot alert on its own death, and the platforms after the
    stage it died in stay unscheduled until the next weekly run. The daily run is
    the next thing that looks, so it reads the planning result record and raises
    the alert. No record yet is a repo that has never planned; a record that
    cannot be read is unverified, never a pass. The alert repeats daily until the
    remainder is re-run or the next weekly run replaces the record.
    """
    try:
        path = run_state.RESULTS_DIR / run_state.LATEST_NAME
        if not path.exists():
            return
        result = json.loads(path.read_text(encoding="utf-8"))
        if run_state.effective_verdict(result) != "interrupted":
            return
        stage = result.get("stage") or "unknown stage"
        not_run = ", ".join(run_state.not_run_stages(result)) or "none"
        failures.interrupted_planning.append(
            f"started {result.get('started_at', '?')}, died in {stage}\n"
            f"  Not run: {not_run}\n"
            f"  Check {stage} in the platform's own scheduler first, then re-run the rest: "
            f"{run_state.resume_command(result)}"
        )
        logger.error(f"❌ Planning run interrupted in {stage}; not run: {not_run}")
    except (OSError, ValueError) as e:
        logger.error(f"❌ Planning-run check failed: {e}")
        failures.unverified.append(f"planning_run: check raised — {e}")


def check_policy_drift_coverage(failures: "PipelineFailures") -> None:
    """Record any Supabase RLS / policy / view-security drift for the run.

    Reuses ``supabase_policy_script.check_policy_drift`` (read-only) so a public
    table that lost RLS or an ``anon_*_all`` policy — or a view that lost
    ``security_invoker`` — is caught on the daily run instead of via the weekly
    security-advisor email. DB errors degrade gracefully (logged) —
    mirrors ``check_posts_coverage``; the run is never crashed by this posture
    check. Remediation stays a deliberate human action: re-run
    ``tools/reporting/process/supabase_policy_script.sql``, then re-run the pipeline.
    """
    try:
        from tools.reporting.process.supabase_policy_script import (
            check_policy_drift,
            summarize_drift,
        )
        from tools.reporting.process.supabase_uploader import get_db_connection
        connection = get_db_connection()
        if not connection:
            logger.error("❌ Policy-drift check: no DB connection — could not verify, treating as unverified")
            failures.unverified.append("policy_drift: no DB connection")
            return
        try:
            result = check_policy_drift(connection)
        finally:
            connection.close()

        drift = summarize_drift(result)
        if not drift:
            logger.info(
                f"✅ Policy-drift: RLS + policies intact across {result['total_tables']} "
                f"tables, {result['total_views']} views"
            )
            return

        for kind, summary in drift:
            failures.policy_drift.append(f"{kind} {summary}")
            logger.error(f"❌ Policy-drift: {kind} {summary}")
    except Exception as e:
        logger.error(f"❌ Policy-drift check failed: {e}")
        failures.unverified.append(f"policy_drift: check raised — {e}")


def _load_notify_send():
    """Import the fleet-wide notifier from ``~/.claude/hooks/notify_send.py``.

    Returns the module, or ``None`` if it can't be located/imported (logged).
    The helper is provided by the ``fleet-config`` project and reused fleet-wide
    (the same transport ``/schedule-autoheal`` uses) — do not reimplement it.

    The hooks directory goes on ``sys.path`` rather than the module being loaded
    by file spec, because ``notify_send`` imports its sibling ``_lib`` to resolve
    the destination chat by category. A spec-only load leaves ``_lib`` unfindable,
    ``notify_send`` degrades to "no chat resolved", and the alert is dropped.
    """
    hooks_dir = Path.home() / ".claude" / "hooks"
    helper = hooks_dir / "notify_send.py"
    if not helper.exists():
        logger.error(f"❌ Notify helper not found at {helper} — alert not sent")
        return None
    try:
        if str(hooks_dir) not in sys.path:
            sys.path.insert(0, str(hooks_dir))
        import notify_send
        return notify_send
    except Exception as e:
        logger.error(f"❌ Could not import notify helper: {e}")
        return None


def _build_alert_message(failures: "PipelineFailures", processing_date: str) -> str:
    """Deterministic, mobile-skimmable alert body: date, steps, endpoints, drift, notes."""
    lines = [
        f"🚨 Reporting pipeline finished with failures — {processing_date}"
        if failures.any()
        else f"🔔 Reporting pipeline finished — notes for {processing_date}"
    ]
    for kind in fields(failures):
        entries = getattr(failures, kind.name)
        if not entries:
            continue
        lines.extend(["", kind.metadata["heading"]])
        # step_failures holds (name, error) pairs; every other kind holds plain strings.
        lines.extend(f"• {entry if isinstance(entry, str) else ': '.join(entry)}" for entry in entries)
    return "\n".join(lines)


def send_failure_alert(failures: "PipelineFailures", processing_date: str) -> None:
    """Send exactly one consolidated Telegram alert for a failed run.

    Routed by **intent category**, not by a chat id this repo owns: a pipeline
    failure is come-look, so it goes to ``attention`` and the fleet's
    ``hooks/projects.toml`` decides which chat that is. Nothing here needs
    changing when the destination moves.

    A missing token or chat degrades gracefully (logged); the non-zero exit in
    ``main()`` is the independent second signal regardless.
    """
    message = _build_alert_message(failures, processing_date)
    (logger.error if failures.any() else logger.warning)("🚨 Pipeline finished with an alert:\n%s", message)

    notify_send = _load_notify_send()
    if notify_send is None:
        return

    if notify_send.main(["--category", "attention", "--text", message]) != 0:
        logger.error("❌ Telegram alert delivery failed (see notify_send logs)")


def parse_arguments():
    """Parse command line arguments."""
    parser = argparse.ArgumentParser(description='Run the complete data processing pipeline.')
    parser.add_argument('-d', '--debug', action='store_true', help='Enable debug mode')
    parser.add_argument('-s', '--skip-api', action='store_true', help='Skip the API data collection step')
    parser.add_argument('-p', '--skip-processing', action='store_true', help='Skip the data processing step')
    parser.add_argument('-a', '--skip-aggregation', action='store_true', help='Skip the profile aggregation step')
    parser.add_argument('-c', '--skip-consolidation', action='store_true', help='Skip the posts consolidation step')
    parser.add_argument('-n', '--skip-notion', action='store_true', help='Skip the Notion update step')
    parser.add_argument('-b', '--skip-substack', action='store_true', help='Skip the Substack daily pipeline (publish daily Note)')
    parser.add_argument('-y', '--yes', action='store_true',
                        help='Auto-confirm interactive prompts in sub-steps (e.g. Notion update). Use this for unattended/scheduled runs.')
    parser.add_argument('--date', type=str, help='Reference date in YYYYMMDD format. Will process the day before this date.')
    return parser.parse_args()

def run_module(module_func, module_name, debug_mode=False, extra_args=None, failures=None,
               exit_code_names=None):
    """
    Run a module with clean command line arguments.

    Args:
        module_func: The module's main function to run
        module_name: Name of the module for logging
        debug_mode: Whether to enable debug mode
        extra_args: List of additional arguments to pass
        failures: Optional PipelineFailures accumulator to record step
            exceptions, and step functions that return ``False`` instead of
            raising.
        exit_code_names: Optional ``{exit code: name}`` for an int-returning
            step; a named code is recorded with its name, so the alert says
            what happened instead of only the number.
    """
    # Save original command line arguments
    original_argv = sys.argv.copy()
    
    try:
        # Reset sys.argv to just the script name
        sys.argv = [original_argv[0]]
        
        # Add debug flag if needed
        if debug_mode:
            sys.argv.append('--debug')
            
        # Add any extra arguments
        if extra_args:
            sys.argv.extend(extra_args)
            
        # Run the module. A step that degrades gracefully instead of raising
        # (e.g. no DB connection, missing config) returns False rather than
        # None/True — record that as a step failure too, not just an
        # exception. Steps that don't return a bool (e.g. still
        # only ``return``/implicit ``None`` on their success path) are
        # treated as successful, matching prior behaviour.
        result = module_func()
        # CLI-style steps (``substack.daily_pipeline.main``) return an int exit
        # code instead of a bool: non-zero is a failure, 0 is success.
        if result is False:
            reason = "step reported failure (returned False)"
        elif isinstance(result, int) and not isinstance(result, bool) and result != 0:
            name = (exit_code_names or {}).get(result)
            reason = (f"step reported failure (exit code {result}: {name})" if name
                      else f"step reported failure (exit code {result})")
        else:
            reason = None
        if reason is not None:
            logger.error(f"❌ {module_name} completed with errors (see above)")
            if failures is not None:
                failures.step_failures.append((module_name, reason))
        else:
            logger.info(f"✅ {module_name} completed successfully")
    except Exception as e:
        logger.error(f"❌ Error in {module_name}: {e}")
        if failures is not None:
            failures.step_failures.append((module_name, str(e)))
        if debug_mode:
            raise
    finally:
        # Restore original arguments
        sys.argv = original_argv.copy()

def _compare_calendar_stores() -> None:
    """While the calendar is written to two stores, record whether the daily numbers are equal in both.

    Only logged: Notion has the numbers, so a difference is a finding about the second store and the
    run did its work.
    """
    try:
        if store_of(load_full_config().get("notion", {})) != "both":
            return
        logger.info("🪞 Comparing the calendar's two stores")
        store_compare.log_summary(store_compare.compare(), logger)
    except Exception as e:
        logger.warning(f"⚠️ The calendar's two stores were not compared: {e}")


def _resolve_processing_date(reference_date) -> str:
    """The run's date as YYYY-MM-DD: the reference date given, else today.

    Raises ``ValueError`` for a ``--date`` that is neither YYYYMMDD nor YYYY-MM-DD: a
    run for the wrong day would fetch, upload and write Notion rows for it.
    """
    if reference_date:
        try:
            processing_date = parse_day(reference_date).isoformat()
        except ValueError:
            raise ValueError(f"Invalid date format: {reference_date} (expected YYYYMMDD or YYYY-MM-DD)") from None
        logger.info(f"📅 Using specified date: {processing_date}")
    else:
        processing_date = datetime.now().strftime("%Y-%m-%d")
        logger.info(f"📅 No date specified. Using current date: {processing_date}")
    return processing_date

def _run_posture_checks(failures: "PipelineFailures") -> None:
    """Run the checks that are independent of the day's data, so none has a ``--skip-*`` flag.

    A planning run killed mid-stage leaves later platforms unscheduled, and only
    the daily run is placed to notice. Supabase RLS / policy / view-security drift
    is checked every run so it surfaces on the project's own clock, not via the
    weekly advisor email.
    """
    logger.info("🗓️ Checking the last planning run")
    check_planning_run(failures)
    logger.info("🔒 Step 7: Checking Supabase RLS / policy drift")
    check_policy_drift_coverage(failures)


def _report_outcome(failures: "PipelineFailures", processing_date: str) -> None:
    """Send the run's one consolidated alert: for a failure, and for a note alone.

    A note (a day with nothing planned) alerts while the run stays green; a clean
    run sends nothing.
    """
    if failures.any() or failures.nothing_planned:
        send_failure_alert(failures, processing_date)
    if failures.any():
        logger.error("❌ Complete data processing pipeline finished WITH FAILURES")
    else:
        logger.info("🎉 Complete data processing pipeline finished")


def run_pipeline(debug_mode=False, skip_api=False, skip_processing=False,
                skip_aggregation=False, skip_consolidation=False, skip_notion=False,
                skip_substack=False, reference_date=None, auto_confirm=False):
    """Run the complete data processing pipeline.

    Returns the PipelineFailures accumulator so the caller can set a non-zero
    exit code when the run dropped data.
    """
    # Configure the main logger
    configure_logger(debug_mode)

    # Failure detection: collect step exceptions + missing-endpoint coverage,
    # then emit one consolidated Telegram alert at the end.
    failures = PipelineFailures()
    config = _load_config()

    logger.info("🚀 Starting the complete data processing pipeline")
    logger.info(f"🐞 Debug mode: {'Enabled' if debug_mode else 'Disabled'}")
    
    processing_date = _resolve_processing_date(reference_date)
    
    # Prepare common arguments
    date_args = ['--date', processing_date]
    
    # Step 1: Fetch data from social media APIs
    if not skip_api:
        logger.info("📡 Step 1: Running Social API Client")
        configure_social_logger(debug_mode)
        run_module(run_social_api_client, "Social API Client", debug_mode, extra_args=date_args, failures=failures)
        # Coverage check: which configured endpoints produced no file for the date.
        if config:
            check_endpoint_coverage(config, processing_date, failures)
    else:
        logger.info("⏭️ Skipping Social API Client step")
    # Runs even when the fetch was skipped: an all-zero raw file left over from an
    # earlier run is still bad data headed for Notion. The other platforms finish first.
    if config:
        check_all_zero_posts(config, processing_date, failures)
        check_undated_posts(config, processing_date, failures)

    # Step 2: Process the raw data
    if not skip_processing:
        logger.info("🔄 Step 2: Running Data Processor")
        configure_data_processor_logger(debug_mode)
        run_module(run_data_processor, "Data Processor", debug_mode, extra_args=date_args, failures=failures)
    else:
        logger.info("⏭️ Skipping Data Processor step")
    
    # Step 3: Aggregate profile data
    if not skip_aggregation:
        logger.info("📊 Step 3: Running Profile Aggregator")
        configure_profile_logger()
        run_module(run_profile_aggregator, "Profile Aggregator", debug_mode, failures=failures)
    else:
        logger.info("⏭️ Skipping Profile Aggregator step")
    
    # Step 4: Consolidate posts data
    if not skip_consolidation:
        logger.info("📑 Step 4: Running Posts Consolidator")
        configure_posts_logger(debug_mode)
        run_module(run_posts_consolidator, "Posts Consolidator", debug_mode, failures=failures)
        # Content-coverage check: did every platform actually land post metrics
        # in the consolidated table (not just produce a raw file)?
        check_posts_coverage(processing_date, failures)
    else:
        logger.info("⏭️ Skipping Posts Consolidator step")
        
    # Step 5: Update Notion with processed data
    if not skip_notion:
        logger.info("📘 Step 5: Running Notion Update")
        configure_notion_logger(debug_mode)
        logger.info(f"🗓️  Using date for Notion update: {processing_date}")
        notion_extra_args = [processing_date]
        if auto_confirm:
            notion_extra_args.append('--yes')
        run_module(run_notion_update, "Notion Update", debug_mode, notion_extra_args, failures=failures)
        _compare_calendar_stores()
    else:
        logger.info("⏭️ Skipping Notion Update step")

    # Step 6: Publish Substack Note (follower scrape now happens in step 1 via tools/reporting/scrape_client/substack.py)
    if not skip_substack:
        logger.info("📰 Step 6: Running Substack Daily Pipeline")
        run_module(run_substack_daily_pipeline, "Substack Daily Pipeline", debug_mode, extra_args=date_args,
                   failures=failures, exit_code_names=SUBSTACK_EXIT_CODE_NAMES)
    else:
        logger.info("⏭️ Skipping Substack Daily Pipeline step")

    _run_posture_checks(failures)

    _report_outcome(failures, processing_date)
    return failures

def main():
    """Main function to run the complete pipeline."""
    args = parse_arguments()

    try:
        _resolve_processing_date(args.date)
    except ValueError as err:
        configure_logger(args.debug)
        logger.error(f"❌ {err}")
        sys.exit(2)

    failures = run_pipeline(
        debug_mode=args.debug,
        skip_api=args.skip_api,
        skip_processing=args.skip_processing,
        skip_aggregation=args.skip_aggregation,
        skip_consolidation=args.skip_consolidation,
        skip_notion=args.skip_notion,
        skip_substack=args.skip_substack,
        reference_date=args.date,
        auto_confirm=args.yes,
    )

    # Second, independent failure signal so the launcher / scheduler can react.
    if failures and failures.any():
        sys.exit(1)

if __name__ == "__main__":
    main()

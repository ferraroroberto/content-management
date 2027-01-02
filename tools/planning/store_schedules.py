r"""Builds each planner's schedule from Notion and from the local tables, and compares them.

    & .\.venv\Scripts\python.exe -m tools.planning.store_schedules [--week-start | --date | --all-wip] [--any-row]

It uses the planners' own row fetch and payload resolution, opens no browser and writes to neither
store. ``--any-row`` takes the days' rows ticked or not, because a scheduled week is unticked and would
compare two empty schedules. Notion answers first, so a row planned there since the last import differs.

Exit 0: identical, with at least one row. 1: a difference. 2: nothing to compare, which proves nothing.
"""

from __future__ import annotations

import argparse
import logging
import sys
import time
from collections.abc import Callable, Iterator
from dataclasses import asdict, is_dataclass
from datetime import date, timedelta
from types import SimpleNamespace
from typing import Any, Optional

from common.console import force_utf8_stdio
from common.dates import parse_day
from common.loader import load_block
from tools.planning._dates import date_to_day_title, parse_week_start
from tools.planning._session_base import load_notion_token
from tools.planning._wip_rows import (
    fetch_wip_ig_rows,
    fetch_wip_rows,
    iter_wip_pages,
    resolve_payload,
)
from tools.planning.instagram.clone_to_other_platforms import resolve_source
from tools.planning.instagram.schedule_instagram_posts import (
    resolve_post_payload,
    resolve_story_payload,
)
from tools.planning.linkedin.linkedin_posts_body import load_post_payload
from tools.planning.linkedin.schedule_linkedin_posts import (
    fetch_illustration,
    fetch_wip_li_rows,
)
from tools.planning.videos.videos_session import first_clip_relation_id
from tools.reporting.notion._client import init_notion_client, page_title
from tools.reporting.notion.calendar_store import bare
from tools.reporting.notion.editorial import (
    get_field,
    get_page_body_text,
    query_rows_by_filter,
    retrieve_page,
)

logger = logging.getLogger("store_schedules")

Schedule = dict[str, dict[str, Any]]

# Notion allows about three requests a second for all the jobs together.
NOTION_PAUSE_S = 0.4


def read_only(client: Any, *, any_row: bool, pause_s: float = 0.0) -> Any:
    """The client without its writes, each page read once and ``pause_s`` between two calls.

    With ``any_row`` a day's query loses its work-in-progress test.
    """
    pages: dict[str, dict] = {}

    def paced(call: Callable[..., dict]) -> Callable[..., dict]:
        def run(**kwargs: Any) -> dict:
            time.sleep(pause_s)
            return call(**kwargs)
        return run

    def query(**kwargs: Any) -> dict:
        tests = kwargs.get("filter", {}).get("and")
        if any_row and tests:
            kwargs["filter"] = {"and": [test for test in tests if "checkbox" not in test]}
        return paced(client.databases.query)(**kwargs)

    def retrieve(*, page_id: str) -> dict:
        if page_id not in pages:
            pages[page_id] = paced(client.pages.retrieve)(page_id=page_id)
        return pages[page_id]

    def refuse(**_: Any) -> None:
        raise RuntimeError("a comparison writes nothing")

    return SimpleNamespace(databases=SimpleNamespace(query=query),
                           blocks=SimpleNamespace(children=SimpleNamespace(list=paced(client.blocks.children.list))),
                           pages=SimpleNamespace(retrieve=retrieve, update=refuse, create=refuse))


def _shared(value: Any) -> Any:
    """A value in a form both stores give: ids without dashes, files and days as text."""
    if is_dataclass(value) and not isinstance(value, type):
        value = {name: item for name, item in asdict(value).items() if name != "raw_properties"}
    if isinstance(value, dict):
        return {name: _shared(item) for name, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_shared(item) for item in value]
    if isinstance(value, str) and len(value) == 36 and value.count("-") == 4:
        return bare(value)
    return value if value is None or isinstance(value, (bool, int, float, str)) else str(value)


def _resolved(resolve: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    """What the planner would post, or the reason it would refuse the row."""
    try:
        return _shared(resolve(*args, **kwargs))
    except (RuntimeError, FileNotFoundError) as err:
        return f"refused: {' '.join(bare(word) if word.count('-') == 4 else word for word in str(err).split())}"


def _single_posts(client: Any, cfg: dict, days: Optional[list[date]], platform: str) -> Iterator[tuple[str, Any]]:
    for row in fetch_wip_rows(client, cfg["editorial_db_id"], cfg["editorial_columns"], days, logger=logger):
        yield row.day_title, [_shared(row), _resolved(resolve_payload, client, cfg, row, platform_label=platform)]


def _instagram(client: Any, cfg: dict, days: Optional[list[date]]) -> Iterator[tuple[str, Any]]:
    for row in fetch_wip_ig_rows(client, cfg["editorial_db_id"], cfg["editorial_columns"], days, logger=logger):
        yield row.day_title, [_shared(row), _resolved(resolve_post_payload, client, cfg, row),
                              _resolved(resolve_story_payload, client, cfg, row),
                              _resolved(resolve_source, client, cfg, row)]


def _linkedin(client: Any, cfg: dict, days: Optional[list[date]]) -> Iterator[tuple[str, Any]]:
    posts = cfg.get("posts_columns") or {}
    for row in fetch_wip_li_rows(client, cfg["editorial_db_id"], cfg["editorial_columns"], days, posts):
        parts = [_shared(row)]
        if row.illustration_page_id:
            parts.append(_resolved(fetch_illustration, client, row.illustration_page_id, cfg))
        if row.post_page_id:
            parts.append(_resolved(load_post_payload, client, row.post_page_id, posts))
        yield row.day_title, parts


def _videos(client: Any, cfg: dict, days: Optional[list[date]]) -> Iterator[tuple[str, Any]]:
    """The clip's texts and file, without the planner's own step that copies and converts the video."""
    columns, clips = cfg["editorial_columns"], cfg["clip_columns"]
    for page, day in iter_wip_pages(client, cfg["editorial_db_id"], wip_col=columns["wip_checkbox"],
                                    title_col=columns["title_day"], days=days, logger=logger):
        clip_id = first_clip_relation_id(page, columns)
        if not clip_id:
            continue
        clip = retrieve_page(client, clip_id)
        links = {role: get_field(page, role, columns) for role in columns if role.startswith(("clip_rel_", "post_url_"))}
        yield date_to_day_title(day), _shared([
            links, page_title(clip), {role: get_field(clip, role, clips) for role in clips},
            get_page_body_text(client, clip_id).strip()])


def _substack(client: Any, cfg: dict, days: Optional[list[date]]) -> Iterator[tuple[str, Any]]:
    """The daily note has no work-in-progress box: each day's row is posted on its day."""
    columns = cfg["notion_columns"]
    for day in days or []:
        rows = query_rows_by_filter(
            client, cfg["editorial_db_id"],
            {"property": columns["title_day"], "title": {"equals": date_to_day_title(day)}})
        for row in rows:
            yield date_to_day_title(day), {role: get_field(row, role, columns) for role in columns}


PLANNERS: dict[str, Callable[..., Iterator[tuple[str, Any]]]] = {
    "twitter": lambda *args: _single_posts(*args, "TW"),
    "threads": lambda *args: _single_posts(*args, "TH"),
    "instagram": _instagram,
    "linkedin": _linkedin,
    "videos": _videos,
    "substack": _substack,
}


def build(client: Any, days: Optional[list[date]]) -> Schedule:
    """Each planner's rows by day, as it would schedule them."""
    return {name: dict(planner(client, load_block(name), days)) for name, planner in PLANNERS.items()}


def differences(source: Schedule, table: Schedule) -> list[str]:
    """``planner day`` for every row that one schedule lacks or has otherwise."""
    found = []
    for name in source:
        for day in sorted({*source[name], *table[name]}):
            if day not in table[name] or day not in source[name]:
                found.append(f"{name} {day}: only in {'Notion' if day in source[name] else 'the table'}")
            elif source[name][day] != table[name][day]:
                found.append(f"{name} {day}: not the same")
    return found


def main() -> int:
    force_utf8_stdio()
    parser = argparse.ArgumentParser(description="Compare the schedules built from the calendar's two stores.")
    scope = parser.add_mutually_exclusive_group()
    scope.add_argument("--week-start", default=None, help="Monday of the week. Default: next Monday.")
    scope.add_argument("--date", type=parse_day, default=None, help="One day.")
    scope.add_argument("--all-wip", action="store_true", help="Every ticked row, whatever its day.")
    parser.add_argument("--any-row", action="store_true", help="Take the days' rows ticked or not.")
    args = parser.parse_args()
    if args.all_wip and args.any_row:
        parser.error("--any-row needs days")
    logging.basicConfig(level=logging.ERROR, format="%(message)s", stream=sys.stdout)
    logger.setLevel(logging.INFO)

    monday = parse_week_start(args.week_start)
    days = None if args.all_wip else [args.date] if args.date else [monday + timedelta(days=n) for n in range(7)]
    schedules = []
    for store, pause_s in (("notion", NOTION_PAUSE_S), ("table", 0.0)):
        client = init_notion_client(load_notion_token(), store=store)
        if client is None:
            logger.error("❌ No client for the store %s, so nothing was compared", store)
            return 2
        schedules.append(build(read_only(client, any_row=args.any_row, pause_s=pause_s), days))
    source, table = schedules
    counts = ", ".join(f"{name} {len(rows)}" for name, rows in source.items())
    found = differences(source, table)
    for line in found:
        logger.info("❌ %s", line)
    if found:
        return 1
    if not any(source.values()):
        logger.info("⚠️ Nothing to compare: no planner has a row in scope")
        return 2
    logger.info("✅ The schedules are identical (%s)", counts)
    return 0


if __name__ == "__main__":
    sys.exit(main())

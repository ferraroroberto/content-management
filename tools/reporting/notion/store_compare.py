r"""Compares the calendar's daily numbers in Notion and in the local table. It writes to neither.

    & .\.venv\Scripts\python.exe -m tools.reporting.notion.store_compare [--from YYYYMMDD]
        Checks every day from the first one recorded (or ``--from``) up to today.

    & .\.venv\Scripts\python.exe -m tools.reporting.notion.store_compare --explain YYYYMMDD --cause "..."
        Writes down why a day differs. It holds for the fields that differ now; another field that
        differs later needs its own cause.

Each check adds one line per day to ``results/reporting/calendar-store-comparison.jsonl``: ``equal``,
``different`` with the names of the fields, or ``not confirmed`` with the reason. No value is written
there. With ``notion.store`` = ``both`` the daily reporting run does the same check after its own writes.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

from common.console import force_utf8_stdio
from common.dates import parse_day
from common.runtime_files import ensure_folder, open_for_write
from tools.reporting.notion._client import (
    extract_property_value,
    init_notion_client,
    load_editorial_notion,
    load_notion_block,
)
from tools.reporting.notion.calendar_store import bare
from tools.reporting.notion.editorial import query_rows_by_filter

logger = logging.getLogger("store_compare")

LOG_PATH = Path(__file__).resolve().parents[3] / "results" / "reporting" / "calendar-store-comparison.jsonl"
NEEDED_DAYS = 28


def read_log() -> list[dict]:
    if not LOG_PATH.exists():
        return []
    return [json.loads(line) for line in LOG_PATH.read_text(encoding="utf-8").splitlines() if line.strip()]


def _add_to_log(lines: list[dict]) -> None:
    ensure_folder(LOG_PATH.parent)
    with open_for_write(LOG_PATH, "a", encoding="utf-8") as file:
        file.write("".join(json.dumps(line, ensure_ascii=False) + "\n" for line in lines))


def days_between(first: date, last: date) -> list[date]:
    return [first + timedelta(days=n) for n in range((last - first).days + 1)]


def _value(prop: dict) -> Any:
    """A property's value in a form both stores share: ids without dashes, and nothing for an empty one."""
    value = extract_property_value(prop)
    if prop.get("type") == "relation":
        value = [bare(row_id) for row_id in value]
    return None if value in ("", []) else value


def rows_by_day(client: Any, db_id: str, first: date, last: date) -> dict[str, list[dict]]:
    """The properties of each row in the range, by its ISO day."""
    rows = query_rows_by_filter(client, db_id, {"and": [
        {"property": "date", "date": {"on_or_after": first.isoformat()}},
        {"property": "date", "date": {"on_or_before": last.isoformat()}},
    ]})
    found: dict[str, list[dict]] = {}
    for row in rows:
        found.setdefault(extract_property_value(row["properties"]["date"])[:10], []).append(row["properties"])
    return found


def judge(source: list[dict], table: list[dict], fields: list[str]) -> dict:
    """One day's verdict, from the rows each store has for it."""
    if len(source) != 1 or len(table) != 1:
        return {"status": "different", "fields": [f"rows: {len(source)} in Notion, {len(table)} in the table"]}
    missing = [name for name in fields if name not in source[0] or name not in table[0]]
    if missing:
        return {"status": "not confirmed", "reason": f"no such column: {', '.join(missing)}"}
    different = [name for name in fields if _value(source[0][name]) != _value(table[0][name])]
    return {"status": "different", "fields": different} if different else {"status": "equal"}


def summarise(log: list[dict]) -> dict:
    """The newest verdict of each day, and how many days in a row, up to the last one, hold."""
    latest: dict[str, dict] = {}
    notes: dict[str, set[str]] = {}
    for line in log:
        if "explained" in line:
            notes.setdefault(line["day"], set()).update(line["explained"])
        else:
            latest[line["day"]] = line
    open_days = {
        day: {key: value for key, value in line.items() if key not in ("day", "checked_at")}
        for day, line in sorted(latest.items())
        if line["status"] != "equal"
        and not (line["status"] == "different" and set(line["fields"]) <= notes.get(day, set()))
    }
    in_a_row = 0
    if latest:
        for day in reversed(days_between(date.fromisoformat(min(latest)), date.fromisoformat(max(latest)))):
            if day.isoformat() not in latest or day.isoformat() in open_days:
                break
            in_a_row += 1
    return {"days_in_a_row": in_a_row, "needed": NEEDED_DAYS, "first_day": min(latest, default=None),
            "last_day": max(latest, default=None), "open": open_days}


def compare(first: Optional[date] = None, last: Optional[date] = None) -> dict:
    """Checks and records the days since the first one recorded, or since ``first`` when none is.

    A store that does not answer makes each day ``not confirmed``, never equal.
    """
    log = read_log()
    last = last or date.today()
    recorded = min((line["day"] for line in log), default=None)
    start = date.fromisoformat(recorded) if recorded else first or last
    days = [day.isoformat() for day in days_between(start, last)]
    try:
        token, db_id = load_editorial_notion()
        cfg = load_notion_block()
        fields = [*cfg["update_fields_followers"], *cfg["update_fields_posts"], "next"]
        stores = []
        for store in ("notion", "table"):
            client = init_notion_client(token, store=store)
            if client is None:
                raise RuntimeError(f"no client for the store {store}")
            stores.append(rows_by_day(client, db_id, start, last))
        source, table = stores
        verdicts = {day: judge(source.get(day, []), table.get(day, []), fields) for day in days}
    except Exception as err:  # noqa: BLE001 — whatever stopped the reading, the days were not checked
        reason = f"{type(err).__name__}: {err}"[:300]
        verdicts = {day: {"status": "not confirmed", "reason": reason} for day in days}
    checked_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    lines = [{"day": day, "checked_at": checked_at, **verdict} for day, verdict in verdicts.items()]
    _add_to_log(lines)
    return summarise(log + lines)


def explain(day: date, cause: str) -> dict:
    """Records the cause of the fields that differ on ``day`` now."""
    log = read_log()
    line = next((x for x in reversed(log) if x["day"] == day.isoformat() and "explained" not in x), None)
    if line is None or line["status"] != "different":
        raise ValueError(f"{day} is not recorded as different, so there is nothing to explain")
    note = {"day": day.isoformat(), "explained": line["fields"], "cause": cause}
    _add_to_log([note])
    return summarise(log + [note])


def log_summary(summary: dict, log: logging.Logger) -> None:
    """One line for the count, and one for each day that is still open."""
    log.info("🪞 Calendar stores: %d of %d days in a row hold, from %s to %s",
             summary["days_in_a_row"], summary["needed"], summary["first_day"], summary["last_day"])
    for day, verdict in summary["open"].items():
        log.warning("⚠️ Calendar stores, %s: %s (%s)", day, verdict["status"],
                    verdict.get("reason") or ", ".join(verdict["fields"]))


def main() -> int:
    """0 when every day checked holds, 1 when one is open."""
    force_utf8_stdio()
    parser = argparse.ArgumentParser(description="Compare the calendar's daily numbers in its two stores.")
    parser.add_argument("--from", dest="first", type=parse_day, default=None, help="First day, when none is recorded yet.")
    parser.add_argument("--explain", type=parse_day, default=None, metavar="DAY", help="Write down why this day differs.")
    parser.add_argument("--cause", default=None, help="The cause, with --explain.")
    args = parser.parse_args()
    if (args.explain is None) != (args.cause is None):
        parser.error("--explain and --cause go together")
    logging.basicConfig(level=logging.INFO, format="%(message)s", stream=sys.stdout)
    summary = explain(args.explain, args.cause) if args.explain else compare(args.first)
    log_summary(summary, logger)
    return 1 if summary["open"] else 0


if __name__ == "__main__":
    sys.exit(main())

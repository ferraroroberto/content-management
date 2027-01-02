"""The calendar jobs on the local tables (``notion.store`` = ``both`` or ``table``).

The service is an in-memory stand-in with invented rows that answers the client module's calls the
jobs make: no network, no Notion, and no row of a real table.
"""

from __future__ import annotations

import logging
import tempfile
import unittest
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Optional
from unittest import mock

from common import local_tables
from common.local_pages import body_blocks, page_property
from tools.planning import _scheduler_main, _wip_rows, store_schedules
from tools.planning.linkedin.linkedin_posts_body import first_code_block_text
from tools.reporting import reporting_pipeline
from tools.reporting.notion import (
    _client,
    add_editorial_dates,
    notion_update,
    store_compare,
)
from tools.reporting.notion.calendar_store import MirroredClient, TableClient, store_of
from tools.reporting.notion.editorial import (
    get_field,
    get_page_body_text,
    query_rows_by_filter,
    retrieve_page,
)

CALENDAR, PICTURES = "c" * 32, "d" * 32
KINDS = {
    CALENDAR: {"day": "title", "date": "date", "DoW": "rich_text", "wip": "checkbox", "text": "rich_text", "link": "url",
               "likes": "number", "follow": "number", "picture": "relation", "next": "relation", "file": "formula"},
    PICTURES: {"name": "title"},
}
COLUMNS = {"title_day": "day", "wip_checkbox": "wip", "illustration_rel": "picture", "caption_text": "text",
           "post_url": "link"}
LOG = logging.getLogger("test_calendar_store")


def row_id(number: int) -> str:
    return f"{number:032x}"


def dashed(bare_id: str) -> str:
    return _client.format_database_id(bare_id)


class Refusal(RuntimeError):
    def __init__(self, status: int) -> None:
        super().__init__(f"refused ({status})")
        self.status = status


class FakeTable:
    def __init__(self, service: "FakeService", db_id: str) -> None:
        self.service, self.kinds, self.stored = service, KINDS[db_id], service.stored[db_id]

    def describe(self) -> dict:
        return {"properties": [{"name": name, "type": kind} for name, kind in self.kinds.items()]}

    def _shown(self, found: str) -> dict:
        empty = {name: False if kind == "checkbox" else [] if kind == "relation" else None
                 for name, kind in self.kinds.items()}
        return {"id": found, "created_at": found, "edited_at": found, "values": empty | self.stored[found]}

    def _passes(self, values: dict, test: Optional[dict]) -> bool:
        if test is None:
            return True
        if "and" in test:
            return all(self._passes(values, part) for part in test["and"])
        name = test["property"]
        (kind, condition), = ((key, value) for key, value in test.items() if key != "property")
        if kind != self.kinds[name]:
            raise Refusal(422)
        (operator, wanted), = condition.items()
        value = values[name]
        return {"equals": lambda: value == wanted, "is_not_empty": lambda: bool(value),
                "on_or_after": lambda: bool(value) and value >= wanted,
                "on_or_before": lambda: bool(value) and value <= wanted}[operator]()

    def rows(self, *, filter: Optional[dict] = None, sorts: Optional[list] = None) -> list[dict]:  # noqa: A002
        return [row for row in map(self._shown, self.stored) if self._passes(row["values"], filter)]

    def row(self, wanted: str) -> dict:
        if wanted not in self.stored:
            raise Refusal(404)
        return self._shown(wanted)

    def create(self, values: dict) -> dict:
        made = row_id(1000 + len(self.stored))
        self.stored[made] = values
        return self._shown(made)

    def update(self, wanted: str, values: dict) -> dict:
        self.row(wanted)
        self.stored[wanted] |= values
        return self._shown(wanted)

    def body(self, wanted: str) -> str:
        return self.service.bodies.get(wanted, "")


class FakeService:
    def __init__(self) -> None:
        self.stored: dict[str, dict[str, dict]] = {db_id: {} for db_id in KINDS}
        self.bodies: dict[str, str] = {}

    def tables(self) -> list[dict]:
        return [{"id": "e" * 32, "owner": "another app"}, *({"id": db_id, "owner": None} for db_id in KINDS)]

    def table(self, db_id: str) -> FakeTable:
        return FakeTable(self, db_id)


class StoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.service = FakeService()
        self.days = self.service.stored[CALENDAR]
        for number in (1, 2, 3):
            self.days[row_id(number)] = {"day": f"2030010{number}", "date": f"2030-01-0{number}", "text": f"Text {number}",
                                         "picture": [row_id(50)]}
        self.service.stored[PICTURES][row_id(50)] = {"name": "a tree"}
        self.enterContext(mock.patch.object(local_tables, "ask", self._ask))
        self.tables = TableClient()

    def _ask(self, read: Any) -> Any:
        try:
            return read(self.service)
        except Refusal as err:
            raise local_tables.TableNotAvailable(str(err)) from err

    def _vendor(self) -> mock.MagicMock:
        return mock.MagicMock(**{"pages.update.return_value": {"id": "from Notion"},
                                 "pages.create.return_value": {"id": "from Notion"}})


class TableClientTests(StoreTests):
    def test_the_queue_hands_out_a_ticked_row_once(self) -> None:
        self.days[row_id(2)]["wip"] = True

        def queue() -> list:
            return _wip_rows.fetch_wip_rows(self.tables, dashed(CALENDAR), COLUMNS, None, logger=LOG)

        taken = queue()
        self.assertEqual([(row.day, row.text, row.illustration_ids) for row in taken],
                         [(date(2030, 1, 2), "Text 2", [row_id(50)])])
        self.assertIsNone(_scheduler_main.untick_wip(
            self.tables, taken[0].page_id, COLUMNS, day_title="20300102", wip_label="WIP", log=LOG))
        self.assertEqual(queue(), [])

    def test_a_row_is_found_by_its_date_and_linked_to_the_next(self) -> None:
        today = notion_update.find_row_for_date(self.tables, CALENDAR, "2030-01-01")
        updates: dict = {}
        notion_update._add_next_relation(self.tables, CALENDAR, notion_update.parse_date("2030-01-01"),
                                         today["properties"], updates, [])
        updates["likes"] = _client.prepare_notion_update("number", 7)
        notion_update.update_notion_page(self.tables, today["id"], updates)
        self.assertEqual((self.days[row_id(1)]["next"], self.days[row_id(1)]["likes"]), ([row_id(2)], 7.0))

    def test_a_text_test_on_a_link_column_is_asked_as_a_link(self) -> None:
        self.days[row_id(3)]["link"] = "https://example.com/3"
        found = query_rows_by_filter(self.tables, CALENDAR, {"and": [
            {"property": "link", "rich_text": {"is_not_empty": True}},
            {"property": "date", "date": {"on_or_after": "2030-01-01"}}]})
        self.assertEqual([row["id"] for row in found], [row_id(3)])

    def test_a_page_of_another_table_is_found_by_its_id(self) -> None:
        page = retrieve_page(self.tables, dashed(row_id(50)))
        self.assertEqual(get_field(page, "file", {"file": "name"}), "a tree")

    def test_a_page_no_table_has_says_so(self) -> None:
        with self.assertRaisesRegex(local_tables.TableNotAvailable, "not imported yet"):
            retrieve_page(self.tables, row_id(99))

    def test_missing_days_are_made_once(self) -> None:
        columns = add_editorial_dates.DEFAULT_COLUMNS
        for expected in (2, 0):
            self.assertEqual(add_editorial_dates.add_missing_dates(
                self.tables, CALENDAR, "2030-01-01", "2030-01-05", columns), expected)
        self.assertEqual(len(self.days), 5)

    def test_the_body_gives_its_code_block_and_its_text(self) -> None:
        self.service.bodies[row_id(1)] = "# text\n\n```\nOne\n\n- two *three*\n```\n\nAfter \\*it\\*"
        self.assertEqual(first_code_block_text(self.tables, row_id(1)), "One\n\n- two *three*")
        self.assertEqual(get_page_body_text(self.tables, row_id(1)), "text\nOne\n\n- two *three*\nAfter *it*")


class MirroredClientTests(StoreTests):
    def test_a_write_goes_to_both_and_notion_answers(self) -> None:
        vendor = self._vendor()
        answer = MirroredClient(vendor, self.tables).pages.update(
            page_id=dashed(row_id(1)), properties={"likes": {"number": 5}})
        self.assertEqual(answer, {"id": "from Notion"})
        vendor.pages.update.assert_called_once_with(page_id=dashed(row_id(1)), properties={"likes": {"number": 5}})
        self.assertEqual(self.days[row_id(1)]["likes"], 5)

    def test_a_table_that_fails_never_stops_the_job(self) -> None:
        client = MirroredClient(self._vendor(), self.tables)
        with self.assertLogs("notion_client_helpers", "WARNING") as logs:
            self.assertEqual(client.pages.update(page_id=row_id(99), properties={"likes": {"number": 5}}),
                             {"id": "from Notion"})
        self.assertIn("likes", logs.output[0])

    def test_a_write_notion_refuses_is_not_repeated(self) -> None:
        vendor = self._vendor()
        vendor.pages.update.side_effect = RuntimeError("refused")
        with self.assertRaises(RuntimeError):
            MirroredClient(vendor, self.tables).pages.update(page_id=row_id(1), properties={"likes": {"number": 5}})
        self.assertNotIn("likes", self.days[row_id(1)])

    def test_a_new_page_waits_for_the_import(self) -> None:
        MirroredClient(self._vendor(), self.tables).pages.create(parent={"database_id": CALENDAR}, properties={})
        self.assertEqual(len(self.days), 3)


class SettingTests(unittest.TestCase):
    def test_the_setting_picks_the_client(self) -> None:
        for setting, kind in (({}, _client.Client), ({"store": "both"}, MirroredClient), ({"store": "table"}, TableClient)):
            with self.subTest(setting=setting), mock.patch.object(_client, "load_notion_block", return_value=setting):
                self.assertIsInstance(_client.init_notion_client("unused"), kind)
                self.assertIsInstance(_client.init_notion_client("unused", store="notion"), _client.Client)

    def test_another_word_is_refused(self) -> None:
        with self.assertRaises(ValueError):
            store_of({"store": "tables"})


class ShapeTests(unittest.TestCase):
    def test_calculated_values_read_as_they_are(self) -> None:
        for kind, value in (("formula", "a"), ("formula", 3), ("formula", True), ("formula", None),
                            ("rollup", 4), ("rollup", ["a", 2, None])):
            with self.subTest(kind=kind, value=value):
                self.assertEqual(_client.extract_property_value(page_property(kind, value)), value)

    def test_a_body_with_only_a_video_has_no_text(self) -> None:
        # Its link would otherwise be taken for the clip's caption.
        self.assertEqual(body_blocks("[video](media/ab/cd.mp4)\n\n![](media/a.png)\n\n---\n\n<!-- x: only in the archive -->"), [])
        block, = body_blocks("see [the page](https://example.com)")
        self.assertEqual(block["paragraph"]["rich_text"][0]["plain_text"], "see the page")

    def test_a_longer_fence_keeps_the_one_inside(self) -> None:
        block, = body_blocks("````python\n```\nx\n```\n````")
        self.assertEqual(block["code"]["rich_text"][0]["plain_text"], "```\nx\n```")


class CompareTests(StoreTests):
    def setUp(self) -> None:
        super().setUp()
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(mock.patch.object(store_compare, "LOG_PATH", folder / "log.jsonl"))
        self.enterContext(mock.patch.object(store_compare, "load_editorial_notion", return_value=("unused", CALENDAR)))
        self.enterContext(mock.patch.object(store_compare, "load_notion_block", return_value={
            "update_fields_followers": ["follow"], "update_fields_posts": ["likes", "link"]}))
        # The vendor's side is a second table, so that one field can be changed on one side.
        self.other = FakeService()
        self.other.stored[CALENDAR] = {key: dict(values) for key, values in self.days.items()}
        self.silent = False
        self.enterContext(mock.patch.object(store_compare, "init_notion_client", self._client))

    def _client(self, _token: str, *, store: str) -> Any:
        service = self.other if store == "notion" else self.service

        def query(**kwargs: Any) -> dict:
            if self.silent and store == "table":
                raise local_tables.TableNotAvailable("no answer")
            with mock.patch.object(local_tables, "ask", lambda read: read(service)):
                return TableClient().databases.query(**kwargs)
        return SimpleNamespace(databases=SimpleNamespace(query=query))

    def _compare(self, last: int = 2) -> dict:
        return store_compare.compare(date(2030, 1, 1), date(2030, 1, last))

    def test_equal_days_count(self) -> None:
        self.other.stored[CALENDAR][row_id(1)] |= {"next": [dashed(row_id(2))], "link": ""}
        self.days[row_id(1)]["next"] = [row_id(2)]
        self.assertEqual(self._compare()["days_in_a_row"], 2)
        self.assertEqual(self._compare(last=3)["days_in_a_row"], 3)

    def test_a_difference_is_open_until_its_cause_is_written(self) -> None:
        self.days[row_id(1)]["likes"] = 5
        self.assertEqual(self._compare()["open"], {"2030-01-01": {"status": "different", "fields": ["likes"]}})
        self.assertEqual(store_compare.explain(date(2030, 1, 1), "typed by hand")["days_in_a_row"], 2)
        self.assertEqual(self._compare()["days_in_a_row"], 2)
        self.days[row_id(1)]["follow"] = 9
        self.assertEqual(list(self._compare()["open"]), ["2030-01-01"])

    def test_a_silent_store_is_not_confirmed_and_never_equal(self) -> None:
        self.silent = True
        summary = self._compare()
        self.assertEqual((summary["days_in_a_row"], {day["status"] for day in summary["open"].values()}),
                         (0, {"not confirmed"}))

    def test_a_missing_row_and_a_missing_column_are_open(self) -> None:
        del self.days[row_id(2)]
        self.assertEqual(self._compare()["open"]["2030-01-02"]["status"], "different")
        with mock.patch.object(store_compare, "load_notion_block", return_value={
                "update_fields_followers": ["gone"], "update_fields_posts": []}):
            self.assertEqual(self._compare()["open"]["2030-01-01"]["status"], "not confirmed")

    def test_the_log_has_names_and_no_values(self) -> None:
        self.days[row_id(1)]["likes"] = 918273
        self._compare()
        self.assertNotIn("918273", store_compare.LOG_PATH.read_text(encoding="utf-8"))

    def test_the_daily_run_compares_only_while_both_are_written(self) -> None:
        for store, times in (("notion", 0), ("both", 1), ("table", 0)):
            with self.subTest(store=store), \
                    mock.patch.object(reporting_pipeline, "load_full_config", return_value={"notion": {"store": store}}), \
                    mock.patch.object(store_compare, "compare", side_effect=RuntimeError("no answer")) as compare:
                reporting_pipeline._compare_calendar_stores()
                self.assertEqual(compare.call_count, times)


class ScheduleTests(StoreTests):
    def _schedule(self, client: Any, *, any_row: bool) -> dict:
        cfg = {"editorial_db_id": CALENDAR, "editorial_columns": COLUMNS, "illustrations_folder": "nowhere",
               "illustration_columns": {"image_filename": "name"}}
        planner = {"twitter": store_schedules.PLANNERS["twitter"]}
        with mock.patch.object(store_schedules, "PLANNERS", planner), \
                mock.patch.object(store_schedules, "load_block", return_value=cfg):
            return store_schedules.build(store_schedules.read_only(client, any_row=any_row), [date(2030, 1, 1)])

    def test_an_unticked_week_is_built_only_when_asked(self) -> None:
        self.assertEqual(self._schedule(self.tables, any_row=False), {"twitter": {}})
        self.assertEqual(list(self._schedule(self.tables, any_row=True)["twitter"]), ["20300101"])

    def test_a_change_in_one_store_is_named(self) -> None:
        before = self._schedule(self.tables, any_row=True)
        self.assertEqual(store_schedules.differences(before, self._schedule(self.tables, any_row=True)), [])
        self.days[row_id(1)]["text"] = "Other"
        self.assertEqual(store_schedules.differences(before, self._schedule(self.tables, any_row=True)),
                         ["twitter 20300101: not the same"])
        self.assertEqual(store_schedules.differences(before, {"twitter": {}}), ["twitter 20300101: only in Notion"])

    def test_it_cannot_write(self) -> None:
        with self.assertRaises(RuntimeError):
            store_schedules.read_only(self.tables, any_row=True).pages.update(page_id=row_id(1), properties={})


if __name__ == "__main__":
    unittest.main()

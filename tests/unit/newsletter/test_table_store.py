"""The newsletter pipeline on the local tables (``newsletter_archive.source`` = ``table``).

The service is an in-memory stand-in with invented rows that answers the client module's calls the
pipeline makes: no network, no Notion, and no row of a real table.
"""

from __future__ import annotations

import logging
import sys
import types
import unittest
import unittest.mock
from datetime import date
from pathlib import Path
from typing import Any, Dict, List, Optional

REPO_ROOT = Path(__file__).resolve().parents[3]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from notion_client import Client  # noqa: E402

from common.local_pages import page_property  # noqa: E402
from tools.newsletter import (  # noqa: E402
    build_newsletter,
    normalize_url,
    notion_io,
    pipeline,
    schedule_editions,
    table_store,
)
from tools.newsletter.cache import CacheState  # noqa: E402
from tools.newsletter.triage import handoff  # noqa: E402

TODAY = date(2030, 1, 5)
TOPIC = "innovation"
ROLLUPS = {"innovation": "n innov", "leadership and management": "n leader"}
KINDS = {
    "articles": {"article": "title", "link": "url", "summary": "rich_text", "topic": "select", "type": "select",
                 "news": "relation", "author or source": "relation", "star": "checkbox", "niche": "multi_select",
                 "created": "created_time"},
    "editions": {"number": "title", "Date": "date", "n innov": "rollup", "n leader": "rollup"},
    "authors": {"name": "title", "topic": "select"},
}


class FakeTable:
    def __init__(self, service: "FakeService", name: str) -> None:
        self.service, self.name, self.stored = service, name, service.stored[name]

    def describe(self) -> Dict[str, Any]:
        return {"properties": [{"name": name, "type": kind} for name, kind in KINDS[self.name].items()]}

    def _shown(self, row: Dict[str, Any]) -> Dict[str, Any]:
        values = {name: None for name in KINDS[self.name]} | row["values"]
        if self.name == "editions":
            linked = [art["values"] for art in self.service.stored["articles"] if row["id"] in art["values"]["news"]]
            values |= {rollup: sum(art["topic"] == topic for art in linked) for topic, rollup in ROLLUPS.items()}
        return {"id": row["id"], "created_at": row["created_at"], "edited_at": row["created_at"], "values": values}

    def rows(self, *, filter: Optional[Dict[str, Any]] = None, sorts: Optional[List[Dict[str, Any]]] = None
             ) -> List[Dict[str, Any]]:
        self.service.queries.append((self.name, filter, sorts))
        found = [self._shown(row) for row in self.stored]
        if filter and "property" in filter:
            (test, wanted), = next(part for name, part in filter.items() if name != "property").items()
            passes = {"on_or_after": lambda value: value and value >= wanted, "equals": lambda value: value == wanted,
                      "contains": lambda value: wanted in value}[test]
            found = [row for row in found if passes(row["values"][filter["property"]])]
        sort = sorts[0]
        return sorted(found, key=lambda row: row["values"][sort["property"]] if "property" in sort else row["created_at"],
                      reverse=sort["direction"] == "descending")

    def create(self, values: Dict[str, Any]) -> Dict[str, Any]:
        row = {"id": f"{self.name}-{len(self.stored)}", "created_at": f"2030-01-01T00:00:{len(self.stored):02d}Z",
               "values": values}
        self.stored.append(row)
        return self._shown(row)

    def update(self, row_id: str, values: Dict[str, Any]) -> Dict[str, Any]:
        row = next(row for row in self.stored if row["id"] == row_id)
        row["values"] |= values
        return self._shown(row)


class FakeService:
    def __init__(self) -> None:
        self.stored: Dict[str, List[Dict[str, Any]]] = {name: [] for name in KINDS}
        self.bodies: Dict[str, str] = {}
        self.queries: List[Any] = []

    def table(self, name: str) -> FakeTable:
        return FakeTable(self, name)

    def save_page(self, table: str, *, url: str, title: str, markdown: str, values: Dict[str, Any],
                  url_property: str) -> Dict[str, Any]:
        found = next((row for row in self.table(table).stored if row["values"][url_property] == url), None)
        if found:
            return {"created": False, "row": self.table(table)._shown(found)}
        row = self.table(table).create({**values, "article": title, url_property: url})
        self.bodies[row["id"]] = markdown
        return {"created": True, "row": row}


class TableStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.service = FakeService()
        self.cfg = {
            "notion": {"api_token": "unused"},
            "newsletter_archive": {
                "source": "table", "articles_db_id": "articles", "newsletter_db_id": "editions",
                "connections_db_id": "authors", "topic_to_rollup": ROLLUPS, "newsletter_category_cap": 2,
                "llm_hub_base_url": "http://unused", "llm_model": "m", "fuzzy_author_threshold": 88,
            },
        }
        self.enterContext(unittest.mock.patch.object(table_store.local_tables, "ask", lambda read: read(self.service)))
        for module in (notion_io, build_newsletter, handoff):
            self.enterContext(unittest.mock.patch.object(module, "load_full_config", return_value=self.cfg))
        self.client = notion_io.init_client("unused")
        self.cache = CacheState(fuzzy_threshold=88)
        for number, day in (("N001", date(2030, 1, 1)), ("N002", date(2030, 1, 8)), ("N003", date(2030, 1, 15))):
            notion_io.create_newsletter_edition(self.client, newsletter_db_id="editions", number=number, edition_date=day)

    def _save(self, link: str, *, title: str = "A title", edition: str = "editions-1", topic: str = TOPIC,
              author_id: Optional[str] = None, body: str = "Text") -> Dict[str, Any]:
        return notion_io.create_article(
            self.client, articles_db_id="articles", title=title, link=link, summary="Short", topic=topic,
            author_id=author_id, newsletter_id=edition, body_text=body, cache=self.cache)

    def _pick(self, topic: str = TOPIC) -> Optional[str]:
        page = notion_io.pick_newsletter(self.client, newsletter_db_id="editions", topic=topic,
                                         topic_to_rollup=ROLLUPS, category_cap=2, today=TODAY)
        return page and notion_io.read_title(page, "number")

    def test_the_setting_picks_the_store(self) -> None:
        self.assertIsInstance(self.client, table_store.TableStore)
        for archive in ({}, {"source": "notion"}):
            self.cfg["newsletter_archive"] = archive
            self.assertIsInstance(notion_io.init_client("t"), Client)
        self.cfg["newsletter_archive"] = {"source": "tabel"}
        with self.assertRaisesRegex(ValueError, "newsletter_archive.source"):
            notion_io.init_client("t")

    def test_archiving_writes_the_row_its_links_and_its_body_and_moves_the_count(self) -> None:
        art = types.SimpleNamespace(title="A title", author="Ada Example", body_text="First line. " * 30 + "\n\n Second ")

        def archive() -> str:
            return pipeline.process_url(url="https://a.example/x", page=None, client=self.client, cache=self.cache,
                                        archive_cfg=self.cfg["newsletter_archive"], write=True, logger=logging.getLogger("t"))

        with unittest.mock.patch.object(pipeline.extractor, "extract", return_value=art), \
                unittest.mock.patch.object(pipeline.classifier, "classify", return_value=TOPIC), \
                unittest.mock.patch.object(pipeline.summarizer, "summarize", return_value="Short"), \
                unittest.mock.patch.object(notion_io, "date", unittest.mock.Mock(today=lambda: TODAY)):
            self.assertEqual(archive(), pipeline.CREATED)
            self.assertEqual(archive(), pipeline.SKIPPED)
        row, = self.service.stored["articles"]
        self.assertEqual(row["values"], {
            "article": "A title", "link": "https://a.example/x", "summary": "Short", "topic": TOPIC, "type": "article",
            "news": ["editions-1"], "author or source": ["authors-0"]})
        self.assertEqual(self.service.stored["authors"][0]["values"], {"name": "Ada Example", "topic": TOPIC})
        self.assertEqual(self.service.bodies[row["id"]], ("First line. " * 30).strip() + "\n\nSecond")
        editions = list(notion_io.iter_newsletter_editions(self.client, newsletter_db_id="editions"))
        self.assertEqual([notion_io.read_rollup_number(page, "n innov") for page in editions], [0, 1, 0])

    def test_a_link_the_cache_missed_writes_nothing(self) -> None:
        first = self._save("https://a.example/x")
        with self.assertLogs("newsletter_archive.notion_io", "WARNING") as logs:
            again = self._save("https://a.example/x", title="Other")
        self.assertEqual((again["id"], len(self.service.stored["articles"])), (first["id"], 1))
        self.assertIn("nothing written", logs.output[0])

    def test_the_edition_is_the_first_one_to_come_with_room_for_the_topic(self) -> None:
        self.assertEqual(self._pick(), "N002")
        self._save("https://a.example/1")
        self.assertEqual(self._pick(), "N002")
        self._save("https://a.example/2")
        self.assertEqual((self._pick(), self._pick("leadership and management")), ("N003", "N002"))
        self._save("https://a.example/3", edition="editions-2")
        self._save("https://a.example/4", edition="editions-2")
        self.assertIsNone(self._pick())

    def test_the_cache_reads_links_and_authors_newest_first(self) -> None:
        author = notion_io.create_connection(self.client, connections_db_id="authors", name="Ada Example", topic=TOPIC,
                                             cache=self.cache)
        self._save("https://www.a.example/x/?utm_source=mail", author_id=author.page_id)
        cache = notion_io.hydrate_cache(self.client, articles_db_id="articles", connections_db_id="authors",
                                        fuzzy_threshold=88)
        self.assertTrue(cache.find_article("https://a.example/x"))
        self.assertEqual(cache.find_author("ada example").page_id, author.page_id)
        self.assertEqual(self.service.queries[-1], ("articles", None, [{"timestamp": "created_at", "direction": "descending"}]))

    def test_an_issue_is_built_from_the_tables(self) -> None:
        self._save("https://a.example/b", title="Beta")
        self._save("https://a.example/a", title="Alpha")
        starred = self._save("https://a.example/z", title="Zeta")
        self._save("https://a.example/other", title="Of another edition", edition="editions-2")
        self.service.table("articles").update(starred["id"], {"star": True, "niche": ["tools"]})
        builder = build_newsletter.NotionClient()
        builder.articles_db_id, builder.newsletter_db_id = "articles", "editions"
        articles = builder.get_related_articles(builder.find_newsletter_by_title("N002")["id"])
        grouped = build_newsletter.group_articles_by_topic(articles)
        self.assertEqual([name for name, _url in grouped[TOPIC]], ["Zeta", "Alpha", "Beta"])
        self.assertEqual(build_newsletter.extract_article_data(next(a for a in articles if a["id"] == starred["id"])),
                         ("Zeta", "https://a.example/z", TOPIC, True, ["tools"]))
        self.assertEqual(set(build_newsletter.build_article_summary_map(articles).values()), {"Short"})

    def test_the_buffer_of_editions_is_read_from_the_dates(self) -> None:
        state = schedule_editions.read_buffer_state(self.client, newsletter_db_id="editions", today=TODAY)
        self.assertEqual((state.latest_label, state.latest_date, state.future_count), ("N003", date(2030, 1, 15), 2))

    def test_a_normalised_link_is_written_back(self) -> None:
        page = self._save("https://a.example/x?utm_source=mail")
        normalizer = normalize_url.NotionURLNormalizer.__new__(normalize_url.NotionURLNormalizer)
        normalizer.client = self.client
        self.assertTrue(normalizer._update_page(page["id"], "https://a.example/x"))
        self.assertEqual(self.service.stored["articles"][0]["values"]["link"], "https://a.example/x")

    def test_a_reviewed_window_leaves_no_comment_and_keeps_its_line(self) -> None:
        client = unittest.mock.MagicMock()
        with unittest.mock.patch.object(handoff, "load_state", return_value={}), \
                unittest.mock.patch.object(handoff.db, "get_run", return_value={"window_end": "2030-01-04"}), \
                unittest.mock.patch.object(handoff, "save_state") as saved:
            result = handoff.mark_reviewed(1, line="until … > included", page_id="p", client=client)
        client.comments.create.assert_not_called()
        self.assertIsNone(result["comment_id"])
        state = saved.call_args[0][0]
        self.assertEqual((state["reviewed_until"], state["watermarks"][0]["line"]), ("2030-01-04", "until … > included"))


class ShapeTests(unittest.TestCase):
    def test_a_date_loses_its_end_and_its_zone(self) -> None:
        for value, start, end in (("2030-01-01", "2030-01-01", None), ("2030-01-01/2030-01-02", "2030-01-01", "2030-01-02"),
                                  ("2030-01-01T10:00:00[Europe/Madrid]", "2030-01-01T10:00:00", None)):
            self.assertEqual(page_property("date", value)["date"], {"start": start, "end": end})
        self.assertIsNone(page_property("date", None)["date"])

    def test_the_body_reads_as_the_text_it_was(self) -> None:
        self.assertEqual(
            table_store.body_markdown("# One\n\n  1. two *three* \n- four [x](y)\n2030 <b> & &amp;\n"),
            "\\# One\n\n1\\. two \\*three\\*\n\n\\- four \\[x\\](y)\n\n2030 \\<b> & \\&amp;")
        self.assertEqual(table_store.body_markdown(""), "")


if __name__ == "__main__":
    unittest.main()

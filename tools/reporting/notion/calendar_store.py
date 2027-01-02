"""The store behind the calendar jobs: Notion, the local data service, or both.

``notion.store`` in ``config.json`` picks it for every job at once, because a calendar that half
its jobs write elsewhere is wrong in both places:

* ``notion`` (the default): as the vendor's SDK does it.
* ``both``: Notion answers and is written first; each write is then repeated in the local table.
  A table that is silent or refuses is logged and never stops a job.
* ``table``: the local tables alone.

The objects here answer the few SDK calls the jobs make (``databases.query``, ``pages.retrieve``,
``pages.update``, ``pages.create``, ``blocks.children.list``), so no job knows which store it has.
"""

from __future__ import annotations

import logging
from types import SimpleNamespace
from typing import Any, Optional

from common import local_tables
from common.local_pages import LocalPages, body_blocks

logger = logging.getLogger("notion_client_helpers")

STORES = ("notion", "both", "table")
_TEXT_KINDS = frozenset({"title", "rich_text", "url", "email", "phone_number"})


def store_of(notion_cfg: dict) -> str:
    """Where the calendar lives, from the ``notion`` block of ``config.json``."""
    store = notion_cfg.get("store", "notion")
    if store not in STORES:
        raise ValueError(f"notion.store must be one of {', '.join(STORES)}, not {store!r}")
    return store


def bare(page_id: str) -> str:
    """An id without dashes, the form the local tables use."""
    return page_id.replace("-", "")


class CalendarTables(LocalPages):
    """The local tables, with a page found by its id alone."""

    def _table_for(self, page_id: str) -> str:
        """The table that has this row: the known ones first, then every other imported one."""
        if page_id not in self._table_of:
            def find(database: Any) -> Optional[str]:
                imported = [table["id"] for table in database.tables() if not table.get("owner")]
                for db_id in sorted(imported, key=lambda db_id: db_id not in self._kinds):
                    try:
                        database.table(db_id).row(page_id)
                    except RuntimeError as err:
                        if getattr(err, "status", None) != 404:
                            raise
                    else:
                        return db_id
                return None

            found = local_tables.ask(find)
            if found is None:
                raise local_tables.TableNotAvailable(f"no table has the row {page_id}: it was not imported yet")
            self._table_of[page_id] = found
        return self._table_of[page_id]

    def retrieve(self, page_id: str) -> dict:
        page_id = bare(page_id)
        db_id = self._table_for(page_id)
        return self.page(db_id, local_tables.ask(lambda database: database.table(db_id).row(page_id)))

    def update(self, page_id: str, properties: dict) -> dict:
        page_id = bare(page_id)
        self._table_for(page_id)
        return super().update(page_id, properties)

    def blocks(self, page_id: str) -> list[dict]:
        page_id = bare(page_id)
        db_id = self._table_for(page_id)
        return body_blocks(local_tables.ask(lambda database: database.table(db_id).body(page_id)))

    def own_filter(self, db_id: str, query_filter: Optional[dict]) -> Optional[dict]:
        """The filter with each text test under the column's own type.

        Notion takes a ``rich_text`` test on a url column; the service asks for ``url``.
        """
        if query_filter is None:
            return None
        for joined in ("and", "or"):
            if joined in query_filter:
                return {joined: [self.own_filter(db_id, part) for part in query_filter[joined]]}
        kind = self.kinds(db_id).get(query_filter.get("property", ""))
        return {kind if name in _TEXT_KINDS and kind in _TEXT_KINDS else name: value
                for name, value in query_filter.items()}


class TableClient:
    """The SDK calls of the calendar jobs, answered by the local tables."""

    def __init__(self) -> None:
        self._tables = CalendarTables()
        self.databases = SimpleNamespace(query=self._query)
        self.pages = SimpleNamespace(
            retrieve=lambda *, page_id: self._tables.retrieve(page_id),
            update=lambda *, page_id, properties: self._tables.update(page_id, properties),
            create=lambda *, parent, properties: self._tables.create(bare(parent["database_id"]), properties),
        )
        self.blocks = SimpleNamespace(children=SimpleNamespace(list=self._children))

    def _query(self, *, database_id: str, filter: Optional[dict] = None, sorts: Optional[list] = None) -> dict:  # noqa: A002
        db_id = bare(database_id)
        pages = self._tables.pages(db_id, query_filter=self._tables.own_filter(db_id, filter), sorts=sorts)
        return {"results": pages, "has_more": False, "next_cursor": None}

    def _children(self, *, block_id: str, page_size: int = 100) -> dict:
        return {"results": self._tables.blocks(block_id), "has_more": False, "next_cursor": None}


class MirroredClient:
    """Notion, with each write repeated in the local tables once Notion has taken it."""

    def __init__(self, notion: Any, tables: Any) -> None:
        self._notion, self._tables = notion, tables
        self.databases, self.blocks = notion.databases, notion.blocks
        self.pages = SimpleNamespace(retrieve=notion.pages.retrieve, update=self._update, create=self._create)

    def _update(self, *, page_id: str, properties: dict) -> dict:
        page = self._notion.pages.update(page_id=page_id, properties=properties)
        try:
            self._tables.pages.update(page_id=page_id, properties=properties)
            logger.info("🪞 Repeated in the local table: page=%s, %d field(s)", page_id, len(properties))
        except Exception as err:  # noqa: BLE001 — Notion has the write, so nothing here may fail the job
            logger.warning("⚠️ Not repeated in the local table: page=%s, fields %s: %s",
                           page_id, sorted(properties), err)
        return page

    def _create(self, *, parent: dict, properties: dict) -> dict:
        page = self._notion.pages.create(parent=parent, properties=properties)
        # A row made in the table would get an id of its own, and the next import would bring this one beside it.
        logger.info("ℹ️ New page %s reaches the local table with the next import", page.get("id"))
        return page

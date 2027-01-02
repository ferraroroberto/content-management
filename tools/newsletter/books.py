"""One-book lookup for the Substack draft's book-recommendation section.

Finds the book linked to a given newsletter through its "\U0001F4F0 newsletter"
relation. ``newsletter_archive.books_source`` says where: ``notion`` (the default)
or ``table``, the local copy of the same database. The newsletter and its book are
entered in Notion the week the draft is built and the table follows only when it is
imported, so ``table`` is for when the newsletter pipeline writes there too. A
newsletter the table does not have is an error, never "no book".
"""

from __future__ import annotations

import logging
from typing import Any, Optional, TypedDict

from common import local_tables
from common.loader import load_full_config
from tools.reporting.notion._client import extract_property_value, init_notion_client
from tools.reporting.notion.editorial import query_rows_by_filter

# Column names as they exist in the live "books" Notion DB (see
# tools/reporting/notion/database_sample/books_fb47feb4fc974def8385e6a865aa68ba_structure.json).
_TITLE_TO_COPY_PROP = "title to copy"
_AUTHOR_TO_COPY_PROP = "author to copy"
_URL_PROP = "url"
_NEWSLETTER_RELATION_PROP = "\U0001F4F0 newsletter"  # "📰 newsletter"


class BookRecommendation(TypedDict):
    title: str
    author: str
    url: str


def _rows_from_notion(cfg: dict, newsletter_page_id: str) -> Optional[list[dict[str, Any]]]:
    """Values by property name of each linked book, or ``None`` when Notion could not be opened."""
    notion = init_notion_client(cfg["notion"]["api_token"])
    if notion is None:
        logging.error("❌ Could not initialize Notion client for the books lookup")
        return None
    rows = query_rows_by_filter(
        notion,
        cfg["newsletter_archive"]["books_db_id"],
        {"property": _NEWSLETTER_RELATION_PROP, "relation": {"contains": newsletter_page_id}},
    )
    return [{name: extract_property_value(prop) for name, prop in row["properties"].items()} for row in rows]


def _rows_from_table(cfg: dict, newsletter_page_id: str) -> list[dict[str, Any]]:
    """The same from the local table."""
    archive = cfg["newsletter_archive"]

    def read(database: Any) -> list[dict[str, Any]]:
        # Refused with unknown_row when the newsletter was never imported.
        database.table(archive["newsletter_db_id"]).row(newsletter_page_id)
        rows = database.table(archive["books_db_id"]).rows(
            filter={"property": _NEWSLETTER_RELATION_PROP, "relation": {"contains": newsletter_page_id}},
            sorts=[{"timestamp": "created_at", "direction": "descending"}])  # Notion's own order without a sort
        return [row["values"] for row in rows]

    return local_tables.ask(read)


def find_book_for_newsletter(newsletter_page_id: str) -> Optional[BookRecommendation]:
    """Return the book linked to this newsletter, by its page id, or ``None``.

    Uses the denormalized ``title to copy`` / ``author to copy`` formula
    properties instead of resolving the ``author`` relation to the connections
    DB — they already hold plain, copy-ready text.
    """
    cfg = load_full_config()
    source = cfg["newsletter_archive"].get("books_source", "notion")
    if source not in ("notion", "table"):
        raise ValueError(f"newsletter_archive.books_source must be notion or table, not {source!r}")
    rows = _rows_from_table(cfg, newsletter_page_id) if source == "table" else _rows_from_notion(cfg, newsletter_page_id)
    if rows is None:
        return None
    if not rows:
        logging.info("📖 No book linked to this newsletter")
        return None
    if len(rows) > 1:
        logging.warning("⚠️ Multiple books linked to this newsletter — using the first")

    title, author, url = (
        str(rows[0].get(name) or "").strip() for name in (_TITLE_TO_COPY_PROP, _AUTHOR_TO_COPY_PROP, _URL_PROP)
    )
    if not title or not url:
        logging.warning("⚠️ Book row missing title/url — skipping the book section")
        return None
    return {"title": title, "author": author, "url": url}

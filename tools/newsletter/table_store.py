"""The newsletter's rows in the local data service, in the page shape the pipeline reads.

``newsletter_archive.source`` picks the store: ``notion`` (the default) or ``table``. With
``table``, ``notion_io.init_client`` gives a :class:`TableStore`, and ``notion_io`` asks it
instead of Notion. A row becomes a page with the same property names and types, so nothing that
reads a page has to know where it came from, and a ``properties`` payload written for Notion is
read back to plain values here.
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

from common import local_tables

SOURCES = ("notion", "table")

_MARKDOWN = re.compile(r"[\\`*_\[\]<~]|&(?=#?\w+;)")
_MARKDOWN_LINE_START = re.compile(r"^(?:[#>+=|-]|\d+(?=[.)]))")


def source_of(archive_cfg: Dict[str, Any]) -> str:
    """Where the newsletter's rows live, from the ``newsletter_archive`` block."""
    source = archive_cfg.get("source", "notion")
    if source not in SOURCES:
        raise ValueError(f"newsletter_archive.source must be notion or table, not {source!r}")
    return source


def _rich_text(value: Optional[str]) -> List[Dict[str, Any]]:
    return [{"type": "text", "plain_text": value, "text": {"content": value}}] if value else []


def _date(value: Optional[str]) -> Optional[Dict[str, Any]]:
    """``2020-01-31`` or ``start/end``, either with a time zone in brackets after it."""
    if not value:
        return None
    start, _, end = value.split("[")[0].strip().partition("/")
    return {"start": start, "end": end or None}


def _property(kind: str, value: Any) -> Dict[str, Any]:
    """One value of a row as the page property Notion gives for it."""
    if kind in ("title", "rich_text"):
        inner: Any = _rich_text(value)
    elif kind in ("select", "status"):
        inner = {"name": value} if value else None
    elif kind == "multi_select":
        inner = [{"name": name} for name in value or []]
    elif kind == "relation":
        inner = [{"id": row} for row in value or []]
    elif kind == "date":
        inner = _date(value)
    elif kind == "rollup":
        # The pipeline reads counts only; a list or a text has no number to read.
        inner = {"type": "number", "number": value if isinstance(value, (int, float)) else None}
    else:
        inner = value
    return {"type": kind, kind: inner}


def _plain(payload: Dict[str, Any]) -> Any:
    """The value in a property payload written for Notion."""
    (kind, inner), = payload.items()
    if kind in ("title", "rich_text"):
        return "".join(part["text"]["content"] for part in inner)
    if kind == "select":
        return inner["name"]
    if kind == "relation":
        return [row["id"] for row in inner]
    if kind == "date":
        return inner["start"]
    if kind == "url":
        return inner
    raise ValueError(f"no value known for a {kind} payload")


def _values(properties: Dict[str, Any]) -> Dict[str, Any]:
    return {name: _plain(payload) for name, payload in properties.items()}


def _escaped(line: str) -> str:
    line = _MARKDOWN.sub(r"\\\g<0>", line)
    start = _MARKDOWN_LINE_START.match(line)
    if not start:
        return line
    # A list number is escaped at its dot, any other mark at the mark itself.
    at = start.end() if start.group().isdigit() else 0
    return f"{line[:at]}\\{line[at:]}"


def body_markdown(text: str) -> str:
    """Plain text as Markdown that reads the same: a paragraph per line, nothing in it formatted."""
    paragraphs = (line.strip() for line in (text or "").split("\n"))
    return "\n\n".join(_escaped(line) for line in paragraphs if line)


class TableStore:
    """Reads and writes the tables by the ids of the databases they were imported from."""

    def __init__(self) -> None:
        self._kinds: Dict[str, Dict[str, str]] = {}
        # A page is updated by its id alone, and the service asks for its table too.
        self._table_of: Dict[str, str] = {}

    def pages(self, db_id: str, *, query_filter: Optional[Dict[str, Any]] = None,
              sorts: Optional[List[Dict[str, Any]]] = None) -> List[Dict[str, Any]]:
        """Every row that passes; without ``sorts`` the newest first, which is Notion's own order."""
        newest_first = [{"timestamp": "created_at", "direction": "descending"}]
        rows = local_tables.ask(
            lambda database: database.table(db_id).rows(filter=query_filter, sorts=sorts or newest_first))
        return [self._page(db_id, row) for row in rows]

    def create(self, db_id: str, properties: Dict[str, Any]) -> Dict[str, Any]:
        values = _values(properties)
        return self._page(db_id, local_tables.ask(lambda database: database.table(db_id).create(values)))

    def save_article(self, db_id: str, properties: Dict[str, Any], body_text: str) -> Tuple[bool, Dict[str, Any]]:
        """Saves the row, its links and its body in one transaction, once per address.

        Returns whether it was created, and the page: the one that was there when it was not.
        """
        values = _values(properties)
        title, link = values.pop("article"), values.pop("link")
        saved = local_tables.ask(lambda database: database.save_page(
            db_id, url=link, title=title, markdown=body_markdown(body_text), values=values, url_property="link"))
        return saved["created"], self._page(db_id, saved["row"])

    def update(self, page_id: str, properties: Dict[str, Any]) -> Dict[str, Any]:
        """Writes a page that this store has read or made."""
        db_id, values = self._table_of[page_id], _values(properties)
        return self._page(db_id, local_tables.ask(lambda database: database.table(db_id).update(page_id, values)))

    def _page(self, db_id: str, row: Dict[str, Any]) -> Dict[str, Any]:
        if db_id not in self._kinds:
            described = local_tables.ask(lambda database: database.table(db_id).describe())
            self._kinds[db_id] = {prop["name"]: prop["type"] for prop in described["properties"]}
        kinds = self._kinds[db_id]
        self._table_of[row["id"]] = db_id
        return {
            "id": row["id"], "created_time": row["created_at"], "last_edited_time": row["edited_at"],
            "properties": {name: _property(kinds[name], value) for name, value in row["values"].items()},
        }

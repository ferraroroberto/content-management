"""Rows of the local data service in the page shape Notion gives, and its payloads read back.

A row becomes a page with the same property names and types, so nothing that reads a page has to
know where it came from, and a ``properties`` payload written for Notion becomes plain values.
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from common import local_tables

_FENCE = re.compile(r"^(`{3,})[^`]*$")
_HEADING = re.compile(r"^(#{1,3}) +")
# A picture, a file, a line across or a note of the importer: Notion gives these blocks no text.
_NO_TEXT = re.compile(r"!\[.*\]\(.*\)|\[(?:video|file|pdf|audio)\]\(.*\)|---|<!--.*-->")
_LINK = re.compile(r"(?<!\\)\[((?:\\.|[^\]\\])*)\]\([^)\s]*\)")
_ESCAPED = re.compile(r"\\([^\w\s])")


def rich_text(value: Optional[str]) -> List[Dict[str, Any]]:
    return [{"type": "text", "plain_text": value, "text": {"content": value}}] if value else []


def _date(value: Optional[str]) -> Optional[Dict[str, Any]]:
    """``2020-01-31`` or ``start/end``, either with a time zone in brackets after it."""
    if not value:
        return None
    start, _, end = value.split("[")[0].strip().partition("/")
    return {"start": start, "end": end or None}


def _typed(value: Any) -> Dict[str, Any]:
    """A calculated value under the type it has; an empty one is an empty text."""
    kind = "boolean" if isinstance(value, bool) else "number" if isinstance(value, (int, float)) else "string"
    return {"type": kind, kind: value}


def _rollup(value: Any) -> Dict[str, Any]:
    if isinstance(value, list):
        return {"type": "array", "array": [{"type": "formula", "formula": _typed(item)} for item in value]}
    # A rollup of one value that is not a number has none to read.
    return {"type": "number", "number": value if isinstance(value, (int, float)) else None}


def page_property(kind: str, value: Any) -> Dict[str, Any]:
    """One value of a row as the page property Notion gives for it."""
    if kind in ("title", "rich_text"):
        inner: Any = rich_text(value)
    elif kind in ("select", "status"):
        inner = {"name": value} if value else None
    elif kind == "multi_select":
        inner = [{"name": name} for name in value or []]
    elif kind == "relation":
        inner = [{"id": row} for row in value or []]
    elif kind == "date":
        inner = _date(value)
    elif kind == "rollup":
        inner = _rollup(value)
    elif kind == "formula":
        inner = _typed(value)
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
    if kind in ("url", "number", "checkbox"):
        return inner
    raise ValueError(f"no value known for a {kind} payload")


def plain_values(properties: Dict[str, Any]) -> Dict[str, Any]:
    return {name: _plain(payload) for name, payload in properties.items()}


def body_blocks(markdown: str) -> List[Dict[str, Any]]:
    """A row's Markdown body as the text blocks Notion lists: each fenced part whole, any other line one block."""
    blocks: List[Dict[str, Any]] = []
    fence: Optional[str] = None
    code: List[str] = []
    for line in markdown.split("\n"):
        if fence is not None:
            if line == fence:
                blocks.append({"type": "code", "code": {"rich_text": rich_text("\n".join(code))}})
                fence = None
            else:
                code.append(line)
        elif opening := _FENCE.match(line):
            fence, code = opening.group(1), []
        elif line.strip() and not _NO_TEXT.fullmatch(line.strip()):
            heading = _HEADING.match(line)
            kind = f"heading_{len(heading.group(1))}" if heading else "paragraph"
            text = _ESCAPED.sub(r"\1", _LINK.sub(r"\1", line[heading.end():] if heading else line))
            blocks.append({"type": kind, kind: {"rich_text": rich_text(text)}})
    return blocks


class LocalPages:
    """Reads and writes the tables by the ids of the databases they were imported from."""

    def __init__(self) -> None:
        self._kinds: Dict[str, Dict[str, str]] = {}
        # A page is known by its id alone, and the service asks for its table too.
        self._table_of: Dict[str, str] = {}

    def kinds(self, db_id: str) -> Dict[str, str]:
        """The type of each property of a table, by name."""
        if db_id not in self._kinds:
            described = local_tables.ask(lambda database: database.table(db_id).describe())
            self._kinds[db_id] = {prop["name"]: prop["type"] for prop in described["properties"]}
        return self._kinds[db_id]

    def pages(self, db_id: str, *, query_filter: Optional[Dict[str, Any]] = None,
              sorts: Optional[List[Dict[str, Any]]] = None) -> List[Dict[str, Any]]:
        """Every row that passes; without ``sorts`` the newest first, which is Notion's own order."""
        newest_first = [{"timestamp": "created_at", "direction": "descending"}]
        rows = local_tables.ask(
            lambda database: database.table(db_id).rows(filter=query_filter, sorts=sorts or newest_first))
        return [self.page(db_id, row) for row in rows]

    def create(self, db_id: str, properties: Dict[str, Any]) -> Dict[str, Any]:
        values = plain_values(properties)
        return self.page(db_id, local_tables.ask(lambda database: database.table(db_id).create(values)))

    def update(self, page_id: str, properties: Dict[str, Any]) -> Dict[str, Any]:
        """Writes a page that this store has read or made."""
        db_id, values = self._table_of[page_id], plain_values(properties)
        return self.page(db_id, local_tables.ask(lambda database: database.table(db_id).update(page_id, values)))

    def page(self, db_id: str, row: Dict[str, Any]) -> Dict[str, Any]:
        kinds = self.kinds(db_id)
        self._table_of[row["id"]] = db_id
        return {
            "id": row["id"], "created_time": row["created_at"], "last_edited_time": row["edited_at"],
            "properties": {name: page_property(kinds[name], value) for name, value in row["values"].items()},
        }

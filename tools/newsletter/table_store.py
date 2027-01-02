"""The newsletter's rows in the local data service, in the page shape the pipeline reads.

``newsletter_archive.source`` picks the store: ``notion`` (the default) or ``table``. With
``table``, ``notion_io.init_client`` gives a :class:`TableStore`, and ``notion_io`` asks it
instead of Notion. ``common/local_pages.py`` gives its rows the page shape the pipeline reads.
"""

from __future__ import annotations

import re
from typing import Any, Dict, Tuple

from common import local_tables
from common.local_pages import LocalPages, plain_values

SOURCES = ("notion", "table")

_MARKDOWN = re.compile(r"[\\`*_\[\]<~]|&(?=#?\w+;)")
_MARKDOWN_LINE_START = re.compile(r"^(?:[#>+=|-]|\d+(?=[.)]))")


def source_of(archive_cfg: Dict[str, Any]) -> str:
    """Where the newsletter's rows live, from the ``newsletter_archive`` block."""
    source = archive_cfg.get("source", "notion")
    if source not in SOURCES:
        raise ValueError(f"newsletter_archive.source must be notion or table, not {source!r}")
    return source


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


class TableStore(LocalPages):
    """The newsletter's tables."""

    def save_article(self, db_id: str, properties: Dict[str, Any], body_text: str) -> Tuple[bool, Dict[str, Any]]:
        """Saves the row, its links and its body in one transaction, once per address.

        Returns whether it was created, and the page: the one that was there when it was not.
        """
        values = plain_values(properties)
        title, link = values.pop("article"), values.pop("link")
        saved = local_tables.ask(lambda database: database.save_page(
            db_id, url=link, title=title, markdown=body_markdown(body_text), values=values, url_property="link"))
        return saved["created"], self.page(db_id, saved["row"])

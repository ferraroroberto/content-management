"""Read + write of the newsletter's rows, for the whole newsletter pipeline.

The rows live in Notion or in the local data service, as ``newsletter_archive.source`` says;
every function here takes the client ``init_client`` gave and answers the same for both.
"""

from __future__ import annotations

import logging
import time
from datetime import date
from typing import Any, Callable, Dict, Iterator, List, Optional, TypeVar, Union

from notion_client import Client
from notion_client.errors import (
    APIResponseError,
    HTTPResponseError,
    RequestTimeoutError,
)

from common.loader import load_full_config
from tools.newsletter.cache import CacheState, Connection, canonicalize_url
from tools.newsletter.table_store import TableStore, source_of

logger = logging.getLogger("newsletter_archive.notion_io")

NOTION_RICH_TEXT_LIMIT = 2000
NOTION_BLOCK_LIMIT = 100

T = TypeVar("T")
Store = Union[Client, TableStore]


def _retry(fn: Callable[[], T], *, label: str, retries: int = 4,
           base_delay: float = 2.0) -> T:
    """Retry a Notion call with exponential backoff on transient errors."""
    last_exc: Optional[Exception] = None
    for attempt in range(1, retries + 1):
        try:
            return fn()
        except (APIResponseError, HTTPResponseError, RequestTimeoutError) as exc:
            last_exc = exc
            msg = str(exc)
            transient = any(s in msg.lower() for s in (
                "temporarily unavailable", "timeout", "timed out",
                "service_unavailable", "internal_server_error", "rate_limited",
                "conflict_error",
            ))
            if not transient or attempt == retries:
                raise
            delay = base_delay * (2 ** (attempt - 1))
            logger.warning("⚠️ Notion %s transient error (attempt %d/%d): %s — sleeping %.1fs",
                           label, attempt, retries, msg.splitlines()[0][:160], delay)
            time.sleep(delay)
    # Defensive — should never reach here because retries==retries raised above.
    assert last_exc is not None
    raise last_exc


def init_client(api_token: str) -> Store:
    """The store ``newsletter_archive.source`` names; the token is for Notion only."""
    if source_of(load_full_config().get("newsletter_archive", {})) == "table":
        return TableStore()
    return Client(auth=api_token)


def query_database(
    client: Store, db_id: str, *, query_filter: Optional[Dict[str, Any]] = None,
    sorts: Optional[List[Dict[str, Any]]] = None,
) -> List[Dict[str, Any]]:
    """Paginated, retried query returning every matching row.

    Single-source for the "query a Notion DB and page through every result"
    loop, shared by ``build_newsletter.NotionClient``,
    ``normalize_names.NotionNameNormalizer`` and
    ``normalize_url.NotionURLNormalizer``; unlike a hand-rolled raw
    ``requests`` loop it retries a transient Notion error, as the archive path
    below does.
    """
    return list(iter_database(client, db_id, query_filter=query_filter, sorts=sorts))


def update_page(client: Store, page_id: str, properties: Dict[str, Any]) -> Dict[str, Any]:
    """Patch a page's properties with the shared retry/backoff."""
    if isinstance(client, TableStore):
        return client.update(page_id, properties)
    return _retry(
        lambda: client.pages.update(page_id=page_id, properties=properties),
        label=f"update page {page_id[:8]}…",
    )


# ---------------------------------------------------------------------------
# property readers


def read_title(page: Dict[str, Any], prop_name: str) -> str:
    prop = page.get("properties", {}).get(prop_name, {})
    arr = prop.get("title", [])
    return arr[0].get("plain_text", "").strip() if arr else ""


def _read_url(page: Dict[str, Any], prop_name: str) -> str:
    prop = page.get("properties", {}).get(prop_name, {})
    return (prop.get("url") or "").strip()


def _read_select(page: Dict[str, Any], prop_name: str) -> Optional[str]:
    prop = page.get("properties", {}).get(prop_name, {})
    sel = prop.get("select")
    return sel.get("name") if sel else None


def read_rollup_number(page: Dict[str, Any], prop_name: str) -> Optional[float]:
    prop = page.get("properties", {}).get(prop_name, {})
    if prop.get("type") == "rollup":
        rollup = prop.get("rollup", {})
        if rollup.get("type") == "number":
            return rollup.get("number")
        if rollup.get("type") == "array":
            total = 0.0
            for item in rollup.get("array", []):
                if item.get("type") == "number" and item.get("number") is not None:
                    total += item["number"]
            return total
    return prop.get("number")


# ---------------------------------------------------------------------------
# pagination


def iter_database(client: Store, db_id: str, *, page_size: int = 100,
                   query_filter: Optional[Dict[str, Any]] = None,
                   sorts: Optional[List[Dict[str, Any]]] = None) -> Iterator[Dict[str, Any]]:
    if isinstance(client, TableStore):
        yield from client.pages(db_id, query_filter=query_filter, sorts=sorts)
        return
    cursor: Optional[str] = None
    while True:
        kwargs: Dict[str, Any] = {"database_id": db_id, "page_size": page_size}
        if cursor:
            kwargs["start_cursor"] = cursor
        if query_filter:
            kwargs["filter"] = query_filter
        if sorts:
            kwargs["sorts"] = sorts
        resp = _retry(lambda: client.databases.query(**kwargs),
                      label=f"query {db_id[:8]}…")
        for row in resp.get("results", []):
            yield row
        if not resp.get("has_more"):
            return
        cursor = resp.get("next_cursor")


# ---------------------------------------------------------------------------
# cache hydration


def hydrate_cache(client: Store, *, articles_db_id: str, connections_db_id: str,
                  fuzzy_threshold: int) -> CacheState:
    state = CacheState(fuzzy_threshold=fuzzy_threshold)

    logger.info("⏬ Loading connections…")
    for page in iter_database(client, connections_db_id):
        name = read_title(page, "name")
        if not name:
            continue
        topic = _read_select(page, "topic")
        state.register_connection(Connection(page_id=page["id"], name=name, topic=topic))
    logger.info("✅ %d connections loaded", len(state.connections))

    logger.info("⏬ Loading existing article URLs…")
    count = 0
    for page in iter_database(client, articles_db_id):
        link = _read_url(page, "link")
        if link:
            state.article_urls.add(canonicalize_url(link))
            count += 1
    logger.info("✅ %d article URLs loaded", count)

    return state


# ---------------------------------------------------------------------------
# newsletter selection


def pick_newsletter(
    client: Store, *, newsletter_db_id: str, topic: str,
    topic_to_rollup: Dict[str, str], category_cap: int,
    today: Optional[date] = None,
) -> Optional[Dict[str, Any]]:
    rollup_field = topic_to_rollup.get(topic)
    if not rollup_field:
        raise ValueError(f"No rollup mapping for topic '{topic}'")
    today = today or date.today()
    filt = {"property": "Date", "date": {"on_or_after": today.isoformat()}}
    sorts = [{"property": "Date", "direction": "ascending"}]
    for row in iter_database(client, newsletter_db_id, page_size=50,
                              query_filter=filt, sorts=sorts):
        count = read_rollup_number(row, rollup_field) or 0
        number = read_title(row, "number")
        logger.debug("📰 Newsletter candidate %s: %s=%s", number, rollup_field, count)
        if count < category_cap:
            return row
    return None


def iter_newsletter_editions(
    client: Store, *, newsletter_db_id: str,
) -> Iterator[Dict[str, Any]]:
    """Yield every row of the newsletter DB, oldest first.

    Used by the ``schedule`` step, which needs the whole table rather than the
    first row that has room: the next number must continue from the highest
    edition that exists *anywhere*, not just the newest-dated one.
    """
    sorts = [{"property": "Date", "direction": "ascending"}]
    return iter_database(client, newsletter_db_id, sorts=sorts)


# ---------------------------------------------------------------------------
# writes


def _create_page(client: Store, db_id: str, properties: Dict[str, Any], *, label: str) -> Dict[str, Any]:
    if isinstance(client, TableStore):
        return client.create(db_id, properties)
    return _retry(
        lambda: client.pages.create(parent={"database_id": db_id}, properties=properties),
        label=label,
    )


def create_newsletter_edition(
    client: Store, *, newsletter_db_id: str, number: str, edition_date: date,
) -> Dict[str, Any]:
    """Create an empty future edition row — ``number`` (title) + ``Date`` only.

    Every other column on the newsletter DB is a rollup over the related
    ``articles`` DB, so a fresh row fills itself in as articles are archived
    against it.
    """
    page = _create_page(client, newsletter_db_id, {
        "number": {"title": [{"type": "text", "text": {"content": number}}]},
        "Date": {"date": {"start": edition_date.isoformat()}},
    }, label=f"create newsletter {number}")
    logger.info("➕ Created newsletter edition: %s (%s)", number, edition_date.isoformat())
    return page


def create_connection(client: Store, *, connections_db_id: str, name: str,
                      topic: str, cache: CacheState) -> Connection:
    page = _create_page(client, connections_db_id, {
        "name": {"title": [{"type": "text", "text": {"content": name}}]},
        "topic": {"select": {"name": topic}},
    }, label="create connection")
    conn = Connection(page_id=page["id"], name=name, topic=topic)
    cache.register_connection(conn)
    logger.info("➕ Created connection: %s (topic=%s)", name, topic)
    return conn


def _chunk_rich_text(text: str, limit: int = NOTION_RICH_TEXT_LIMIT) -> List[Dict[str, Any]]:
    """Split ``text`` into rich-text segments Notion will accept.

    Notion's 2000-char limit counts UTF-16 code units, not Python code
    points — an astral character (emoji etc.) is one ``len()`` char but
    two UTF-16 units. Slicing by ``len()`` therefore lets a 2000-char
    chunk holding one emoji reach 2001 units and get rejected. We size
    chunks by UTF-16 width instead.
    """
    if not text:
        return [{"type": "text", "text": {"content": ""}}]
    chunks: List[str] = []
    current: List[str] = []
    current_len = 0
    for ch in text:
        ch_len = 2 if ord(ch) > 0xFFFF else 1
        if current_len + ch_len > limit:
            chunks.append("".join(current))
            current = [ch]
            current_len = ch_len
        else:
            current.append(ch)
            current_len += ch_len
    if current:
        chunks.append("".join(current))
    return [{"type": "text", "text": {"content": c}} for c in chunks]


def _body_to_blocks(body_text: str, *, max_blocks: int = NOTION_BLOCK_LIMIT - 1) -> List[Dict[str, Any]]:
    paragraphs = [p.strip() for p in (body_text or "").split("\n") if p.strip()]
    blocks: List[Dict[str, Any]] = []
    for para in paragraphs:
        blocks.append({
            "object": "block",
            "type": "paragraph",
            "paragraph": {"rich_text": _chunk_rich_text(para)},
        })
        if len(blocks) >= max_blocks:
            break
    return blocks


def create_article(
    client: Store, *, articles_db_id: str, title: str, link: str, summary: str,
    topic: str, author_id: Optional[str], newsletter_id: str, body_text: str,
    cache: CacheState,
) -> Dict[str, Any]:
    properties: Dict[str, Any] = {
        "article": {"title": [{"type": "text", "text": {"content": title}}]},
        "link": {"url": link},
        "summary": {"rich_text": _chunk_rich_text(summary)},
        "topic": {"select": {"name": topic}},
        "type": {"select": {"name": "article"}},
        "news": {"relation": [{"id": newsletter_id}]},
    }
    if author_id:
        properties["author or source"] = {"relation": [{"id": author_id}]}
    if isinstance(client, TableStore):
        created, page = client.save_article(articles_db_id, properties, body_text)
        cache.register_article(link)
        if created:
            logger.info("➕ Created article: %s", title)
        else:
            logger.warning("⏭️  An article with this link is there already, nothing written: %s", link)
        return page
    children = _body_to_blocks(body_text)
    page = _retry(
        lambda: client.pages.create(
            parent={"database_id": articles_db_id},
            properties=properties,
            children=children,
        ),
        label="create article",
    )
    cache.register_article(link)
    logger.info("➕ Created article: %s", title)
    return page

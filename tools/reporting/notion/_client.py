"""Shared Notion client helpers.

Single-source for the helpers ``notion_update.py`` and ``editorial.py`` share: initializing
the Notion ``Client``, formatting a 32-char database id into hyphenated UUID
form, and converting a raw Notion property object into a plain Python value.

The logger is configured at import (mirroring ``supabase_uploader.py``) so
``init_notion_client`` never hits an uninitialized module-level logger,
regardless of which caller imports it.
"""

import logging
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from notion_client import Client

# Add the repo root to sys.path to allow importing from sibling packages
sys.path.append(str(Path(__file__).parents[3]))
from common.loader import load_full_config
from common.logger_config import setup_logger
from tools.reporting.notion.calendar_store import MirroredClient, TableClient, store_of

# Set up logger - will use existing logger if available
logger = logging.getLogger("notion_client_helpers")
if not logger.handlers:
    # Only set up if no handlers exist (i.e., not already configured)
    logger = setup_logger("notion_client_helpers", file_logging=False)


def init_notion_client(api_token, *, store: Optional[str] = None):
    """The client the calendar jobs read and write with, for the store ``notion.store`` names.

    ``store`` overrides the setting, for a caller that means Notion itself.
    """
    logger.debug("🔑 Initializing Notion client")
    try:
        store = store or store_of(load_notion_block())
        if store == "table":
            logger.info("✅ Calendar store: the local tables")
            return TableClient()
        client = Client(auth=api_token)
        if store == "both":
            client = MirroredClient(client, TableClient())
            logger.info("✅ Calendar store: Notion, repeated in the local tables")
        logger.info("✅ Notion client initialized successfully")
        return client
    except Exception as e:
        logger.error(f"❌ Error initializing Notion client: {e}")
        return None


def load_notion_block() -> dict:
    """Return the ``notion`` block of ``config.json`` (``{}`` if absent).

    Single-source read of the Notion settings through ``common.loader`` — the
    scripts (``notion_update``, ``next_relation_check``) all go through it.
    """
    return load_full_config().get("notion", {})


def load_editorial_notion(database_id_override: Optional[str] = None) -> tuple[str, str]:
    """Return ``(api_token, editorial_database_id)`` from ``config.json``.

    The editorial DB is the first entry in ``notion.databases`` (matching
    ``notion_update.py``), unless ``database_id_override`` is given. Raises
    ``ValueError`` when the token or the database list is missing.
    """
    notion_cfg = load_notion_block()
    api_token = notion_cfg.get("api_token")
    if not api_token:
        raise ValueError("notion.api_token missing from config.json")
    if database_id_override:
        return api_token, database_id_override
    databases = notion_cfg.get("databases", [])
    if not databases:
        raise ValueError("notion.databases is empty in config.json")
    return api_token, databases[0]["id"]


def format_database_id(database_id):
    """Format database ID with hyphens if needed."""
    if len(database_id) == 32:
        # Insert hyphens to convert into UUID format
        return f"{database_id[:8]}-{database_id[8:12]}-{database_id[12:16]}-{database_id[16:20]}-{database_id[20:]}"
    return database_id


def _extract_formula_value(formula: dict) -> Any:
    """Extract value from a Notion ``formula`` property's inner object."""
    formula_type = formula.get("type")
    if formula_type == "string":
        return formula.get("string")
    elif formula_type == "number":
        return formula.get("number")
    elif formula_type == "boolean":
        return formula.get("boolean")
    elif formula_type == "date":
        date_obj = formula.get("date")
        return date_obj.get("start") if date_obj else None
    return None


def _extract_rollup_value(rollup: dict) -> Any:
    """Extract value from a Notion ``rollup`` property's inner object."""
    rollup_type = rollup.get("type")
    if rollup_type == "number":
        return rollup.get("number")
    elif rollup_type == "array":
        return [extract_property_value(item) for item in rollup.get("array", [])]
    return None


def extract_property_value(prop: dict) -> Any:
    """Convert a raw Notion property object into a plain Python value.

    Every caller goes through this one. An unrecognized type gives the raw property back
    instead of losing its value.
    """
    prop_type = prop.get("type")

    if prop_type == "title":
        texts = prop.get("title", [])
        return "".join(t.get("plain_text", "") for t in texts)
    elif prop_type == "rich_text":
        texts = prop.get("rich_text", [])
        return "".join(t.get("plain_text", "") for t in texts)
    elif prop_type == "number":
        return prop.get("number")
    elif prop_type == "select":
        select = prop.get("select")
        return select.get("name") if select else None
    elif prop_type == "multi_select":
        return [opt.get("name") for opt in prop.get("multi_select", [])]
    elif prop_type == "date":
        date_obj = prop.get("date")
        if date_obj:
            start_date = date_obj.get("start")
            return start_date if start_date else None
        return None
    elif prop_type == "checkbox":
        return prop.get("checkbox", False)
    elif prop_type == "url":
        url = prop.get("url")
        return url if url else None
    elif prop_type == "email":
        email = prop.get("email")
        return email if email else None
    elif prop_type == "phone_number":
        phone = prop.get("phone_number")
        return phone if phone else None
    elif prop_type == "formula":
        return _extract_formula_value(prop.get("formula", {}))
    elif prop_type == "relation":
        return [rel.get("id") for rel in prop.get("relation", [])]
    elif prop_type == "rollup":
        return _extract_rollup_value(prop.get("rollup", {}))
    elif prop_type == "people":
        return [person.get("id") for person in prop.get("people", [])]
    elif prop_type == "files":
        files = prop.get("files", [])
        return [f.get("file", {}).get("url") or f.get("external", {}).get("url") for f in files]
    elif prop_type == "created_time":
        created = prop.get("created_time")
        return created if created else None
    elif prop_type == "created_by":
        return prop.get("created_by", {}).get("id")
    elif prop_type == "last_edited_time":
        edited = prop.get("last_edited_time")
        return edited if edited else None
    elif prop_type == "last_edited_by":
        return prop.get("last_edited_by", {}).get("id")
    elif prop_type == "status":
        status = prop.get("status")
        return status.get("name") if status else None
    else:
        # Unknown/unhandled type — return the raw property object rather
        # than silently losing the value to None.
        return prop


def page_title(page: dict) -> str:
    """Return the text of a page's first title property, whole and stripped ('' if none)."""
    for prop in (page.get("properties") or {}).values():
        if prop.get("type") == "title":
            return extract_property_value(prop).strip()
    return ""


def prepare_notion_update(property_type, value):
    """Prepare the update payload for a Notion property based on its type."""
    # Checkbox must be handled before the None-skip below so that an explicit
    # `False` (e.g. unticking "Work in Progress LI" after scheduling) is
    # actually sent rather than dropped as a no-op.
    if property_type == 'checkbox':
        return {"checkbox": bool(value)}
    if value is None:
        return None

    # Handle datetime objects
    if isinstance(value, datetime) or hasattr(value, 'isoformat'):
        # Format as ISO string YYYY-MM-DD
        try:
            value_str = value.isoformat().split('T')[0]

            if property_type == 'date':
                return {"date": {"start": value_str}}
            elif property_type == 'number':
                return {"number": None}  # Cannot convert date to number
            else:
                # For other types, use the string representation
                value = value_str
        except AttributeError:
            logger.warning(f"⚠️ Could not format date value: {value}")

    if property_type == 'number':
        try:
            return {"number": float(value) if value is not None else None}
        except (ValueError, TypeError):
            logger.warning(f"⚠️ Could not convert value '{value}' of type {type(value).__name__} to number")
            return {"number": None}
    elif property_type == 'rich_text':
        return {"rich_text": [{"text": {"content": str(value)}}] if value else []}
    elif property_type == 'url':
        return {"url": str(value) if value else None}
    elif property_type == 'title':
        return {"title": [{"text": {"content": str(value)}}] if value else []}
    elif property_type == 'date':
        # Handle date type properly
        if isinstance(value, str):
            return {"date": {"start": value}}
        else:
            return {"date": {"start": str(value)}}
    elif property_type == 'relation':
        if value in (None, ""):
            return {"relation": []}
        ids = value if isinstance(value, list) else [value]
        return {"relation": [{"id": str(i)} for i in ids]}
    else:
        # Default to rich_text for unknown types
        return {"rich_text": [{"text": {"content": str(value)}}] if value else []}

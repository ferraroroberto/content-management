"""Newsletter-archive orchestrator: open Chrome tabs → Notion archive rows.

Two entrypoints:

* ``run_batch(write=True)`` — walk every non-skipped tab in your Chrome,
  classify + summarise + write each article, close the tab on success.
* ``newsletter.dry_run`` (CLI) — single-tab variant for testing.
"""

from __future__ import annotations

import logging
import sys
from pathlib import Path
from typing import Any, Dict

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

# Console emojis crash on Windows' default cp1252; force UTF-8 stdio.
from config.console import force_utf8_stdio  # noqa: E402

force_utf8_stdio()

from config.loader import load_full_config as load_config  # noqa: E402
from config.logger_config import setup_logger  # noqa: E402
from tools.newsletter import (  # noqa: E402
    author_resolver,
    chrome_tabs,
    classifier,
    extractor,
    llm,
    notion_io,
    summarizer,
)
from tools.newsletter.cache import CacheState  # noqa: E402

# process_url outcomes. Anything other than CREATED leaves the tab open.
CREATED = "created"
SKIPPED = "skipped"
UNCLASSIFIED = "unclassified"
NO_ROOM = "no_room"


def _resolve_author(*, art, topic: str, archive_cfg: Dict[str, Any], client, cache: CacheState,
                    write: bool, logger: logging.Logger):
    """The article's author connection, creating one for a new byline on a write run."""
    resolution = author_resolver.resolve(
        byline=art.author,
        title=art.title,
        body_text=art.body_text,
        cache=cache,
        fallback_name=archive_cfg.get("author_fallback_name", "not classified"),
        llm_base_url=archive_cfg["llm_hub_base_url"],
        llm_model=archive_cfg["llm_model"],
    )
    author_conn = resolution.connection

    if resolution.via == "byline-match":
        logger.info("👤 Byline matched DB: %s (%s)",
                    author_conn.name, author_conn.page_id)
    elif resolution.via == "byline-create":
        if write:
            author_conn = notion_io.create_connection(
                client, connections_db_id=archive_cfg["connections_db_id"],
                name=resolution.raw_byline, topic=topic, cache=cache,
            )
        else:
            logger.info("👤 [DRY-RUN] Would create new connection: %s (topic=%s)",
                        resolution.raw_byline, topic)
    elif resolution.via == "llm-match":
        logger.info("🤖→👤 LLM-picked author matched DB: %s (LLM said: %s)",
                    author_conn.name, resolution.llm_choice)
    elif resolution.via == "fallback":
        logger.info("↩️  Using fallback author '%s' (raw byline: %s, LLM said: %s)",
                    author_conn.name, resolution.raw_byline or "<none>",
                    resolution.llm_choice or "<none>")
    else:  # "none"
        logger.warning("👤 No author resolution + no fallback in DB — article saved without author")
    return author_conn


def process_url(
    *, url: str, page, archive_cfg: Dict[str, Any], client, cache: CacheState,
    write: bool, logger: logging.Logger,
) -> str:
    """Process a single tab.

    Returns :data:`CREATED` if a page was (or in a dry run would be) created,
    :data:`UNCLASSIFIED` if the topic classifier produced no valid label,
    :data:`NO_ROOM` if no future newsletter row has room for the topic, and
    :data:`SKIPPED` for every other no-write outcome (duplicate, body too
    short).
    """
    if cache.find_article(url):
        logger.info("⏭️  Already in Notion (duplicate URL): %s", url)
        return SKIPPED

    logger.info("📥 Extracting: %s", url)
    art = extractor.extract(page)
    logger.info("📝 Title: %s", art.title)
    logger.info("✍️  Byline (raw): %s", art.author or "<none>")
    logger.info("📄 Body length: %d chars", len(art.body_text))

    # An empty/near-empty body (e.g. a binary PDF that didn't extract) can't
    # be classified or summarised — skip the LLM steps, leave the tab open.
    min_body = archive_cfg.get("min_body_chars", 200)
    if len(art.body_text) < min_body:
        logger.warning("⏭️  Body too short (%d < %d chars) — skipping LLM "
                        "steps, leaving tab open: %s",
                        len(art.body_text), min_body, url)
        return SKIPPED

    # No valid label means "unknown", not "personal development" — the three
    # topics are the only Notion select options and the only keys in
    # topic_to_rollup, so an unclassified article has no row to be filed in.
    # Leave the tab open for the owner exactly like the too-short body above.
    topic = classifier.classify(
        base_url=archive_cfg["llm_hub_base_url"],
        model=archive_cfg["llm_model"],
        title=art.title, body_text=art.body_text,
    )
    if topic is None:
        logger.warning("⏭️  Topic could not be classified — not archiving with a "
                       "guessed topic, leaving tab open: %s", url)
        return UNCLASSIFIED
    logger.info("🏷️  Topic: %s", topic)

    summary = summarizer.summarize(
        base_url=archive_cfg["llm_hub_base_url"],
        model=archive_cfg["llm_model"],
        title=art.title, body_text=art.body_text,
    )
    logger.info("📜 Summary:\n%s", summary)

    author_conn = _resolve_author(art=art, topic=topic, archive_cfg=archive_cfg, client=client,
                                  cache=cache, write=write, logger=logger)

    newsletter = notion_io.pick_newsletter(
        client,
        newsletter_db_id=archive_cfg["newsletter_db_id"],
        topic=topic,
        topic_to_rollup=archive_cfg["topic_to_rollup"],
        category_cap=archive_cfg["newsletter_category_cap"],
    )
    if not newsletter:
        logger.error("❌ No future newsletter has room for topic '%s' — not archiving, "
                     "leaving tab open: %s", topic, url)
        return NO_ROOM
    nl_number = (
        newsletter.get("properties", {}).get("number", {}).get("title", [{}])[0]
        .get("plain_text", "?")
    )
    logger.info("📰 Target newsletter: %s (%s)", nl_number, newsletter["id"])

    if not write:
        logger.info("🧪 [DRY-RUN] Would create article page now; skipping write")
        return CREATED

    notion_io.create_article(
        client,
        articles_db_id=archive_cfg["articles_db_id"],
        title=art.title or url,
        link=url,
        summary=summary,
        topic=topic,
        author_id=(author_conn.page_id if author_conn else None),
        newsletter_id=newsletter["id"],
        body_text=art.body_text,
        cache=cache,
    )
    return CREATED


def _log_batch_report(archived: int, skipped: int, unclassified_urls: list[str],
                      failed_urls: list[str], no_room_urls: list[str],
                      logger: logging.Logger) -> None:
    logger.info("📊 %d archived, %d skipped, %d unclassified, %d failed, %d no room",
                archived, skipped, len(unclassified_urls), len(failed_urls),
                len(no_room_urls))
    if no_room_urls:
        logger.error("❌ No newsletter room — not archived (left open):")
        for u in no_room_urls:
            logger.error("   • %s", u)
    if unclassified_urls:
        logger.warning("🏷️ Unclassified — no topic, not archived (left open):")
        for u in unclassified_urls:
            logger.warning("   • %s", u)
    if failed_urls:
        logger.info("❌ Failed URLs (left open for re-run):")
        for u in failed_urls:
            logger.info("   • %s", u)


def run_batch(*, write: bool, debug: bool = False) -> int:
    # Configure the package-root logger so children
    # (newsletter_archive.notion_io, .author_resolver, .classifier, ...) all
    # propagate handlers and land in the same log file.
    logger = setup_logger(
        "newsletter_archive", file_logging=True,
        level=logging.DEBUG if debug else logging.INFO,
    )
    cfg = load_config()
    if "newsletter_archive" not in cfg:
        logger.error("❌ config.json is missing the 'newsletter_archive' section")
        return 1
    archive_cfg = cfg["newsletter_archive"]

    # Pre-flight: a dead or wedged hub should fail in seconds — before the
    # slow Notion cache hydration (minutes) and the Chrome connection.
    if not llm.health_check(
        base_url=archive_cfg["llm_hub_base_url"],
        model=archive_cfg["llm_model"],
        feature="newsletter-archive",
    ):
        logger.error("❌ LLM pre-flight failed at %s — aborting "
                     "before cache hydration", archive_cfg["llm_hub_base_url"])
        return 1

    client = notion_io.init_client(cfg["notion"]["api_token"])

    cache = notion_io.hydrate_cache(
        client,
        articles_db_id=archive_cfg["articles_db_id"],
        connections_db_id=archive_cfg["connections_db_id"],
        fuzzy_threshold=archive_cfg["fuzzy_author_threshold"],
    )

    failure_limit = archive_cfg.get("consecutive_failure_limit", 3)
    archived = skipped = 0
    failed_urls: list[str] = []
    unclassified_urls: list[str] = []
    no_room_urls: list[str] = []
    consecutive = 0
    aborted = False

    browser = chrome_tabs.connect(archive_cfg["chrome_debug_port"])
    try:
        tabs = chrome_tabs.list_tabs(browser)
        targets = [
            t for t in tabs
            if not chrome_tabs.should_skip(t.url, archive_cfg["skip_url_substrings"])
        ]
        logger.info("📑 Tabs total=%d; to process=%d", len(tabs), len(targets))

        for t in targets:
            logger.info("▶️  Tab: %s", t.url)
            try:
                result = process_url(
                    url=t.url, page=t.page, archive_cfg=archive_cfg,
                    client=client, cache=cache, write=write, logger=logger,
                )
                if result == CREATED:
                    archived += 1
                    if write:
                        t.page.close()
                        logger.info("🗑️  Closed tab")
                elif result == UNCLASSIFIED:
                    # Not an error and not a silent skip — the owner has to
                    # file this one (or re-run it) by hand.
                    unclassified_urls.append(t.url)
                elif result == NO_ROOM:
                    # Nothing was filed — the owner has to add a newsletter
                    # row (or raise the cap) and re-run. Other topics may
                    # still have room, so the batch keeps going.
                    no_room_urls.append(t.url)
                else:
                    # Duplicate or empty-body skip — not an error.
                    skipped += 1
                consecutive = 0
            except Exception:
                logger.exception("❌ Failed on tab %s — leaving it open", t.url)
                failed_urls.append(t.url)
                consecutive += 1
                if consecutive >= failure_limit:
                    aborted = True
                    logger.error(
                        "🛑 Aborting — %d consecutive failures (limit %d). "
                        "The LLM hub is likely down; remaining tabs left open.",
                        consecutive, failure_limit,
                    )
                    break
    finally:
        chrome_tabs.close_browser(browser)

    _log_batch_report(archived, skipped, unclassified_urls, failed_urls, no_room_urls, logger)

    if aborted or no_room_urls:
        return 1
    logger.info("🎉 Done")
    return 0


def main() -> int:
    import argparse
    parser = argparse.ArgumentParser(description="Run the newsletter archive pipeline.")
    parser.add_argument("--live", action="store_true",
                        help="Write to Notion + close tabs (otherwise dry-run)")
    parser.add_argument("--debug", action="store_true")
    args = parser.parse_args()
    return run_batch(write=args.live, debug=args.debug)


if __name__ == "__main__":
    raise SystemExit(main())

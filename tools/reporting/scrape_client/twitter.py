"""Twitter/X Playwright scraper — fetches profile + posts via the logged-in browser.

Reuses ``tools/planning/twitter`` persistent profile via ``TwitterSession``.

Profile page: ``https://x.com/<handle>``
  → exact follower count from the tooltip that appears when hovering the
    abbreviated "17.5K Followers" link; the rounded link text, with a warning,
    when no tooltip appears.

Posts page: same URL (the profile's Posts tab is the default landing).
  → up to ~15 own tweets (replies / retweets of others are filtered out by
    requiring the status link to point at the same ``<handle>``), with:
    * ``post_id``     full ``https://x.com/<handle>/status/<id>`` URL.
    * ``posted_at``   decoded from the status id snowflake.
    * ``is_video``    presence of a ``<video>`` element inside the article.
    * ``num_likes`` / ``num_comments`` / ``num_reshares`` — the count that opens
      each action button's ``aria-label``. A post whose three counts cannot all
      be read is skipped, never saved as 0.
"""

from __future__ import annotations

import logging
import re
import sys
from pathlib import Path
from typing import Optional

sys.path.append(str(Path(__file__).resolve().parents[3]))
from tools.planning.twitter.twitter_session import (  # noqa: E402
    LoginRequiredError,
    TwitterSession,
    load_twitter_config,
)
from tools.reporting.scrape_client.base import (  # noqa: E402
    ScrapeError,
    load_full_config,
    normalize_target_date,
    parse_int,
    parse_short_int,
    snowflake_to_iso_date,
)

logger = logging.getLogger("twitter_scrape")

_STATUS_PATH_RE = re.compile(r"^/([^/]+)/status/(\d+)")
MAX_POSTS = 15
SCROLLS = 8
SCROLL_PAUSE_MS = 1500
TOOLTIP_WAIT_MS = 3000
TOOLTIP_ATTEMPTS = 4
_EXACT_COUNT_RE = re.compile(r"^\s*\d[\d,.\s]*$")
# The count leads the label whatever the button's toggle state: "3 Replies. Reply",
# "1 repost. Repost", "15 Likes. Liked". An abbreviated "1.2K Likes" deliberately
# does not match, so it reads as unreadable rather than as 1.
_COUNT_LABEL_RES = {
    field: re.compile(rf"^\s*(\d(?:[\d,.\s]*\d)?)\s+{noun}\.", re.IGNORECASE)
    for field, noun in (
        ("num_likes", "likes?"),
        ("num_comments", "repl(?:y|ies)"),
        ("num_reshares", "reposts?"),
    )
}


def _get_handle() -> str:
    cfg = load_full_config()
    handle = cfg.get("twitter_profile", {}).get("querystring", {}).get("username")
    if not handle:
        raise ScrapeError("Missing config.twitter_profile.querystring.username")
    return handle


def fetch_profile(target_date: Optional[str] = None) -> Optional[dict]:
    target_date = normalize_target_date(target_date)
    handle = _get_handle()
    url = f"https://x.com/{handle}"
    cfg = load_twitter_config()
    logger.info("🚀 Twitter fetch_profile — date=%s url=%s", target_date, url)
    with TwitterSession(cfg) as s:
        try:
            s.goto_with_login_check(url)
        except LoginRequiredError as err:
            raise ScrapeError(f"Twitter login required: {err}") from err

        # Match the followers link by text + role rather than by literal href,
        # since X uses the canonical-case form (e.g. ``/FerraroRoberto/...``)
        # in the DOM regardless of the lowercase username we look up.
        followers_link = (
            s.page.get_by_role("link").filter(has_text=re.compile(r"\bFollowers\b", re.IGNORECASE)).first
        )
        try:
            followers_link.wait_for(state="visible", timeout=20000)
        except Exception:
            # Belt-and-braces fallback to href-based selectors, case-insensitive.
            for href_pat in (
                f"a[href$='/verified_followers' i][href*='/{handle}/' i]",
                f"a[href$='/followers' i][href*='/{handle}/' i]",
                "a[href$='/verified_followers']",
                "a[href$='/followers']",
            ):
                cand = s.page.locator(href_pat).first
                try:
                    cand.wait_for(state="visible", timeout=4000)
                    followers_link = cand
                    break
                except Exception:
                    continue
            else:
                s.screenshot_failure(f"{target_date}-twitter-no-followers-link")
                raise ScrapeError(f"Could not find followers link on {url}")

        # Hover to summon the exact-count tooltip, e.g. "17,527". X renders it in a
        # portal with no tooltip role, so it is picked by holding only a number.
        tooltip = s.page.locator("[data-base-ui-portal], [role='tooltip']").filter(has_text=_EXACT_COUNT_RE)
        num = None
        for attempt in range(1, TOOLTIP_ATTEMPTS + 1):
            try:
                # The link is visible before X listens for the hover, and a repeat
                # hover only counts once the pointer has left.
                s.page.mouse.move(0, 0)
                followers_link.hover()
                tooltip.first.wait_for(state="attached", timeout=TOOLTIP_WAIT_MS)
                num = parse_int(tooltip.first.inner_text(timeout=2000))
                break
            except Exception as err:
                logger.debug("No exact-count tooltip, attempt %d: %s", attempt, err)

        # Fallback to the abbreviated link text ("17.5K").
        if num is None:
            try:
                link_text = followers_link.inner_text(timeout=2000) or ""
            except Exception:
                link_text = ""
            num = parse_short_int(link_text.split()[0] if link_text else None)
            if num is not None:
                logger.warning("⚠️ Twitter: no exact-count tooltip, using the link text (rounded above 9,999)")

        if num is None:
            s.screenshot_failure(f"{target_date}-twitter-followers-unparsed")
            raise ScrapeError("Could not parse Twitter follower count (tooltip + fallback both empty).")

        logger.info("✅ Twitter followers: %d", num)
        return {"num_followers": num}


def _extract_counts(article) -> Optional[dict[str, int]]:
    """Return the article's three engagement counts, or None unless all three can be read."""
    try:
        labels = article.locator("button[aria-label]").evaluate_all(
            "buttons => buttons.map(b => b.getAttribute('aria-label'))"
        )
    except Exception as err:
        logger.debug("Could not read action-button labels: %s", err)
        return None
    counts: dict[str, int] = {}
    for field, pattern in _COUNT_LABEL_RES.items():
        match = next(filter(None, map(pattern.match, labels)), None)
        value = parse_int(match.group(1)) if match else None
        if value is None:
            return None
        counts[field] = value
    return counts


def _article_status_url(article, handle: str) -> Optional[tuple[str, str]]:
    """Return ``(post_url, status_id)`` for the tweet article, or None if foreign / no link."""
    try:
        links = article.locator(f"a[href*='/status/']")
        n = links.count()
    except Exception:
        return None
    for i in range(n):
        try:
            href = links.nth(i).get_attribute("href") or ""
        except Exception:
            continue
        m = _STATUS_PATH_RE.match(href)
        if not m:
            continue
        author = m.group(1)
        status_id = m.group(2)
        if author.lower() != handle.lower():
            return None  # this is someone else's tweet (reply/quote thread)
        return f"https://x.com{href.split('?')[0]}", status_id
    return None


def fetch_posts(target_date: Optional[str] = None) -> Optional[dict]:
    target_date = normalize_target_date(target_date)
    handle = _get_handle()
    url = f"https://x.com/{handle}"
    cfg = load_twitter_config()
    logger.info("🚀 Twitter fetch_posts — date=%s url=%s", target_date, url)
    with TwitterSession(cfg) as s:
        try:
            s.goto_with_login_check(url)
        except LoginRequiredError as err:
            raise ScrapeError(f"Twitter login required: {err}") from err

        try:
            s.page.wait_for_selector("article", timeout=20000)
        except Exception as err:
            s.screenshot_failure(f"{target_date}-twitter-no-articles")
            raise ScrapeError(f"No <article> elements appeared on {url}: {err}") from err

        posts: list[dict] = []
        seen_ids: set[str] = set()
        unreadable_ids: set[str] = set()

        for scroll_iter in range(SCROLLS + 1):
            articles = s.page.locator("article")
            n = articles.count()
            for i in range(n):
                if len(posts) >= MAX_POSTS:
                    break
                art = articles.nth(i)
                resolved = _article_status_url(art, handle)
                if not resolved:
                    continue
                post_url, status_id = resolved
                if status_id in seen_ids:
                    continue
                counts = _extract_counts(art)
                if counts is None:
                    # Not marked seen: a later scroll pass reads it again.
                    unreadable_ids.add(status_id)
                    continue
                seen_ids.add(status_id)
                try:
                    is_video = 1 if art.locator("video").count() > 0 else 0
                except Exception:
                    is_video = 0

                record = {
                    "post_id": post_url,
                    "posted_at": snowflake_to_iso_date(status_id),
                    "is_video": is_video,
                    **counts,
                }
                posts.append(record)
                logger.debug(
                    "📌 Twitter post %s — posted_at=%s video=%d likes=%d comments=%d reshares=%d",
                    status_id, record["posted_at"], is_video, *counts.values(),
                )

            if len(posts) >= MAX_POSTS:
                break
            s.page.mouse.wheel(0, 4000)
            s.page.wait_for_timeout(SCROLL_PAUSE_MS)

        skipped = len(unreadable_ids - seen_ids)
        if skipped:
            logger.warning("⚠️ Twitter: %d post(s) skipped, counts unreadable", skipped)
        if not posts and skipped:
            s.screenshot_failure(f"{target_date}-twitter-counts-unreadable")
            raise ScrapeError(
                f"Twitter: no post had a readable reply, repost and like count on {url} — "
                "X's action-button labels have likely changed."
            )

        if not posts:
            s.screenshot_failure(f"{target_date}-twitter-no-own-posts")
            raise ScrapeError("Twitter profile rendered articles but none belonged to the handle.")

        logger.info("✅ Twitter posts scraped: %d", len(posts))
        return {"posts": posts}

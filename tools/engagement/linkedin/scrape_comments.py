"""Scrape comments from my own LinkedIn posts into Supabase.

Pipeline:
1. Read editorial DB rows where `date >= today - (days-1)` AND `link LI` is
   set — i.e. a window of N total calendar days including today.
2. For each post URL, open in the tools/planning/linkedin chrome_user_data session.
3. Click "Load more comments" until exhausted, expand replies.
4. Extract per-comment: commenter URL, display name, text, posted_at.
5. Upsert into `comments` + `commenters` tables.

Selectors for the comment DOM are unvalidated on first run — every
extraction step is wrapped in try/except and logged so we can iterate
live without losing the run. The scraper is idempotent: re-running on the
same posts upserts.

Reuses `tools/planning/linkedin/chrome_user_data` — no separate bootstrap.
"""

from __future__ import annotations

import argparse
import json
import logging
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

from playwright.sync_api import Page
from playwright.sync_api import TimeoutError as PWTimeoutError

REPO_ROOT = Path(__file__).resolve().parents[3]
sys.path.append(str(REPO_ROOT))

from common.runtime_files import ensure_folder
from config.console import force_utf8_stdio  # noqa: E402
from config.logger_config import setup_logger  # noqa: E402
from tools.engagement.db.client import (  # noqa: E402
    load_config,
    mark_replied_as_ignored,
    migrate_fallback_ids_to_urn,
    upsert_commenters,
    upsert_comments,
    verify_schema,
)
from tools.engagement.linkedin.connection_retry import call_with_connection_retry  # noqa: E402
from tools.planning.linkedin.linkedin_session import (  # noqa: E402
    LinkedInSession,
    LoginRequiredError,
    load_linkedin_config,
)
from tools.reporting.notion.editorial import (  # noqa: E402
    get_field,
    init_notion_client,
    query_rows_by_filter,
)

logger = logging.getLogger("engagement.linkedin.scrape")


# ---------- Notion side: pull my recent post URLs ----------

def fetch_recent_li_posts(days: int) -> list[dict]:
    """Return [{post_url, posted_at, day_yyyymmdd}, ...] for the last `days`
    calendar days **including today** where `link LI` is set. `days=1` means
    just today; `days=5` means today + the four prior days."""
    li_cfg = load_linkedin_config()
    notion = init_notion_client(load_config()["notion"]["api_token"])
    db_id = li_cfg["editorial_db_id"]
    columns = li_cfg["editorial_columns"]
    today = datetime.now(timezone.utc).date()
    earliest = today - timedelta(days=max(0, days - 1))

    link_col = columns["post_url"]
    date_col = columns["date"]

    filter_obj = {
        "and": [
            {"property": link_col, "rich_text": {"is_not_empty": True}},
            {"property": date_col, "date": {"on_or_after": earliest.isoformat()}},
        ]
    }
    rows = call_with_connection_retry(
        lambda: query_rows_by_filter(notion, db_id, filter_obj), label="Notion post query",
    )
    out: list[dict] = []
    for row in rows:
        url = get_field(row, "post_url", columns)
        if not url:
            continue
        date_val = row.get("properties", {}).get(date_col, {}).get("date") or {}
        posted_at = date_val.get("start")
        title = get_field(row, "title_day", columns)
        out.append(
            {
                "post_url": str(url).strip(),
                "post_posted_at": posted_at,
                "day": title or "",
            }
        )
    logger.info("📰 found %d LI posts in last %d day(s) including today", len(out), days)
    return out


# ---------- LinkedIn DOM scraping ----------

# LinkedIn serves both a componentized implementation and the legacy feed
# detail markup. Prefer the component hooks, but retain the semantic legacy
# classes observed in the scheduled-job diagnostic capture. The latter are
# deliberately scoped to the comments region rather than the generic feed.
# The hooks are:
#
#   - comment list container: component data-testid or comments list class
#   - comment text:           component data-testid or comment body class
#   - profile links:          <a href="https://www.linkedin.com/in/<handle>/">
#
# Extraction runs as a single page.evaluate() so we don't fight per-element
# Playwright locator chains against an obfuscated DOM.
SEL_COMMENT_LIST_CONTAINER = (
    "[data-testid$='FeedType_FEED_DETAIL'], "
    ".comments-comment-list__container"
)
SEL_COMMENT_TEXT_NODES = (
    "[data-testid='expandable-text-box'], "
    ".comments-comment-item__main-content"
)

SEL_LOAD_MORE = [
    "button:has-text('Load more comments')",
    "button:has-text('Show more comments')",
    "button:has-text('Show previous comments')",
    "button.comments-comments-list__load-more-comments-button",
]
SEL_LOAD_REPLIES = [
    "button:has-text('See previous replies')",
    "button:has-text('Show previous replies')",
    "button:has-text('more replies')",
    "button:has-text('more reply')",
]
SEL_TIME = ["time", ".comments-comment-meta__data"]

# Sort dropdown — switch from "Most relevant" → "Most recent" so we don't
# miss recently-arrived comments below the relevance threshold.
SEL_SORT_TRIGGER = [
    "button:has-text('Most relevant')",
    "[role='button']:has-text('Most relevant')",
]
SEL_SORT_RECENT_OPTION = [
    "div[role='menuitem']:has-text('Most recent')",
    "button:has-text('Most recent')",
    "li:has-text('Most recent')",
]

# Pacing for the unattended per-post scrape. The values are the originals,
# unchanged by naming them; each comment says what the pause or count is for.
POST_LOAD_TIMEOUT_MS = 45_000        # goto() budget for a slow LinkedIn post page
NETWORK_IDLE_TIMEOUT_MS = 15_000     # best-effort wait; the scrape proceeds if it expires
POST_SETTLE_MS = 1_500               # let the post body and action bar render after load
COMMENT_LIST_TIMEOUT_MS = 10_000     # how long to wait for the comment-list container
HYDRATE_SCROLLS = 4                  # page-heights down before comments hydrate
HYDRATE_WHEEL_PX = 1_200             # ~one viewport per step
HYDRATE_PAUSE_MS = 500               # lets each scroll step trigger its lazy load
ANCHOR_SETTLE_MS = 800               # after scrolling the Comment button into view
LAZY_LOAD_SCROLLS = 8                # phase 1: unconditional scrolls to trigger comment lazy-load
STABLE_SCROLL_PASSES = 10            # phase 2: max scrolls while waiting for the count to stop growing
LAZY_LOAD_WHEEL_PX = 1_500           # a little more than a viewport per comment-loading step
LAZY_LOAD_PAUSE_MS = 600             # phase 1: time for newly-scrolled comments to render
STABLE_SCROLL_PAUSE_MS = 700         # phase 2: slightly longer, the count is read right after
MIN_COMMENT_BOXES = 2                # the post body is itself one text-box, so comments need >= 2
STABLE_PASSES_TO_STOP = 2            # consecutive unchanged counts that mean "fully loaded"
EXTRACT_SETTLE_MS = 1_000            # final settle before reading the DOM
SORT_MENU_SETTLE_MS = 400            # sort dropdown opening
SORT_APPLIED_SETTLE_MS = 1_200       # the re-sorted list re-rendering
EXPAND_MAX_CLICKS = 30               # per "load more" button pool; a bound so a button that never goes away cannot loop forever
EXPAND_SETTLE_MS = 1_200             # after each expand click, for the newly loaded comments to render


# JS extractor — runs in the page context, walks the DOM by stable hooks
# (data-testid + href patterns), tolerates the obfuscated class soup. Returns
# one record per comment/reply. Author replies (mine) are filtered out here.
_JS_EXTRACT_COMMENTS = r"""
(args) => {
    const listSel = args.listSel;
    const textSel = args.textSel;
    const myHandle = (args.myHandle || '').toLowerCase();

    // LinkedIn renders multiple `data-testid$="FeedType_FEED_DETAIL"` regions
    // on a post page (main thread + recommended-posts rail). Walk all of them
    // and merge — dedup later by (account_url, text-prefix).
    const lists = Array.from(document.querySelectorAll(listSel));
    if (!lists.length) return { error: 'no_list_container', records: [] };

    // Walk up to the SMALLEST ancestor that:
    //   - contains exactly ONE text-box (this comment, not a sibling), AND
    //   - contains a profile link that PRECEDES the text-box in DOM order.
    //
    // The preceding-order check matters because @mentions inside the comment
    // text are themselves <a href="/in/..."> links — without it, my own
    // replies like "thanks Abhishek" got attributed to Abhishek (the mention)
    // instead of me (the avatar above). The header link is always before the
    // text, the mention is always inside it.
    function blockOf(textNode) {
        let node = textNode;
        for (let i = 0; i < 20 && node; i++) {
            const tbs = node.querySelectorAll && node.querySelectorAll(textSel);
            if (tbs && tbs.length === 1) {
                const links = node.querySelectorAll('a[href*="/in/"]');
                for (const lk of links) {
                    const rel = lk.compareDocumentPosition(textNode);
                    if (rel & Node.DOCUMENT_POSITION_FOLLOWING) {
                        return { block: node, link: lk };
                    }
                }
            }
            node = node.parentElement;
        }
        return { block: null, link: null };
    }

    function cleanName(raw) {
        if (!raw) return '';
        // LinkedIn renders a long composite inside the anchor:
        //   "Priya Hunt Verified Profile 1st\nPriya Hunt \n • 1st\n\n<headline>"
        // The clean name is the SECOND line of that block, or the first if there's no badge prefix.
        const lines = raw.split('\n').map(s => s.trim()).filter(Boolean);
        if (lines.length >= 2 && /(Profile|Premium|Verified|1st|2nd|3rd)/.test(lines[0])) {
            return lines[1].replace(/\s+•.*$/, '').trim();
        }
        return lines[0] || '';
    }

    function parseRelative(s) {
        if (!s) return null;
        const m = String(s).trim().toLowerCase().match(/^(\d+)\s*(s|m|h|d|w|mo|y)\b/);
        if (!m) return null;
        const n = parseInt(m[1], 10);
        const unit = m[2];
        const ms = ({ s: 1e3, m: 6e4, h: 3.6e6, d: 8.64e7, w: 6.048e8, mo: 2.592e9, y: 3.1536e10 })[unit];
        return new Date(Date.now() - n * ms).toISOString();
    }

    // Collect every text-box in DOM order, tagging each as mine vs. other.
    const textNodes = [];
    for (const list of lists) {
        for (const tn of list.querySelectorAll(textSel)) textNodes.push(tn);
    }

    function extractOne(tn) {
        const { block, link } = blockOf(tn);
        if (!block || !link) return null;

        const text = (tn.innerText || tn.textContent || '').trim();
        if (!text) return null;

        let href = link.getAttribute('href') || '';
        if (href.startsWith('/')) href = 'https://www.linkedin.com' + href;
        href = href.split('?')[0].replace(/\/$/, '');
        const handle = (href.match(/\/in\/([^/]+)/) || [])[1] || '';

        const badges = Array.from(block.querySelectorAll('p, span, div'))
            .filter(el => (el.innerText || '').trim() === 'Author');
        const isAuthor = badges.length > 0 || (myHandle && handle.toLowerCase() === myHandle.toLowerCase());

        const displayName = cleanName(link.innerText || link.getAttribute('aria-label') || '');

        // Prefer the <time datetime="..."> attribute (exact ISO timestamp LinkedIn
        // embeds for every comment) over the display label ("1d", "2h") which
        // maps multiple comments to the same coarse bucket. Fall back to label
        // parsing only when the attribute is absent (e.g. very old comments
        // rendered without a <time> element).
        let postedAt = null;
        const candidates = block.querySelectorAll('time, span');
        for (const c of candidates) {
            if (c.tagName === 'TIME') {
                const dt = c.getAttribute('datetime');
                if (dt) { postedAt = dt; break; }
            }
            const t = (c.innerText || '').trim();
            if (/^\d+\s*(s|m|h|d|w|mo|y)\b/i.test(t)) {
                postedAt = parseRelative(t);
                break;
            }
        }

        // The LinkedIn URN lives on the OUTERMOST per-comment ancestor as
        // componentkey="replaceableComment_urn:li:comment:(urn:li:ugcPost:NNN,COMMENTID)".
        // That URN lets us build a permalink (...?commentUrn=...) so links go
        // straight to the comment instead of the post. Inner componentkeys are
        // just per-element UUIDs — useless for permalinks.
        let ck = '';
        const urnAncestor = block.closest && block.closest('[componentkey^="replaceableComment_"]');
        if (urnAncestor) {
            ck = urnAncestor.getAttribute('componentkey') || '';
        }
        if (!ck) {
            ck = link.getAttribute('componentkey')
              || (block.closest && block.closest('[componentkey]') && block.closest('[componentkey]').getAttribute('componentkey'))
              || '';
        }

        return {
            account_url: href,
            display_name: displayName,
            text: text,
            posted_at_iso: postedAt,
            componentkey: ck,
            is_author: isAuthor,
        };
    }

    // Build the ordered stream of (mine|other) records, dedup on (url, text-prefix).
    const ordered = [];
    const seenKeys = new Set();
    for (const tn of textNodes) {
        const rec = extractOne(tn);
        if (!rec) continue;
        const dedupKey = (rec.is_author ? 'AUTHOR' : rec.account_url) + '||' + rec.text.slice(0, 200);
        if (seenKeys.has(dedupKey)) continue;
        seenKeys.add(dedupKey);
        ordered.push(rec);
    }

    // Walk the ordered list. Non-author entries become persisted comment rows.
    // Author entries attach as `my_reply_text` to the MOST RECENT non-author
    // record above them. If an author entry has no preceding non-author, drop.
    const out = [];
    let lastOther = null;
    for (const rec of ordered) {
        if (rec.is_author) {
            if (lastOther && !lastOther.my_reply_text) {
                lastOther.my_reply_text = rec.text;
                lastOther.my_replied_at_iso = rec.posted_at_iso;
            }
            continue;
        }
        rec.my_reply_text = null;
        rec.my_replied_at_iso = null;
        out.push(rec);
        lastOther = rec;
    }
    return { error: null, records: out };
}
"""


def _try_switch_to_most_recent(page: Page) -> bool:
    """Best-effort: click the sort dropdown and pick 'Most recent'."""
    for trigger_sel in SEL_SORT_TRIGGER:
        try:
            trigger = page.locator(trigger_sel).first
            if not (trigger.count() and trigger.is_visible()):
                continue
            trigger.scroll_into_view_if_needed()
            trigger.click()
            page.wait_for_timeout(SORT_MENU_SETTLE_MS)
            for opt_sel in SEL_SORT_RECENT_OPTION:
                opt = page.locator(opt_sel).first
                if opt.count() and opt.is_visible():
                    opt.click()
                    page.wait_for_timeout(SORT_APPLIED_SETTLE_MS)
                    logger.info("↕️ switched comment sort → Most recent")
                    return True
        except Exception as err:
            logger.debug("sort switch failed on %s: %s", trigger_sel, err)
            continue
    logger.debug("sort switch: no trigger matched (staying on default order)")
    return False


def _click_all(page: Page, selectors: list[str], *, max_clicks: int, settle_ms: int, label: str) -> int:
    """Repeatedly click any visible button matching `selectors` until none remain."""
    clicks = 0
    for _ in range(max_clicks):
        clicked = False
        for sel in selectors:
            try:
                # `all()` so we can fire every visible instance per pass — replies
                # buttons can show up multiple times under different parent comments.
                buttons = page.locator(sel)
                count = buttons.count()
                for i in range(count):
                    btn = buttons.nth(i)
                    try:
                        if btn.is_visible():
                            btn.scroll_into_view_if_needed()
                            btn.click()
                            clicks += 1
                            clicked = True
                            page.wait_for_timeout(settle_ms)
                    except Exception:
                        continue
                if clicked:
                    break
            except Exception as err:  # pragma: no cover
                logger.debug("%s click error on %s: %s", label, sel, err)
        if not clicked:
            break
    if clicks:
        logger.info("🔽 %s — %d click(s)", label, clicks)
    return clicks


def _expand_all_comments(page: Page, *, max_clicks: int = EXPAND_MAX_CLICKS, settle_ms: int = EXPAND_SETTLE_MS) -> int:
    """Expand top-level comments + nested replies until both pools are exhausted."""
    top = _click_all(page, SEL_LOAD_MORE, max_clicks=max_clicks, settle_ms=settle_ms, label="load-more-comments")
    replies = _click_all(page, SEL_LOAD_REPLIES, max_clicks=max_clicks, settle_ms=settle_ms, label="see-previous-replies")
    # Second pass — expanding replies sometimes reveals more "Load more comments" too.
    if replies:
        top += _click_all(page, SEL_LOAD_MORE, max_clicks=max_clicks, settle_ms=settle_ms, label="load-more-comments-pass-2")
    return top + replies


_URN_RE = re.compile(r"urn:li:comment:\(.+?\)")


def _extract_comment_id(component_key: Optional[str], fallback_seed: str) -> str:
    """Prefer the LinkedIn URN from the `replaceableComment_<URN>` componentkey
    (gives us a stable id + lets ui.py build a comment permalink). Fall back to
    a hash so re-scrapes still upsert idempotently when URN can't be found."""
    if component_key:
        # Strip the JS-side prefix if it leaked through, then regex-match the URN.
        ck = component_key.replace("replaceableComment_", "", 1)
        m = _URN_RE.search(ck)
        if m:
            return m.group(0)
    import hashlib
    seed = fallback_seed.encode("utf-8", errors="replace")
    # security-exempt: not a security hash; a dedupe id that must stay equal to the ids already stored.
    return "fallback:" + hashlib.sha1(seed, usedforsecurity=False).hexdigest()[:24]


def _my_handle_from_config() -> str:
    """Best-effort: pull the LinkedIn handle from config (used to skip my own replies in the extractor)."""
    cfg = load_config()
    # Common locations the handle shows up under in this repo's config.
    for path in (
        ("linkedin_profile", "querystring", "linkedin_url"),
        ("linkedin_posts", "querystring", "linkedin_url"),
    ):
        node = cfg
        for k in path:
            node = (node or {}).get(k) if isinstance(node, dict) else None
        if isinstance(node, str):
            m = re.search(r"/in/([^/?]+)", node)
            if m:
                return m.group(1)
    return ""


def _dump_debug(page: Page, post_url: str, *, prefix: str) -> None:
    dump_dir = REPO_ROOT / "results" / "engagement" / "debug"
    dump_dir.mkdir(parents=True, exist_ok=True)
    slug = re.sub(r"[^A-Za-z0-9]+", "_", post_url)[-80:]
    stamp = datetime.now().strftime("%H%M%S")
    try:
        (dump_dir / f"{prefix}-{stamp}-{slug}.html").write_text(page.content(), encoding="utf-8")
        page.screenshot(path=str(dump_dir / f"{prefix}-{stamp}-{slug}.png"), full_page=True)
        logger.warning("📁 dumped %s-%s-...html + .png", prefix, stamp)
    except Exception as err:
        logger.warning("dump failed: %s", err)


def _hydrate_comments(page: Page) -> None:
    """Scroll the post's comment region into view so LinkedIn hydrates it."""
    # Scroll a few page-heights down — LinkedIn hydrates the comments only
    # once the comment region is close to the viewport.
    for _ in range(HYDRATE_SCROLLS):
        try:
            page.mouse.wheel(0, HYDRATE_WHEEL_PX)
            page.wait_for_timeout(HYDRATE_PAUSE_MS)
        except Exception:
            break
    # Then jump to the "Comment" action button if present — most reliable anchor.
    for anchor_sel in ("button:has-text('Comment')", "a:has-text('comments')"):
        try:
            anchor = page.locator(anchor_sel).first
            if anchor.count() and anchor.is_visible():
                anchor.scroll_into_view_if_needed()
                page.wait_for_timeout(ANCHOR_SETTLE_MS)
                break
        except Exception:
            continue
    page.wait_for_timeout(POST_SETTLE_MS)


def _scroll_until_stable(page: Page) -> None:
    """Scroll until the comment text-box count stops growing."""
    # Scroll until expandable-text-box count stabilises. The post body itself
    # is rendered as ONE text-box, so we need count >= MIN_COMMENT_BOXES before
    # considering the comments loaded (otherwise we exit early on a post-only page).
    # Phase 1: LAZY_LOAD_SCROLLS unconditional scrolls to trigger lazy-load.
    # Phase 2: up to STABLE_SCROLL_PASSES more, exit early on stability with
    # count >= MIN_COMMENT_BOXES.
    for _ in range(LAZY_LOAD_SCROLLS):
        try:
            page.mouse.wheel(0, LAZY_LOAD_WHEEL_PX)
            page.wait_for_timeout(LAZY_LOAD_PAUSE_MS)
        except Exception:
            break
    last_count, stable_passes = -1, 0
    for _ in range(STABLE_SCROLL_PASSES):
        try:
            count = page.locator(SEL_COMMENT_TEXT_NODES).count()
        except Exception:
            count = 0
        if count >= MIN_COMMENT_BOXES and count == last_count:
            stable_passes += 1
            if stable_passes >= STABLE_PASSES_TO_STOP:
                break
        else:
            stable_passes = 0
        last_count = count
        try:
            page.mouse.wheel(0, LAZY_LOAD_WHEEL_PX)
            page.wait_for_timeout(STABLE_SCROLL_PAUSE_MS)
        except Exception:
            break
    logger.info("📊 comment text-boxes on page after scroll: %d", last_count)


def _rows_from_records(records: list[dict], post_url: str,
                       post_posted_at: Optional[str]) -> tuple[list[dict], list[dict]]:
    """The comments and the distinct commenters behind the extractor's records."""
    comments_rows: list[dict] = []
    commenters_seen: dict[str, dict] = {}
    for rec in records:
        account_url = rec.get("account_url") or ""
        text = rec.get("text") or ""
        display_name = rec.get("display_name") or ""
        ck = rec.get("componentkey") or ""

        if not account_url and not text:
            continue

        comment_id = _extract_comment_id(
            ck, fallback_seed=f"{post_url}|{account_url}|{text[:80]}"
        )
        comments_rows.append(
            {
                "platform": "linkedin",
                "comment_id": comment_id,
                "post_url": post_url,
                "commenter_url": account_url,
                "display_name": display_name,
                "text": text,
                "posted_at": rec.get("posted_at_iso"),
                "my_reply_text": rec.get("my_reply_text"),
                "my_replied_at": rec.get("my_replied_at_iso"),
                "post_posted_at": post_posted_at,
            }
        )
        if account_url:
            commenters_seen.setdefault(
                account_url,
                {
                    "platform": "linkedin",
                    "account_url": account_url,
                    "display_name": display_name,
                },
            )
    return comments_rows, list(commenters_seen.values())


def scrape_post_comments(
    page: Page, post_url: str, post_posted_at: Optional[str]
) -> tuple[list[dict], list[dict], Optional[str]]:
    """Return (comments_rows, commenters_rows, structural_error) for a single post URL.

    `structural_error` is the extractor's `error` key (e.g. `no_list_container`)
    when the DOM didn't match expected shape at all — the discriminator `run()`
    uses to tell a quiet day (0 comments, no error) from a broken scrape (0
    comments because extraction never found what it was looking for)."""
    logger.info("➡️ scraping %s", post_url)
    # security-exempt: the address is one of the owner's own posts, from the owner's own post list
    page.goto(post_url, wait_until="domcontentloaded", timeout=POST_LOAD_TIMEOUT_MS)

    # Comments are lazy-loaded — scroll the bottom of the post into view to
    # trigger the comments-section hydration, then wait for the network to
    # settle before we look for comment articles.
    try:
        page.wait_for_load_state("networkidle", timeout=NETWORK_IDLE_TIMEOUT_MS)
    except PWTimeoutError:
        logger.debug("networkidle wait timed out — proceeding anyway")
    page.wait_for_timeout(POST_SETTLE_MS)

    _hydrate_comments(page)

    # Wait for the comment-list container before trying to extract.
    try:
        page.wait_for_selector(SEL_COMMENT_LIST_CONTAINER, timeout=COMMENT_LIST_TIMEOUT_MS)
    except PWTimeoutError:
        logger.warning("⚠️ comment list container not found within %ds on %s",
                       COMMENT_LIST_TIMEOUT_MS // 1000, post_url)

    _try_switch_to_most_recent(page)

    _scroll_until_stable(page)

    _expand_all_comments(page)

    # Final settle before extraction.
    page.wait_for_timeout(EXTRACT_SETTLE_MS)

    my_handle = _my_handle_from_config()
    result = page.evaluate(
        _JS_EXTRACT_COMMENTS,
        {"listSel": SEL_COMMENT_LIST_CONTAINER, "textSel": SEL_COMMENT_TEXT_NODES, "myHandle": my_handle},
    )

    if result.get("error"):
        logger.warning("⚠️ extractor reported %s on %s — dumping page for inspection", result["error"], post_url)
        _dump_debug(page, post_url, prefix="miss")
        return [], [], result["error"]

    records = result.get("records") or []
    if not records:
        logger.warning("⚠️ 0 comments extracted from %s — dumping page for inspection", post_url)
        _dump_debug(page, post_url, prefix="empty")

    comments_rows, commenters = _rows_from_records(records, post_url, post_posted_at)
    logger.info("✅ %s — extracted %d comments", post_url, len(comments_rows))
    return comments_rows, commenters, None


# ---------- Orchestrator ----------

def _dedupe_comments_by_id(rows: list[dict]) -> list[dict]:
    """Collapse rows sharing a `comment_id` into one before the upsert.

    A reply that doesn't carry its own `replaceableComment_...` DOM wrapper
    inherits its parent comment's URN in `_extract_comment_id`, so two
    distinct comments can land in the same batch with the same id —
    Postgres then rejects the *entire* `ON CONFLICT` upsert rather than just
    the colliding rows. Keep whichever row carries a reply
    (more information survives), logging the collision so a genuine
    URN-extraction bug stays visible instead of silently dropping data.
    """
    by_id: dict[str, dict] = {}
    for row in rows:
        cid = row.get("comment_id")
        existing = by_id.get(cid)
        if existing is None:
            by_id[cid] = row
            continue
        logger.warning(
            "⚠️ duplicate comment_id %s — post=%s account=%s vs post=%s account=%s; keeping one",
            cid,
            existing.get("post_url"), existing.get("commenter_url"),
            row.get("post_url"), row.get("commenter_url"),
        )
        if not existing.get("my_reply_text") and row.get("my_reply_text"):
            by_id[cid] = row
    return list(by_id.values())


def _evaluate_scrape_health(total_posts: int, structural_errors: list[str]) -> str:
    """Return `"broken"` when every attempted post's outcome was a structural
    extractor error (or an unhandled exception) rather than a legitimate empty
    result. This is the discriminator that separates a dead selector (18
    consecutive `no_list_container` runs went unnoticed) from an
    ordinary quiet day where posts were visited and simply have no comments
    yet. Comment count alone is deliberately not part of the check — only the
    extractor's own `error` key is, since it is the one signal that tells
    "the DOM didn't match" apart from "there was nothing to find"."""
    return "broken" if total_posts > 0 and len(structural_errors) == total_posts else "ok"


def _write_dry_run(posts: list[dict], all_comments: list[dict], all_commenters: dict[str, dict]) -> None:
    """Write what a live run would persist to a timestamped JSON file."""
    out_path = REPO_ROOT / "results" / "engagement" / f"dryrun-{datetime.now().strftime('%Y%m%d-%H%M%S')}.json"
    ensure_folder(out_path.parent)
    out_path.write_text(
        json.dumps(
            {"posts": [p["post_url"] for p in posts], "comments": all_comments, "commenters": list(all_commenters.values())},
            ensure_ascii=False, indent=2,
        ),
        encoding="utf-8",
    )
    logger.info("📝 dry-run output → %s", out_path)


def _persist(persistable_comments: list[dict], all_commenters: dict[str, dict]) -> list[dict]:
    """Upsert the scrape, then mark replied rows and classify; returns the comments written."""
    # Promote legacy fallback:<hash> comment_ids to the new URN so user-set
    # classifications and statuses carry over to the URN-keyed row that
    # the upsert is about to write. Idempotent — only runs where a new URN
    # exists AND a matching fallback row is present.
    call_with_connection_retry(
        lambda: migrate_fallback_ids_to_urn(platform="linkedin", new_comments=persistable_comments),
        label="database id migration",
    )
    persistable_comments = _dedupe_comments_by_id(persistable_comments)
    # Both writes are upserts, so running one again after a dropped connection is safe.
    call_with_connection_retry(
        lambda: upsert_commenters(list(all_commenters.values())), label="database commenter upsert",
    )
    call_with_connection_retry(
        lambda: upsert_comments(persistable_comments), label="database comment upsert",
    )
    # Auto-mark "I already replied" rows as ignored so the triage inbox
    # only contains comments that actually need my attention.
    flipped = call_with_connection_retry(
        lambda: mark_replied_as_ignored(platform="linkedin"), label="database replied-row update",
    )
    if flipped:
        logger.info("✓ auto-marked %d already-replied row(s) as ignored", flipped)
    # Chain: apply the rule classifier so new comments from whitelist/
    # blacklist commenters get cascaded immediately (no manual click).
    from tools.engagement.classify.local_model import (
        ModelVersionMismatch,  # late import
    )
    try:
        from tools.engagement.classify.rules import classify_pending  # late import
        res = classify_pending(platform="linkedin")
        logger.info("🧮 post-scrape classify: %s", res)
    except ModelVersionMismatch:
        # Raised on purpose: a version-skewed model must abort the run, not leave
        # the new rows 'unknown' behind a green exit. The scrape is already upserted.
        raise
    except Exception as err:  # never let classify failure mask scrape success
        logger.warning("post-scrape classify failed: %s", err)
    return persistable_comments


def run(days: int, *, headless: bool = False, dry_run: bool = False, limit: Optional[int] = None) -> dict:
    # Fail fast when the live database is behind schema.sql. A missing column
    # used to surface only on the final upsert — after a full two-minute scrape
    # — so 20 consecutive runs did all their work and threw it away.
    # A dry run writes nothing, so it has nothing to verify.
    if not dry_run and verify_schema() == "unverified":
        logger.warning(
            "⚠️ proceeding with an UNVERIFIED schema — a column mismatch "
            "will not surface until the upsert"
        )
    li_cfg = load_linkedin_config()
    posts = fetch_recent_li_posts(days)
    if limit:
        posts = posts[:limit]
    if not posts:
        logger.warning("⚠️ no posts to scrape")
        return {
            "posts": 0, "comments": 0, "commenters": 0,
            "structural_failures": 0, "status": _evaluate_scrape_health(0, []),
        }

    all_comments: list[dict] = []
    all_commenters: dict[str, dict] = {}
    # Per-post structural-error tracking — the extractor's `error`
    # key, not comment count, is the reliable "did extraction actually work"
    # signal. A post-level exception counts as structural too: the scrape never
    # produced a real result for it either.
    structural_errors: list[str] = []

    with LinkedInSession(li_cfg, headless=headless) as session:
        try:
            session.goto_with_login_check(li_cfg["feed_url"])
        except LoginRequiredError:
            logger.error("❌ LinkedIn session expired — run `python -m tools.planning.linkedin.bootstrap_session`")
            raise

        for p in posts:
            try:
                comments, commenters, structural_error = scrape_post_comments(
                    session.page, p["post_url"], p["post_posted_at"]
                )
                all_comments.extend(comments)
                for c in commenters:
                    all_commenters.setdefault(c["account_url"], c)
                if structural_error:
                    structural_errors.append(structural_error)
            except Exception as err:
                logger.exception("❌ failed scraping %s: %s", p["post_url"], err)
                session.screenshot_failure(f"scrape-fail-{p.get('day') or 'na'}")
                structural_errors.append(f"exception:{type(err).__name__}")

    # Strip side-channel fields before persisting comments.
    persistable_comments = [{k: v for k, v in c.items() if not k.startswith("_")} for c in all_comments]

    if dry_run:
        _write_dry_run(posts, all_comments, all_commenters)
    else:
        persistable_comments = _persist(persistable_comments, all_commenters)

    status = _evaluate_scrape_health(len(posts), structural_errors)
    if status == "broken":
        logger.error(
            "❌ scrape structurally broken — all %d attempted post(s) failed with a structural error: %s",
            len(posts), ", ".join(structural_errors),
        )

    return {
        "posts": len(posts),
        "comments": len(persistable_comments),
        "commenters": len(all_commenters),
        "structural_failures": len(structural_errors),
        "status": status,
    }


def main() -> None:  # pragma: no cover
    parser = argparse.ArgumentParser(description="Scrape LinkedIn comments on my own posts.")
    parser.add_argument("--days", type=int, default=None, help="lookback window; default from config.engagement.default_days")
    parser.add_argument("--limit", type=int, default=None, help="cap on number of posts to scrape (debug)")
    parser.add_argument("--headless", action="store_true", help="run Chrome headless (default headful)")
    parser.add_argument("--dry-run", action="store_true", help="don't upsert; write a json dump to results/engagement/")
    parser.add_argument("--debug", action="store_true")
    args = parser.parse_args()

    force_utf8_stdio()
    # Configure the package-root logger so siblings (engagement.db,
    # engagement.classify.*, engagement.reputation) propagate into the same log
    # file. Naming a leaf here leaves them with no configured ancestor, so they
    # fall through to logging.lastResort — stderr-only, WARNING+.
    setup_logger("engagement", level=logging.DEBUG if args.debug else logging.INFO, file_logging=True)
    logging.getLogger().setLevel(logging.DEBUG if args.debug else logging.INFO)

    cfg = load_config().get("engagement", {})
    days = args.days if args.days is not None else cfg.get("default_days", 5)
    result = run(days=days, headless=args.headless, dry_run=args.dry_run, limit=args.limit)
    print(json.dumps(result, indent=2))

    # A scrape where every attempted post came back structurally
    # broken (extractor error / exception on all of them) must fail the run
    # instead of reporting green — that's what let an 18-run outage go unseen.
    if result.get("status") == "broken":
        sys.exit(1)


if __name__ == "__main__":
    main()

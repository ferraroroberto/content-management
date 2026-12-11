"""LinkedIn hybrid carousel routing and PDF match floor tests.

Covers multi-part illustrations that carry both ``illustration LI`` (for Notion
publication history) and a ``carrousel`` ``post LI`` page, prefix-normalized
carousel folder matching across ``books``, ``monographic``, and
``individual illustrations with parts``, and the hard failure floor on
low-confidence PDF matches.
"""

from __future__ import annotations

import json
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

from tools.planning.linkedin.linkedin_carousel_pdf import locate_pdf
from tools.planning.linkedin.schedule_linkedin_posts import (
    _classify_route,
    fetch_wip_li_rows,
)

REPO_ROOT = Path(__file__).resolve().parents[2]


def _make_editorial_page(
    page_id: str,
    day: str,
    *,
    illust_ids: list[str] | None = None,
    article_ids: list[str] | None = None,
    post_ids: list[str] | None = None,
    newsletter_ids: list[str] | None = None,
) -> dict:
    return {
        "id": page_id,
        "properties": {
            "day": {"type": "title", "title": [{"plain_text": day}]},
            "Work in Progress LI": {"type": "checkbox", "checkbox": True},
            "illustration LI": {
                "type": "relation",
                "relation": [{"id": i} for i in (illust_ids or [])],
            },
            "article LI": {
                "type": "relation",
                "relation": [{"id": i} for i in (article_ids or [])],
            },
            "post LI": {
                "type": "relation",
                "relation": [{"id": i} for i in (post_ids or [])],
            },
            "newsletter LI": {
                "type": "relation",
                "relation": [{"id": i} for i in (newsletter_ids or [])],
            },
            "link LI": {"type": "url", "url": None},
        },
    }


def _make_post_page(page_id: str, post_type: str | None) -> dict:
    select_val = {"name": post_type} if post_type is not None else None
    return {
        "id": page_id,
        "properties": {
            "type": {"type": "select", "select": select_val},
        },
    }


ED_COLS = {
    "title_day": "day",
    "wip_checkbox": "Work in Progress LI",
    "illustration_rel": "illustration LI",
    "article_rel": "article LI",
    "post_rel": "post LI",
    "newsletter_rel": "newsletter LI",
    "post_url": "link LI",
}


class RouteClassificationTests(unittest.TestCase):
    def test_hybrid_carousel_routes_to_carousel(self):
        self.assertEqual(
            _classify_route(1, 0, 1, 0, post_is_carousel=True),
            "CAROUSEL",
        )

    def test_hybrid_non_carousel_post_stays_ill(self):
        self.assertEqual(
            _classify_route(1, 0, 1, 0, post_is_carousel=False),
            "ILL",
        )

    def test_hybrid_with_newsletter_stays_ill(self):
        self.assertEqual(
            _classify_route(1, 0, 1, 1, post_is_carousel=True),
            "ILL",
        )

    def test_standard_routes_unchanged(self):
        self.assertEqual(_classify_route(1, 0, 0, 0), "ILL")
        self.assertEqual(_classify_route(1, 1, 1, 0), "POST")
        self.assertEqual(_classify_route(0, 0, 1, 0), "CAROUSEL")
        self.assertIsNone(_classify_route(0, 0, 1, 1))


class FetchWipLiRowsHybridTests(unittest.TestCase):
    def test_hybrid_row_checks_post_type_and_routes_carrousel(self):
        page_car = _make_editorial_page(
            "ed-car", "20261218", illust_ids=["ill-1"], post_ids=["post-car"],
        )
        page_post = _make_editorial_page(
            "ed-post", "20261219", illust_ids=["ill-2"], post_ids=["post-std"],
        )
        page_nl = _make_editorial_page(
            "ed-nl", "20261220", illust_ids=["ill-3"], post_ids=["post-nl"],
            newsletter_ids=["nl-1"],
        )
        page_ill = _make_editorial_page(
            "ed-ill", "20261221", illust_ids=["ill-4"],
        )
        post_pages = {
            "post-car": _make_post_page("post-car", "carrousel"),
            "post-std": _make_post_page("post-std", "post"),
        }
        iter_items = [
            (page_car, date(2026, 12, 18)),
            (page_post, date(2026, 12, 19)),
            (page_nl, date(2026, 12, 20)),
            (page_ill, date(2026, 12, 21)),
        ]

        with (
            mock.patch(
                "tools.planning.linkedin.schedule_linkedin_posts.iter_wip_pages",
                return_value=iter_items,
            ),
            mock.patch(
                "tools.planning.linkedin.schedule_linkedin_posts.retrieve_page",
                side_effect=lambda _n, pid: post_pages[pid],
            ) as mock_retrieve,
        ):
            rows = fetch_wip_li_rows(
                object(), "db-id", ED_COLS, None, {"post_type": "type"},
            )

        by_day = {r.day_title: r for r in rows}
        self.assertEqual(by_day["20261218"].route, "CAROUSEL")
        self.assertEqual(by_day["20261218"].post_page_id, "post-car")
        self.assertEqual(by_day["20261219"].route, "ILL")
        self.assertEqual(by_day["20261220"].route, "ILL")
        self.assertEqual(by_day["20261221"].route, "ILL")
        # Only the two ambiguous hybrid rows without newsletter LI needed a lookup.
        looked_up = [c.args[1] for c in mock_retrieve.call_args_list]
        self.assertEqual(looked_up, ["post-car", "post-std"])


class CarouselPdfLocateTests(unittest.TestCase):
    def _build_tree(self, root: Path) -> None:
        folders = {
            root / "books" / "book thread - The Almanack of Naval Ravikant": "The Almanack of Naval Ravikant.pdf",
            root / "books" / "book thread - The Fearless Organization": "The Fearless Organization - part 2.pdf",
            root / "monographic" / "monographic thread - sleep 1": "sleep 1.pdf",
            root / "individual illustrations with parts" / "timeline - arrival fallacy": "the arrival fallacy.pdf",
        }
        for folder, pdf_name in folders.items():
            folder.mkdir(parents=True, exist_ok=True)
            (folder / pdf_name).write_bytes(b"%PDF-1.4\n")

    def test_default_subfolders_locate_individual_illustration_with_parts(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._build_tree(root)
            doc = locate_pdf(
                "timeline - arrival fallacy",
                {"thread_root": str(root), "fuzzy_min_ratio": 0.6, "doc_title_max_chars": 50},
            )
            self.assertEqual(doc.pdf_path.name, "the arrival fallacy.pdf")
            self.assertEqual(doc.doc_title, "the arrival fallacy")
            self.assertAlmostEqual(doc.folder_match_ratio, 1.0)

    def test_prefix_normalization_matches_short_monographic_and_book_titles(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._build_tree(root)
            cfg = {"thread_root": str(root), "fuzzy_min_ratio": 0.6, "doc_title_max_chars": 50}
            sleep_doc = locate_pdf("LI - sleep 01", cfg)
            self.assertEqual(sleep_doc.pdf_path.name, "sleep 1.pdf")
            self.assertGreaterEqual(sleep_doc.folder_match_ratio, 0.99)

            book_doc = locate_pdf("LI - book - The Fearless Organization - part 2", cfg)
            self.assertEqual(book_doc.pdf_path.name, "The Fearless Organization - part 2.pdf")
            self.assertGreaterEqual(book_doc.folder_match_ratio, 0.8)

    def test_low_ratio_match_raises_instead_of_returning_wrong_pdf(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._build_tree(root)
            cfg = {
                "thread_root": str(root),
                "subfolders": ["books", "monographic"],
                "fuzzy_min_ratio": 0.6,
                "doc_title_max_chars": 50,
            }
            with self.assertRaises(FileNotFoundError) as ctx:
                locate_pdf("timeline - arrival fallacy", cfg)
            self.assertIn("timeline - arrival fallacy", str(ctx.exception))
            self.assertIn("0.60", str(ctx.exception))


class ConfigExampleLinkedinTests(unittest.TestCase):
    def test_config_example_has_carousel_subfolders_and_notion_columns(self):
        data = json.loads((REPO_ROOT / "config" / "config_example.json").read_text(encoding="utf-8"))
        li = data["linkedin"]
        self.assertIn("individual illustrations with parts", li["carousel"]["subfolders"])
        self.assertEqual(li["editorial_columns"]["newsletter_rel"], "newsletter LI")
        self.assertEqual(li["posts_columns"]["post_type"], "type")


if __name__ == "__main__":
    unittest.main()

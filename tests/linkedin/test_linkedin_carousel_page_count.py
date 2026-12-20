"""A LinkedIn carousel is scheduled only when its page count is confirmed twice.

Before upload, ``load_pdf_pages`` reads the source PDF whole and counts its
pages, refusing a truncated, pageless or unreadable file. After upload, the
composer's document card must show the same count before the Schedule dialog
opens; a different or unreadable count fails the row (``RowStatus.FAIL``), so
the run reports it instead of publishing an empty carousel.

No browser, no network: PDFs are built in memory with pypdf, and the composer
is a fake page with a virtual clock.

Run: & .\\.venv\\Scripts\\python.exe -m pytest tests/linkedin/test_linkedin_carousel_page_count.py -q
"""

from __future__ import annotations

import contextlib
import io
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

from pypdf import PdfWriter

from tools.planning.linkedin import linkedin_document_pages as pages
from tools.planning.linkedin import schedule_linkedin_posts as li
from tools.planning.linkedin.linkedin_carousel_pdf import CarouselDoc, load_pdf_pages

PRE_UPLOAD_STEPS = ("_click_start_a_post", "_click_more", "_click_add_a_document",
                    "_share_document_choose_file", "_fill_document_title",
                    "_wait_for_pdf_upload", "_click_document_done")
POST_UPLOAD_STEPS = ("fill_caption_with_mentions", "open_schedule_dialog",
                     "set_schedule_datetime", "finalize_schedule")


def _pdf_bytes(pages: int) -> bytes:
    writer = PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(width=540, height=540)
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


def _doc(path: Path, **extra) -> CarouselDoc:
    return CarouselDoc(pdf_path=path, doc_title=path.stem, folder_match_ratio=1.0,
                       matched_folder=path.parent, truncated=False, **extra)


class _Texts:
    def __init__(self, texts: list[str]):
        self._texts = texts

    def get_by_text(self, _pattern) -> "_Texts":
        return self

    def all_inner_texts(self) -> list[str]:
        return list(self._texts)


class _ClockPage:
    """Fake page whose clock only moves inside ``wait_for_timeout``."""

    def __init__(self):
        self.now = 0

    def evaluate(self, _expr: str) -> int:
        return self.now

    def wait_for_timeout(self, ms: int) -> None:
        self.now += ms


class LocalPdfCheckTests(unittest.TestCase):
    def _write(self, data: bytes) -> Path:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / "The Fearless Organization - part 2.pdf"
        path.write_bytes(data)
        return path

    def test_whole_pdf_is_counted_and_its_bytes_kept(self) -> None:
        data = _pdf_bytes(17)
        doc = load_pdf_pages(_doc(self._write(data)))
        self.assertEqual(doc.page_count, 17)
        self.assertEqual(doc.pdf_bytes, data)

    def test_truncated_pdf_is_refused(self) -> None:
        data = _pdf_bytes(17)
        with self.assertRaisesRegex(RuntimeError, "truncated"):
            load_pdf_pages(_doc(self._write(data[: len(data) // 2])))

    def test_pdf_with_no_pages_is_refused(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "0 pages"):
            load_pdf_pages(_doc(self._write(_pdf_bytes(0))))

    def test_empty_file_is_refused(self) -> None:
        with self.assertRaises(RuntimeError):
            load_pdf_pages(_doc(self._write(b"")))

    def test_short_read_of_a_cloud_file_is_refused(self) -> None:
        data = _pdf_bytes(3)
        path = self._write(data)
        with mock.patch.object(Path, "read_bytes", return_value=data[:-10]):
            with self.assertRaisesRegex(RuntimeError, "incomplete"):
                load_pdf_pages(_doc(path))


class ComposerPageCountReadTests(unittest.TestCase):
    def _read(self, texts: list[str]):
        page = _ClockPage()
        with mock.patch.object(pages, "composer_dialog", return_value=_Texts(texts)):
            return pages.read_document_page_count(page, timeout_ms=1000)

    def test_count_is_read_from_the_document_card(self) -> None:
        self.assertEqual(self._read(["The Fearless Organization - part 2 • 17 pages"]), 17)

    def test_spanish_card_is_read(self) -> None:
        self.assertEqual(self._read(["documento • 12 páginas"]), 12)

    def test_no_card_reads_as_unknown_not_zero(self) -> None:
        self.assertIsNone(self._read([]))


class CarouselRowRefusesUnconfirmedCountTests(unittest.TestCase):
    """The pre-fix row scheduled whatever LinkedIn attached; these fail on it."""

    def _run(self, shown):
        row = li.ScheduleRow("row", date(2026, 12, 20), "CAROUSEL", None, "post", 0, 0, None)
        doc = _doc(Path("The Fearless Organization - part 2.pdf"),
                   pdf_bytes=b"%PDF", page_count=17)
        with contextlib.ExitStack() as stack:
            for name in PRE_UPLOAD_STEPS:
                stack.enter_context(mock.patch.object(li, name))
            after = {name: stack.enter_context(mock.patch.object(li, name))
                     for name in POST_UPLOAD_STEPS}
            stack.enter_context(mock.patch.object(li, "_resolve_schedule_time", return_value=(8, 0)))
            stack.enter_context(mock.patch.object(pages, "read_document_page_count", return_value=shown))
            session = mock.Mock(page=_ClockPage())
            try:
                status = li.schedule_one_carousel_row(
                    session, {"feed_url": "https://example.invalid/feed"}, row, doc,
                    "caption", dry_run=False,
                )
            except RuntimeError as err:
                return err, after
            return status, after

    def test_zero_page_document_is_not_scheduled(self) -> None:
        result, after = self._run(0)
        self.assertIsInstance(result, RuntimeError)
        self.assertIn("0 pages", str(result))
        after["open_schedule_dialog"].assert_not_called()
        after["finalize_schedule"].assert_not_called()

    def test_unreadable_count_is_not_scheduled(self) -> None:
        result, after = self._run(None)
        self.assertIsInstance(result, RuntimeError)
        self.assertIn("no page count", str(result))
        after["finalize_schedule"].assert_not_called()

    def test_matching_count_is_scheduled(self) -> None:
        result, after = self._run(17)
        self.assertEqual(result, "20261220: LIVE scheduled")
        after["finalize_schedule"].assert_called_once()

    def test_unchecked_pdf_is_refused_before_the_browser(self) -> None:
        row = li.ScheduleRow("row", date(2026, 12, 20), "CAROUSEL", None, "post", 0, 0, None)
        session = mock.Mock()
        with self.assertRaisesRegex(RuntimeError, "not page-checked"):
            li.schedule_one_carousel_row(session, {"feed_url": "x"}, row,
                                         _doc(Path("a.pdf")), "caption", dry_run=False)
        session.goto_with_login_check.assert_not_called()


if __name__ == "__main__":
    unittest.main()

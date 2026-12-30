"""Clip files whose Notion name carries Windows-illegal characters (issue #317).

The 2026-09-26 live run failed the weekly video on all four platforms before
any browser work: ``filePC`` was "start small: the 10-at-10 method", but
Windows can't store a colon, so the exported clip is
"start small the 10-at-10 method.mp4". ``load_clip_payload`` built the path
verbatim and raised ``Video file not found``.

These tests pin the fix: the verbatim name still wins when it exists, the
Windows-safe name is the fallback, and a genuinely missing clip still raises
and names both candidates.

Run: & .\\.venv\\Scripts\\python.exe -m unittest discover tests -v
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from tools.planning.videos import videos_session as vs  # noqa: E402

LIVE_FILE_PC = "start small: the 10-at-10 method"
ON_DISK_STEM = "start small the 10-at-10 method"


class WindowsSafeFilenameTests(unittest.TestCase):
    def test_drops_illegal_chars_and_collapses_whitespace(self) -> None:
        self.assertEqual(vs.windows_safe_filename(LIVE_FILE_PC), ON_DISK_STEM)
        self.assertEqual(vs.windows_safe_filename('why? "now" | later*'), "why now later")
        self.assertEqual(vs.windows_safe_filename("trailing dots..."), "trailing dots")

    def test_clean_name_is_unchanged(self) -> None:
        name = "learn like nobody's watching (or evaluating) you"
        self.assertEqual(vs.windows_safe_filename(name), name)


@pytest.mark.windows_only
class LoadClipPayloadPathTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.folder = self._tmp.name + "\\"
        self.addCleanup(self._tmp.cleanup)

    def _load(self, file_pc: str, hydrate_effect=None):
        props = {"clip_pc": self.folder, "file_pc": file_pc}
        with mock.patch.object(vs, "first_clip_relation_id", return_value="rel"), \
             mock.patch.object(vs, "retrieve_page", return_value={}), \
             mock.patch.object(vs, "page_title", return_value="clip"), \
             mock.patch.object(vs, "_clip_string_property",
                               side_effect=lambda _p, _c, role: props.get(role, "short")), \
             mock.patch.object(vs, "get_page_body_text", return_value="long"), \
             mock.patch.object(vs, "ensure_local_file", side_effect=hydrate_effect) as self.hydrate, \
             mock.patch.object(vs, "ensure_platform_safe_clip", side_effect=lambda p: p):
            return vs.load_clip_payload(None, {}, {}, {})

    def _touch(self, stem: str, ext: str) -> Path:
        path = Path(self.folder) / f"{stem}{ext}"
        path.write_bytes(b"x")
        return path

    def test_illegal_char_name_resolves_to_windows_safe_file(self) -> None:
        video = self._touch(ON_DISK_STEM, ".mp4")
        payload = self._load(LIVE_FILE_PC)
        self.assertEqual(payload.video_path, video)

    def test_clean_name_resolves_verbatim(self) -> None:
        video = self._touch("first build then earn", ".mp4")
        payload = self._load("first build then earn")
        self.assertEqual(payload.video_path, video)

    def test_clip_without_png_thumb_still_loads(self) -> None:
        video = self._touch("first build then earn", ".mp4")
        payload = self._load("first build then earn")
        self.assertEqual(payload.video_path, video)
        self.hydrate.assert_called_once_with(video)

    def test_unhydratable_png_thumb_is_never_touched(self) -> None:
        video = self._touch("first build then earn", ".mp4")
        thumb = self._touch("first build then earn", ".png")

        def hydrate(path, **_kwargs):
            if path == thumb:
                raise RuntimeError("thumb stuck online-only")

        payload = self._load("first build then earn", hydrate_effect=hydrate)
        self.assertEqual(payload.video_path, video)

    def test_missing_clip_raises_naming_both_candidates(self) -> None:
        with self.assertRaises(FileNotFoundError) as ctx:
            self._load(LIVE_FILE_PC)
        msg = str(ctx.exception)
        self.assertIn(f"{LIVE_FILE_PC}.mp4", msg)
        self.assertIn(f"{ON_DISK_STEM}.mp4", msg)


class ClipStringPropertyTests(unittest.TestCase):
    COLS = {"clip_pc": "clipPC", "caption_text": "Text"}

    def _read(self, prop: dict, role: str = "clip_pc") -> str:
        col = self.COLS[role]
        return vs._clip_string_property({"properties": {col: prop}}, self.COLS, role)

    def test_flattens_every_string_shape(self) -> None:
        seg = [{"plain_text": " a"}, {"plain_text": "b "}]
        cases = [
            {"type": "rich_text", "rich_text": seg},
            {"type": "title", "title": seg},
            {"type": "formula", "formula": {"type": "string", "string": " ab "}},
            {"type": "url", "url": " ab "},
        ]
        for prop in cases:
            with self.subTest(type=prop["type"]):
                self.assertEqual(self._read(prop), "ab")

    def test_empty_or_missing_property_is_empty_string(self) -> None:
        self.assertEqual(self._read({"type": "url", "url": None}), "")
        self.assertEqual(self._read({"type": "rich_text", "rich_text": []}, "caption_text"), "")
        self.assertEqual(vs._clip_string_property({"properties": {}}, self.COLS, "clip_pc"), "")


if __name__ == "__main__":
    unittest.main()

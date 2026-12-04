"""The platform-safe transcode cache only ever holds a finished ffmpeg output.

``ensure_platform_safe_clip`` reuses whatever non-empty file sits at the cache
path, so a run stopped mid-transcode must leave nothing there. Only ffmpeg and
the probe are faked; the files are real, in a temp folder.

Run: & .\\.venv\\Scripts\\python.exe -m unittest discover tests -v
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tools.planning.videos import videos_session as vs

PROBE = {"size": 50 * 1_048_576, "bit_rate": 20_000_000, "has_non_av_stream": False}


class TranscodeCacheTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cache_dir = Path(tmp.name) / "cache"
        self.master = Path(tmp.name) / "master.mp4"
        self.master.write_bytes(b"master")
        self.tcfg = {
            "enabled": True,
            "cache_dir": str(self.cache_dir),
            "max_size_mb": 1,
            "max_bitrate_mbps": 0,
            "target_bitrate_mbps": 5,
        }
        self.cache = vs._transcode_cache_path(self.master, self.tcfg)
        for p in (
            patch.object(vs.shutil, "which", return_value="ffmpeg"),
            patch.object(vs, "_probe_video", return_value=PROBE),
        ):
            p.start()
            self.addCleanup(p.stop)

    def transcode(self, *, dies_with: BaseException | None = None) -> Path:
        """Run the real entry point with an ffmpeg that writes, then maybe dies."""

        def fake_ffmpeg(args, **kwargs):
            out = Path(args[-1])
            self.written_to = out
            out.write_bytes(b"truncated" if dies_with else b"complete")
            if dies_with:
                raise dies_with

        with patch.object(vs, "run_ffmpeg", side_effect=fake_ffmpeg):
            return vs.ensure_platform_safe_clip(self.master, self.tcfg)

    def test_ffmpeg_never_writes_to_the_cache_path_itself(self) -> None:
        # A killed process runs no cleanup, so only the target path protects the cache.
        result = self.transcode()

        self.assertNotEqual(self.written_to, self.cache)
        self.assertEqual(self.written_to.parent, self.cache.parent)
        self.assertEqual(self.written_to.suffix, ".mp4", "ffmpeg picks the container from the suffix")
        self.assertEqual(result, self.cache)
        self.assertEqual(self.cache.read_bytes(), b"complete")
        self.assertEqual(list(self.cache_dir.iterdir()), [self.cache])

    def test_an_interrupted_transcode_is_not_reused(self) -> None:
        with self.assertRaises(KeyboardInterrupt):
            self.transcode(dies_with=KeyboardInterrupt())
        self.assertEqual(list(self.cache_dir.iterdir()), [])

        self.assertEqual(self.transcode(), self.cache)
        self.assertEqual(self.cache.read_bytes(), b"complete")

    def test_a_failed_transcode_falls_back_to_the_master(self) -> None:
        result = self.transcode(dies_with=RuntimeError("ffmpeg failed"))

        self.assertEqual(result, self.master)
        self.assertEqual(list(self.cache_dir.iterdir()), [])


if __name__ == "__main__":
    unittest.main()

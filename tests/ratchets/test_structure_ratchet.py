"""The vendored structure ratchet turns red on a seeded violation.

The real script on a throwaway git repo: no network, never the real database or config.

Run: & .\\.venv\\Scripts\\python.exe -m unittest tests.ratchets.test_structure_ratchet -v
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))

import fleet_ratchets

from config.no_window import NO_WINDOW  # noqa: E402

_RATCHETS = __import__("pathlib").Path(fleet_ratchets.__path__[0])

SCRIPT = _RATCHETS / "structure_ratchet.py"


class GrowthTurnsTheGateRedTests(unittest.TestCase):
    """The real vendored script, on a throwaway git repo with one baselined giant."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name)
        (self.repo / "scripts").mkdir()
        shutil.copy(SCRIPT, self.repo / "scripts" / "structure_ratchet.py")
        # every ratchet loads this sibling to find its baseline in .ratchets/
        shutil.copy(SCRIPT.with_name("ratchet_baseline.py"), self.repo / "scripts" / "ratchet_baseline.py")
        shutil.copy(SCRIPT.with_name("structure_layout.py"), self.repo / "scripts" / "structure_layout.py")
        shutil.copy(SCRIPT.with_name("structure_band.py"), self.repo / "scripts" / "structure_band.py")
        (self.repo / "tests").mkdir()
        (self.repo / "tests" / "test_x.py").write_text("def test_x() -> None:\n    pass\n", encoding="utf-8")
        self.giant = self.repo / "tool.py"
        self.original = "".join(f"x{i} = {i}\n" for i in range(1001))
        self.giant.write_text(self.original, encoding="utf-8")
        self._write_fleet('shape = "pipeline-cli"\n')
        self._git("init", "-q")
        self._git("add", "-A")
        self._ratchet("--init")

    def _write_fleet(self, head: str) -> None:
        (self.repo / ".fleet.toml").write_text(head + "[structure_ratchet]\nenabled = true\n", encoding="utf-8")

    def _sh(self, *argv: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            list(argv), cwd=self.repo, capture_output=True, text=True, encoding="utf-8",
            errors="replace", stdin=subprocess.DEVNULL, creationflags=NO_WINDOW, check=False,
        )

    def _git(self, *args: str) -> None:
        done = self._sh("git", "-c", "user.name=t", "-c", "user.email=t@t", *args)
        self.assertEqual(done.returncode, 0, done.stderr)

    def _ratchet(self, *args: str) -> subprocess.CompletedProcess[str]:
        return self._sh(sys.executable, str(self.repo / "scripts" / "structure_ratchet.py"), *args)

    def test_a_baselined_file_passes_at_its_size(self) -> None:
        self.assertEqual(self._ratchet().returncode, 0)

    def test_a_line_added_to_a_baselined_file_fails_and_reverting_passes(self) -> None:
        self.giant.write_text(self.original + "y = 1\n", encoding="utf-8")
        proc = self._ratchet()
        self.assertEqual(proc.returncode, 1)
        self.assertIn("tool.py", proc.stdout + proc.stderr)
        self.giant.write_text(self.original, encoding="utf-8")
        self.assertEqual(self._ratchet().returncode, 0)

    def test_an_unknown_shape_is_not_confirmed_not_a_pass(self) -> None:
        self._write_fleet('shape = "no-such-shape"\n')
        self.assertEqual(self._ratchet().returncode, 3)


if __name__ == "__main__":
    unittest.main()

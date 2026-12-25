"""The vendored docs ratchet turns red on a seeded violation.

The real script on a throwaway git repo: no network, never the real database or config.

Run: & .\\.venv\\Scripts\\python.exe -m unittest tests.unit.ratchets.test_docs_ratchet -v
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO_ROOT))

import fleet_ratchets

from config.no_window import NO_WINDOW  # noqa: E402

_RATCHETS = __import__("pathlib").Path(fleet_ratchets.__path__[0])

SCRIPT = _RATCHETS / "docs_ratchet.py"


class AddedReferenceTurnsTheGateRedTests(unittest.TestCase):
    """The real vendored script, on a throwaway git repo shaped like this one."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name)
        (self.repo / "scripts").mkdir()
        shutil.copy(SCRIPT, self.repo / "scripts" / "docs_ratchet.py")
        # every ratchet loads this sibling to find its baseline in .ratchets/
        shutil.copy(SCRIPT.with_name("ratchet_baseline.py"), self.repo / "scripts" / "ratchet_baseline.py")
        (self.repo / "docs").mkdir()
        (self.repo / "README.md").write_text("# Demo\n\nStates what is true.\n", encoding="utf-8")
        (self.repo / "docs" / "guide.md").write_text("# Guide\n\nStates why.\n", encoding="utf-8")
        (self.repo / ".fleet.toml").write_text("[docs_ratchet]\nenabled = true\n", encoding="utf-8")
        self._git("init", "-q")
        self._git("add", "-A")
        self._ratchet("--init")

    def _git(self, *args: str) -> None:
        subprocess.run(
            ["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=self.repo,
            check=True, capture_output=True, stdin=subprocess.DEVNULL, creationflags=NO_WINDOW,
        )

    def _ratchet(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(self.repo / "scripts" / "docs_ratchet.py"), *args], cwd=self.repo,
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            stdin=subprocess.DEVNULL, creationflags=NO_WINDOW, check=False,
        )

    def test_a_clean_tree_passes(self) -> None:
        self.assertEqual(self._ratchet().returncode, 0)

    def test_an_added_issue_reference_fails_by_file_name(self) -> None:
        (self.repo / "docs" / "guide.md").write_text("# Guide\n\nAdded in #123.\n", encoding="utf-8")
        proc = self._ratchet()
        self.assertEqual(proc.returncode, 1)
        self.assertIn("docs/guide.md", proc.stdout + proc.stderr)

    def test_an_unclosed_fence_is_not_confirmed_not_a_pass(self) -> None:
        (self.repo / "docs" / "guide.md").write_text("# Guide\n\n```\nnever closed #123\n", encoding="utf-8")
        proc = self._ratchet()
        self.assertEqual(proc.returncode, 3)
        self.assertIn("docs/guide.md", proc.stdout + proc.stderr)


if __name__ == "__main__":
    unittest.main()

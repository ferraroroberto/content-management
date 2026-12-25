"""The vendored doc refs ratchet turns red on a seeded violation.

The real script on a throwaway git repo: no network, never the real database or config.

Run: & .\\.venv\\Scripts\\python.exe -m unittest tests.unit.ratchets.test_doc_refs_ratchet -v
"""

from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO_ROOT))

import fleet_ratchets

from tests.unit.ratchets import test_structure_ratchet as sibling  # noqa: E402

_RATCHETS = __import__("pathlib").Path(fleet_ratchets.__path__[0])

SCRIPT = _RATCHETS / "doc_refs_ratchet.py"


class MissingPathTurnsTheGateRedTests(unittest.TestCase):
    """The real vendored script, on a throwaway git repo whose README names a real file."""

    CLEAN = "# Tool\n\nRun `scripts/doc_refs_ratchet.py` to check.\n"
    DANGLING = CLEAN + "\nSee `scripts/no_such_tool.py` too.\n"

    # the sibling stage's throwaway-repo helpers, shared rather than copied
    _sh = sibling.GrowthTurnsTheGateRedTests._sh
    _git = sibling.GrowthTurnsTheGateRedTests._git

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name)
        (self.repo / "scripts").mkdir()
        (self.repo / "scripts" / "doc_refs_ratchet.py").write_bytes(SCRIPT.read_bytes())
        # every ratchet loads this sibling to find its baseline in .ratchets/
        (self.repo / "scripts" / "ratchet_baseline.py").write_bytes(SCRIPT.with_name("ratchet_baseline.py").read_bytes())
        # the ratchet loads this sibling to read fenced layout trees
        (self.repo / "scripts" / "doc_refs").mkdir()
        (self.repo / "scripts" / "doc_refs" / "doc_refs_trees.py").write_bytes(
            (SCRIPT.parent / "doc_refs" / "doc_refs_trees.py").read_bytes())
        self.readme = self.repo / "README.md"
        self.readme.write_text(self.CLEAN, encoding="utf-8")
        (self.repo / ".fleet.toml").write_text("[doc_refs_ratchet]\nenabled = true\n", encoding="utf-8")
        self._git("init", "-q")
        self._git("add", "-A")
        self._ratchet("--init")

    def _ratchet(self, *args: str) -> subprocess.CompletedProcess[str]:
        return self._sh(sys.executable, str(self.repo / "scripts" / "doc_refs_ratchet.py"), *args)

    def test_a_doc_naming_existing_paths_passes(self) -> None:
        self.assertEqual(self._ratchet().returncode, 0)

    def test_a_missing_path_fails_by_name_and_removing_it_passes(self) -> None:
        self.readme.write_text(self.DANGLING, encoding="utf-8")
        proc = self._ratchet()
        self.assertEqual(proc.returncode, 1)
        self.assertIn("scripts/no_such_tool.py", proc.stdout + proc.stderr)
        self.readme.write_text(self.CLEAN, encoding="utf-8")
        self.assertEqual(self._ratchet().returncode, 0)

    def test_an_unclosed_fence_is_not_confirmed_not_a_pass(self) -> None:
        self.readme.write_text(self.CLEAN + "```\nnever closed\n", encoding="utf-8")
        self.assertEqual(self._ratchet().returncode, 3)


if __name__ == "__main__":
    unittest.main()

"""The vendored dead code ratchet turns red on a seeded violation.

The real script on a throwaway git repo: no network, never the real database or config.

Run: & .\\.venv\\Scripts\\python.exe -m unittest tests.unit.ratchets.test_dead_code_ratchet -v
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO_ROOT))

import fleet_ratchets

from tests.unit.ratchets import test_structure_ratchet as sibling  # noqa: E402

_RATCHETS = __import__("pathlib").Path(fleet_ratchets.__path__[0])

SCRIPT = _RATCHETS / "dead_code_ratchet.py"


class UncalledFunctionTurnsTheGateRedTests(unittest.TestCase):
    """The real vendored script, on a throwaway git repo with one called function."""

    CLEAN = "def used() -> int:\n    return 1\n\n\nprint(used())\n"
    DEAD = CLEAN + "\n\ndef never_called() -> int:\n    return 2\n"

    # the sibling stage's throwaway-repo helpers, shared rather than copied
    _sh = sibling.GrowthTurnsTheGateRedTests._sh
    _git = sibling.GrowthTurnsTheGateRedTests._git

    def setUp(self) -> None:
        # dead code is a weekly check: a per-change run exits 0 without judging
        weekly = mock.patch.dict(os.environ, {"FLEET_RATCHET_TIER": "weekly"})
        weekly.start()
        self.addCleanup(weekly.stop)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name)
        (self.repo / "scripts").mkdir()
        (self.repo / "scripts" / "dead_code_ratchet.py").write_bytes(SCRIPT.read_bytes())
        # every ratchet loads this sibling to find its baseline in .ratchets/
        (self.repo / "scripts" / "ratchet_baseline.py").write_bytes(SCRIPT.with_name("ratchet_baseline.py").read_bytes())
        self.module = self.repo / "tool.py"
        self.module.write_text(self.CLEAN, encoding="utf-8")
        (self.repo / ".fleet.toml").write_text("[dead_code_ratchet]\nenabled = true\n", encoding="utf-8")
        self._git("init", "-q")
        self._git("add", "-A")
        self._ratchet("--init")

    def _ratchet(self, *args: str) -> subprocess.CompletedProcess[str]:
        return self._sh(sys.executable, str(self.repo / "scripts" / "dead_code_ratchet.py"), *args)

    def test_a_tree_where_every_definition_is_called_passes(self) -> None:
        self.assertEqual(self._ratchet().returncode, 0)

    def test_an_uncalled_function_fails_by_name_and_removing_it_passes(self) -> None:
        self.module.write_text(self.DEAD, encoding="utf-8")
        proc = self._ratchet()
        self.assertEqual(proc.returncode, 1)
        self.assertIn("never_called", proc.stdout + proc.stderr)
        self.module.write_text(self.CLEAN, encoding="utf-8")
        self.assertEqual(self._ratchet().returncode, 0)

    def test_a_file_that_does_not_parse_is_not_confirmed_not_a_pass(self) -> None:
        self.module.write_text(self.CLEAN + "def broken(:\n", encoding="utf-8")
        self.assertEqual(self._ratchet().returncode, 3)


if __name__ == "__main__":
    unittest.main()

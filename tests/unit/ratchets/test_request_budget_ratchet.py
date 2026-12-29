"""The vendored request budget ratchet turns red on a seeded violation.

The real script on a throwaway git repo: no network, never the real database or config.

Run: & .\\.venv\\Scripts\\python.exe -m unittest tests.unit.ratchets.test_request_budget_ratchet -v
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

from tests.unit.ratchets.test_structure_ratchet import GrowthTurnsTheGateRedTests  # noqa: E402

_RATCHETS = __import__("pathlib").Path(fleet_ratchets.__path__[0])

SCRIPT = _RATCHETS / "request_budget_ratchet.py"


class SeededPollTurnsTheGateRedTests(unittest.TestCase):
    """The real vendored script on a throwaway git repo that starts with no hits."""

    CLEAN = "export const x = 1;\n"
    POLL = "setInterval(() => fetch('/api/x'), 500);\n"

    # the sibling stage's throwaway-repo helpers, shared rather than copied
    _sh = GrowthTurnsTheGateRedTests._sh
    _git = GrowthTurnsTheGateRedTests._git

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name)
        (self.repo / "scripts").mkdir()
        for name in ("request_budget_ratchet.py", "request_budget_scan.py", "ratchet_baseline.py"):
            (self.repo / "scripts" / name).write_bytes((_RATCHETS / name).read_bytes())
        (self.repo / "site").mkdir()
        self.page = self.repo / "site" / "page.js"
        self.page.write_text(self.CLEAN, encoding="utf-8")
        (self.repo / ".fleet.toml").write_text(
            '[request_budget_ratchet]\nenabled = true\nbrowser_paths = ["site/**"]\nserver_paths = ["scripts/**"]\n',
            encoding="utf-8",
        )
        self._git("init", "-q")
        self._git("add", "-A")
        self._ratchet("--init")

    def _ratchet(self, *args: str) -> subprocess.CompletedProcess[str]:
        return self._sh(sys.executable, str(self.repo / "scripts" / "request_budget_ratchet.py"), *args)

    def test_a_tree_with_no_new_hit_passes(self) -> None:
        self.assertEqual(self._ratchet().returncode, 0)

    def test_a_new_fixed_rate_poll_fails_by_name_and_reverting_passes(self) -> None:
        self.page.write_text(self.POLL, encoding="utf-8")
        proc = self._ratchet()
        self.assertEqual(proc.returncode, 1)
        self.assertIn("fixed-rate-poll", proc.stdout + proc.stderr)
        self.page.write_text(self.CLEAN, encoding="utf-8")
        self.assertEqual(self._ratchet().returncode, 0)


if __name__ == "__main__":
    unittest.main()

"""The vendored usage track ratchet turns red on a seeded violation.

The real script on a throwaway git repo: no network, never the real database or config.

Run: & .\\.venv\\Scripts\\python.exe -m unittest tests.unit.ratchets.test_usage_track_ratchet -v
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

SCRIPT = _RATCHETS / "usage_track_ratchet.py"


class SeededViolationTurnsTheGateRedTests(unittest.TestCase):
    """The real vendored script, on a throwaway git repo that starts clean and wired."""

    PAGE = (
        '<!doctype html><button data-track="go">Go</button>\n'
        '<script type="module">import { initUsageLog } from "./usage-log.js"; initUsageLog();</script>\n'
    )
    VIOLATIONS = {
        "untracked-control": PAGE + "<button>Stop</button>\n",
        "untracked-sheet": PAGE + '<dialog id="d"></dialog>\n',
        "dynamic-id": PAGE + '<script>box.dataset.track = "id-" + n;</script>\n',
    }

    # the sibling stage's throwaway-repo helpers, shared rather than copied
    _sh = sibling.GrowthTurnsTheGateRedTests._sh
    _git = sibling.GrowthTurnsTheGateRedTests._git

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name)
        (self.repo / "scripts").mkdir()
        for name in ("usage_track_ratchet.py", "usage_track_scan.py", "ratchet_baseline.py"):
            (self.repo / "scripts" / name).write_bytes((_RATCHETS / name).read_bytes())
        (self.repo / "site").mkdir()
        self.page = self.repo / "site" / "index.html"
        self.page.write_text(self.PAGE, encoding="utf-8")
        self.mount = self.repo / "mount.py"
        self.mount.write_text("app.include_router(usage_router(db))\n", encoding="utf-8")
        (self.repo / ".fleet.toml").write_text(
            '[vendored]\nusage-log = { src = "x", dest = "site/_vendored/data/usage-log" }\n'
            'usage_log = { src = "x", dest = "src/usage_log.py" }\n'
            'usage_track_ratchet = { src = "x", dest = "scripts/usage_track_ratchet.py" }\n'
            'usage_track_scan = { src = "x", dest = "scripts/usage_track_scan.py" }\n'
            '[usage_track_ratchet]\nenabled = true\npaths = ["site/**"]\n'
            'rules = ["untracked-control", "untracked-sheet", "dynamic-id", "usage-log-wired"]\n',
            encoding="utf-8",
        )
        self._git("init", "-q")
        self._git("add", "-A")
        self._ratchet("--init")

    def _ratchet(self, *args: str) -> subprocess.CompletedProcess[str]:
        return self._sh(sys.executable, str(self.repo / "scripts" / "usage_track_ratchet.py"), *args)

    def test_a_clean_wired_tree_passes(self) -> None:
        self.assertEqual(self._ratchet().returncode, 0)

    def test_each_markup_rule_fails_by_name_and_reverting_passes(self) -> None:
        for rule, source in self.VIOLATIONS.items():
            with self.subTest(rule=rule):
                self.page.write_text(source, encoding="utf-8")
                proc = self._ratchet()
                self.assertEqual(proc.returncode, 1)
                self.assertIn(f"[{rule}]", proc.stdout + proc.stderr)
                self.page.write_text(self.PAGE, encoding="utf-8")
                self.assertEqual(self._ratchet().returncode, 0)

    def test_an_unmounted_log_fails_as_not_wired_and_mounting_it_passes(self) -> None:
        self.mount.write_text("pass\n", encoding="utf-8")
        proc = self._ratchet()
        self.assertEqual(proc.returncode, 1)
        self.assertIn("usage-log-wired", proc.stdout + proc.stderr)
        self.mount.write_text("app.include_router(usage_router(db))\n", encoding="utf-8")
        self.assertEqual(self._ratchet().returncode, 0)


if __name__ == "__main__":
    unittest.main()

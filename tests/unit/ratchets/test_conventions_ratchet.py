"""The vendored conventions ratchet turns red on a seeded violation.

The real script on a throwaway git repo: no network, never the real database or config.

Run: & .\\.venv\\Scripts\\python.exe -m unittest tests.unit.ratchets.test_conventions_ratchet -v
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

SCRIPT = _RATCHETS / "conventions_ratchet.py"


class SeededViolationTurnsTheGateRedTests(unittest.TestCase):
    """The real vendored script, on a throwaway git repo that starts clean."""

    CLEAN = "import logging\n\nlog = logging.getLogger(__name__)\n\n\ndef work() -> None:\n    log.info('ok')\n"
    VIOLATIONS = {
        "no-window": CLEAN + "\n\ndef spawn() -> None:\n    import subprocess\n\n    subprocess.run(['echo', 'x'], check=False)\n",
        "logging-not-print": CLEAN + "\n\ndef shout() -> None:\n    print('diagnostic')\n",
        "no-drive-path": CLEAN + "\nDATA = 'E:/data/out'\n",
        "subprocess-timeout": CLEAN
        + "\n\ndef spawn() -> None:\n    import subprocess\n\n"
        + "    subprocess.run(['echo', 'x'], check=False, creationflags=0)\n",
    }

    # the sibling stage's throwaway-repo helpers, shared rather than copied
    _sh = sibling.GrowthTurnsTheGateRedTests._sh
    _git = sibling.GrowthTurnsTheGateRedTests._git

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name)
        (self.repo / "scripts").mkdir()
        (self.repo / "scripts" / "conventions_ratchet.py").write_bytes(SCRIPT.read_bytes())
        # every ratchet loads this sibling to find its baseline in .ratchets/
        (self.repo / "scripts" / "ratchet_baseline.py").write_bytes(SCRIPT.with_name("ratchet_baseline.py").read_bytes())
        # the ratchet loads its sibling modules from beside itself
        for sibling_name in ("conventions_readers.py", "conventions_state.py"):
            sibling = SCRIPT.with_name(sibling_name)
            (self.repo / "scripts" / sibling.name).write_bytes(sibling.read_bytes())
        (self.repo / "lib").mkdir()
        self.module = self.repo / "lib" / "tool.py"
        self.module.write_text(self.CLEAN, encoding="utf-8")
        (self.repo / ".fleet.toml").write_text(
            '[conventions_ratchet]\nenabled = true\nrules = ["no-window", "logging-not-print", "no-drive-path", "subprocess-timeout"]\n'
            'print_paths = ["lib/"]\n',
            encoding="utf-8",
        )
        self._git("init", "-q")
        self._git("add", "-A")
        self._ratchet("--init")

    def _ratchet(self, *args: str) -> subprocess.CompletedProcess[str]:
        return self._sh(sys.executable, str(self.repo / "scripts" / "conventions_ratchet.py"), *args)

    def test_a_clean_tree_passes(self) -> None:
        self.assertEqual(self._ratchet().returncode, 0)

    def test_each_enabled_rule_fails_by_name_and_reverting_passes(self) -> None:
        for rule, source in self.VIOLATIONS.items():
            with self.subTest(rule=rule):
                self.module.write_text(source, encoding="utf-8")
                proc = self._ratchet()
                self.assertEqual(proc.returncode, 1)
                self.assertIn(f"[{rule}]", proc.stdout + proc.stderr)
                self.module.write_text(self.CLEAN, encoding="utf-8")
                self.assertEqual(self._ratchet().returncode, 0)

    def test_a_file_that_does_not_parse_is_not_confirmed_not_a_pass(self) -> None:
        self.module.write_text(self.CLEAN + "def broken(:\n", encoding="utf-8")
        self.assertEqual(self._ratchet().returncode, 3)


if __name__ == "__main__":
    unittest.main()

"""The vendored instruction ratchet turns red on a seeded violation.

The real script on a throwaway git repo: no network, never the real database or config.

Run: & .\\.venv\\Scripts\\python.exe -m unittest tests.unit.ratchets.test_instruction_ratchet -v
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

SCRIPT = _RATCHETS / "instruction_ratchet.py"


class RuleHitTurnsTheGateRedTests(unittest.TestCase):
    """The real vendored script, on a throwaway git repo with a clean ``CLAUDE.md``."""

    CLEAN = "# Rules\n\n- Keep functions short.\n"
    HIT = CLEAN + "- Always double-check your work.\n"

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name)
        (self.repo / "scripts").mkdir()
        for name in ("instruction_ratchet", "instruction_frontmatter", "instruction_repeats", "ratchet_baseline"):
            (self.repo / "scripts" / f"{name}.py").write_bytes(SCRIPT.with_name(f"{name}.py").read_bytes())
        self.claude_md = self.repo / "CLAUDE.md"
        self.claude_md.write_text(self.CLEAN, encoding="utf-8")
        (self.repo / ".fleet.toml").write_text("[instruction_ratchet]\nenabled = true\n", encoding="utf-8")
        self._git("init", "-q")
        self._git("add", "-A")
        self._ratchet("--init")

    # the sibling stage's throwaway-repo helpers, shared rather than copied
    _sh = sibling.GrowthTurnsTheGateRedTests._sh
    _git = sibling.GrowthTurnsTheGateRedTests._git

    def _ratchet(self, *args: str) -> subprocess.CompletedProcess[str]:
        return self._sh(sys.executable, str(self.repo / "scripts" / "instruction_ratchet.py"), *args)

    def test_a_clean_instruction_file_passes(self) -> None:
        self.assertEqual(self._ratchet().returncode, 0)

    def test_a_rule_hit_added_to_claude_md_fails_by_name_and_reverting_passes(self) -> None:
        self.claude_md.write_text(self.HIT, encoding="utf-8")
        proc = self._ratchet()
        self.assertEqual(proc.returncode, 1)
        self.assertIn("CLAUDE.md", proc.stdout + proc.stderr)
        self.assertIn("R-03", proc.stdout + proc.stderr)
        self.claude_md.write_text(self.CLEAN, encoding="utf-8")
        self.assertEqual(self._ratchet().returncode, 0)

    def test_an_unclosed_fence_is_not_confirmed_not_a_pass(self) -> None:
        self.claude_md.write_text(self.CLEAN + "```\nnever closed\n", encoding="utf-8")
        self.assertEqual(self._ratchet().returncode, 3)


if __name__ == "__main__":
    unittest.main()

r"""No Python file in the tree uses a name it never defines or imports (ruff F821).

Such a name only raises when its line runs, so a browser driver no test
executes ships it. The static ratchet's rule set does not select F821; this
test holds it at zero, with no baseline.

Run: & .\.venv\Scripts\python.exe -m unittest discover tests -v
"""

from __future__ import annotations

import subprocess
import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]


class UndefinedNameTests(unittest.TestCase):
    def test_ruff_reports_no_undefined_name(self) -> None:
        # A missing ruff or a ruff error exits non-zero too: not checked is not clean.
        proc = subprocess.run(
            [sys.executable, "-m", "ruff", "check", "--select", "F821",
             "--output-format", "concise", "."],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        self.assertEqual(0, proc.returncode, f"\n{proc.stdout}{proc.stderr}")


if __name__ == "__main__":
    unittest.main()

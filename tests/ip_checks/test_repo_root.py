"""check_ip resolves the repository root, its ``.env`` and store, from its place under tools/."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))

from tools.check_ip import db  # noqa: E402


class RepoRootTests(unittest.TestCase):
    def test_the_db_module_points_at_the_repository_root(self) -> None:
        self.assertEqual(db.REPO_ROOT, REPO_ROOT)

    def test_schema_ships_beside_the_db_module(self) -> None:
        self.assertTrue(db.SCHEMA_PATH.is_file())


if __name__ == "__main__":
    unittest.main()

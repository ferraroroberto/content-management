"""The control panel has no sign-in, so its Streamlit server listens on loopback only."""

from __future__ import annotations

import tomllib
import unittest
from pathlib import Path

CONFIG = Path(__file__).resolve().parents[2] / ".streamlit" / "config.toml"


class LoopbackBindTest(unittest.TestCase):
    def test_the_panel_binds_to_loopback(self) -> None:
        config = tomllib.loads(CONFIG.read_text(encoding="utf-8"))
        self.assertEqual(config.get("server", {}).get("address"), "127.0.0.1")


if __name__ == "__main__":
    unittest.main()

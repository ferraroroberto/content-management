"""Every ratchet the gate runs stays enabled, and the README runs them through the shared runner.

The runner skips a table that is absent or not ``enabled = true`` without a line,
so dropping one, or narrowing a rule list, would turn a guard off unnoticed.

Run: & .\\.venv\\Scripts\\python.exe -m unittest tests.unit.ratchets.test_gate_stages -v
"""

from __future__ import annotations

import sys
import tomllib
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO_ROOT))

from fleet_ratchets.run_ratchets import enabled_stages  # noqa: E402

STAGES = [
    "static",
    "comment",
    "docs",
    "structure",
    "instruction",
    "doc_refs",
    "dead_code",
    "conventions",
    "runtime_write",
    "usage_track",
    "design_lint",
    "request_budget",
    "port_host",
    "clean_tree",
    "personal_data",
    "glossary",
    "start_here",
    "security",
]

RULES = {
    "conventions": [
        "no-window",
        "logging-not-print",
        "no-drive-path",
        "subprocess-timeout",
        "browser-per-iteration",
        "state-literal",
        "state-set-repeat",
        "state-write",
        "path-sep",
        "launcher-tmp-ignored",
        "hub-client-id",
    ],
    "usage_track": [
        "untracked-control",
        "untracked-sheet",
        "dynamic-id",
        "usage-log-wired",
    ],
}


class GateStagesTests(unittest.TestCase):
    def setUp(self) -> None:
        self.fleet = tomllib.loads((REPO_ROOT / ".fleet.toml").read_text(encoding="utf-8"))

    def test_every_ratchet_is_enabled(self) -> None:
        self.assertEqual(enabled_stages(REPO_ROOT), STAGES)

    def test_the_rule_lists_and_the_shape_are_unchanged(self) -> None:
        for name, rules in RULES.items():
            with self.subTest(ratchet=name):
                self.assertEqual(self.fleet[f"{name}_ratchet"]["rules"], rules)
        self.assertEqual(self.fleet["shape"], "pipeline-cli")

    def test_the_readme_gate_runs_the_runner_around_the_tests(self) -> None:
        readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
        commands = [line for line in readme.splitlines() if line.startswith("& ") and "-m fleet_ratchets.run_ratchets" in line]
        self.assertEqual(len(commands), 1, commands)
        self.assertIn("--tests", commands[0])
        self.assertIn("-m unittest discover tests", commands[0])


if __name__ == "__main__":
    unittest.main()

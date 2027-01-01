"""The ``.fleet.toml [e2e]`` table routes each path to its intended tier.

Run: & .\\.venv\\Scripts\\python.exe -m unittest tests.unit.ratchets.test_classify_e2e -v
"""

from __future__ import annotations

import ast
import sys
import unittest
from collections.abc import Iterator
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts"))

import classify_e2e  # noqa: E402

# One representative path per rule, in the table's order.
PER_RULE = (
    ("tests/e2e/__init__.py", "full"),
    ("tests/unit/core/test_atomic_write.py", "skip"),
    ("common/chrome_launch.py", "full"),
    ("tools/planning/twitter/twitter_session.py", "full"),
    ("tools/reporting/social_client/social_api_client.py", "skip"),
    ("tools/reporting/scrape_client/twitter.py", "full"),
    ("tools/newsletter/build_newsletter.py", "skip"),
    ("tools/check_ip/db.py", "skip"),
    ("README.md", "skip"),
    ("docs/architecture.mmd", "skip"),
    (".ratchets/static.json", "skip"),
)


def _module_files(name: str) -> Iterator[Path]:
    """The repo files that importing dotted *name* executes."""
    parts = name.split(".")
    for end in range(1, len(parts) + 1):
        base = ROOT.joinpath(*parts[:end])
        for candidate in (base.with_suffix(".py"), base / "__init__.py"):
            if candidate.is_file():
                yield candidate


def _imported_files(source: Path) -> Iterator[Path]:
    package = source.relative_to(ROOT).parent.parts
    for node in ast.walk(ast.parse(source.read_text(encoding="utf-8-sig"))):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield from _module_files(alias.name)
        elif isinstance(node, ast.ImportFrom):
            prefix = package[: len(package) - node.level + 1] if node.level else ()
            module = ".".join([*prefix, *filter(None, [node.module])])
            for alias in node.names:
                yield from _module_files(f"{module}.{alias.name}")


def _suite_import_closure() -> set[str]:
    pending = list((ROOT / "tests" / "e2e").rglob("*.py"))
    seen = set(pending)
    while pending:
        for found in _imported_files(pending.pop()):
            if found not in seen:
                seen.add(found)
                pending.append(found)
    return {path.relative_to(ROOT).as_posix() for path in seen}


class E2ERoutingTests(unittest.TestCase):
    def setUp(self) -> None:
        self.config = classify_e2e.load_config(ROOT / ".fleet.toml")

    def _tier(self, *paths: str) -> str:
        return classify_e2e.classify(list(paths), self.config).tier

    def test_the_table_is_usable(self) -> None:
        self.assertEqual(self.config.source, "declared")

    def test_one_path_per_rule(self) -> None:
        self.assertEqual(len(PER_RULE), len(self.config.rules))
        for rule, (path, tier) in zip(self.config.rules, PER_RULE):
            with self.subTest(path=path):
                first = next(r for r in self.config.rules if r.matches(path, path.rsplit(".", 1)[-1]))
                self.assertIs(first, rule)
                self.assertEqual(self._tier(path), tier)

    def test_doubt_runs_the_whole_suite(self) -> None:
        self.assertEqual(self._tier("tools/app/app.py"), "full")
        self.assertEqual(self._tier("README.md", "requirements.txt"), "full")
        self.assertEqual(self._tier(), "full")

    def test_nothing_the_suite_imports_is_routed_below_full(self) -> None:
        closure = _suite_import_closure()
        self.assertIn("tools/reporting/scrape_client/twitter.py", closure)
        for path in sorted(closure):
            # The empty tests/ package marker follows the tests/ rule, and an edited
            # browser test module runs itself.
            if path == "tests/__init__.py" or Path(path).name.startswith("test_"):
                continue
            with self.subTest(path=path):
                self.assertEqual(self._tier(path), "full")


if __name__ == "__main__":
    unittest.main()

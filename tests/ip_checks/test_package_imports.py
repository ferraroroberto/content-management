"""``tools.check_ip`` runs as ``python -m``, so no module edits the import path.

A ``sys.path`` insert here is dead weight that forces ``noqa: E402`` on the
imports after it and so hides a real import-order problem.
"""

from __future__ import annotations

import ast
import unittest
from pathlib import Path

PACKAGE = Path(__file__).resolve().parents[2] / "tools" / "check_ip"


def _touches_sys_path(tree: ast.AST) -> list[int]:
    """Line numbers of every ``sys.path`` reference."""
    return [
        node.lineno for node in ast.walk(tree)
        if isinstance(node, ast.Attribute) and node.attr == "path"
        and isinstance(node.value, ast.Name) and node.value.id == "sys"
    ]


class PackageImportTests(unittest.TestCase):
    def test_no_module_edits_the_import_path_or_silences_import_order(self) -> None:
        modules = sorted(PACKAGE.rglob("*.py"))
        self.assertIn(PACKAGE / "db.py", modules, "the scan must see the package")
        hits = []
        for module in modules:
            source = module.read_text(encoding="utf-8")
            hits += [f"{module.name}:{line} sys.path" for line in _touches_sys_path(ast.parse(source))]
            hits += [f"{module.name}:{number} noqa E402"
                     for number, text in enumerate(source.splitlines(), 1) if "E402" in text]

        self.assertEqual(hits, [])


if __name__ == "__main__":
    unittest.main()

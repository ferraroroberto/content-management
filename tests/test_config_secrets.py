"""Secrets stay in ``.env``: ``config.json`` names them as ``${VAR}``.

Covers the loader's filling of those references and the shape of the two example
files a fresh clone starts from. Synthetic values in a temp folder; the real
``config.json`` and ``.env`` are never read.

Run: & .\\.venv\\Scripts\\python.exe -m unittest discover tests -v
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import fleet_helpers

from config import loader
from tools.reporting.notion._client import load_project_config

REPO_ROOT = Path(__file__).resolve().parents[1]
SECRET_KEYS = {"api_key", "api_token", "key", "service_role_key", "anon_key",
               "serpapi_key", "imgur_client_id", "imgur_access_token"}
REFERENCE_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")
# How this repo's code names a variable it reads: the literal in the call, or a ``*_ENV`` constant.
ENV_READ_RES = (
    re.compile(r"""(?:environ\.get\(|environ\[|getenv\(|\b_env\()\s*f?["']([A-Za-z_]+\{?)"""),
    re.compile(r"""\b_secret\([^)]*["']([A-Z_]+)["']\)"""),
    re.compile(r"""^[A-Z_]+_ENV(?:, [A-Z_]+_ENV)? = "([A-Z_]+)"(?:, "([A-Z_]+)")?""", re.MULTILINE),
)
OS_VARIABLES = {"SystemRoot", "XDG_CONFIG_HOME", "XDG_DATA_HOME"}  # set by the system, never by the owner


def env_example() -> dict[str, str]:
    lines = (REPO_ROOT / ".env.example").read_text(encoding="utf-8").splitlines()
    return dict(line.split("=", 1) for line in lines if "=" in line and not line.startswith("#"))


def tracked_code() -> list[Path]:
    """The repo's own Python outside ``tests/``, never a virtual environment or a worktree."""
    folders = [REPO_ROOT / name for name in ("common", "config", "src", "tools")]
    return [*REPO_ROOT.glob("*.py"), *(path for folder in folders for path in folder.rglob("*.py"))]


def imported_helpers() -> list[Path]:
    """The shared helpers this repo imports, and those they import, as the pinned fleet-helpers package serves them."""
    root = Path(fleet_helpers.MODULES)
    parts = {path.stem: [path] if path.is_file() else sorted(path.rglob("*.py")) for path in root.iterdir()}
    todo, found = tracked_code(), {}
    while todo:
        lines = [line for line in todo.pop().read_text(encoding="utf-8").splitlines() if "import " in line]
        for name in parts.keys() - found.keys():
            if any(re.search(rf"\b{name}\b", line) and re.search(r"\bsrc\b|from \.", line) for line in lines):
                found[name] = parts[name]
                todo += parts[name]
    return [path for paths in found.values() for path in paths]


class ReadConfigTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.config = Path(tmp.name) / "config.json"
        env_file = Path(tmp.name) / ".env"
        env_file.write_text("SYN_FILE=from-file\nSYN_BOTH=from-file\n", encoding="utf-8")
        for patcher in (
            mock.patch.object(loader, "ENV_PATH", env_file),
            mock.patch.dict(os.environ, {"SYN_BOTH": "from-environment"}),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def write(self, data: dict) -> Path:
        self.config.write_text(json.dumps(data), encoding="utf-8")
        return self.config

    def test_references_are_filled_at_any_depth_and_the_environment_wins(self) -> None:
        path = self.write({"a": {"api_key": "${SYN_FILE}"}, "b": [{"key": "${SYN_BOTH}"}]})

        self.assertEqual(loader.read_config(path),
                         {"a": {"api_key": "from-file"}, "b": [{"key": "from-environment"}]})
        self.assertNotIn("SYN_FILE", os.environ, "reading the config must not change the environment")

    def test_literal_values_are_left_alone(self) -> None:
        data = {"api_key": "literal", "text": "cost ${SYN_FILE} each", "n": 3, "off": None}

        self.assertEqual(loader.read_config(self.write(data)), data)

    def test_an_unset_variable_is_empty_and_named(self) -> None:
        with self.assertLogs(loader.logger, level="WARNING") as logs:
            result = loader.read_config(self.write({"api_token": "${SYN_UNSET}"}))

        self.assertEqual(result, {"api_token": ""})
        self.assertIn("SYN_UNSET", logs.output[0])

    def test_an_explicit_config_path_is_filled_too(self) -> None:
        path = self.write({"notion": {"api_token": "${SYN_FILE}"}})

        self.assertEqual(load_project_config(str(path))["notion"]["api_token"], "from-file")


class ExampleFilesTests(unittest.TestCase):
    def setUp(self) -> None:
        self.raw = (REPO_ROOT / "config" / "config_example.json").read_text(encoding="utf-8")

    def test_no_secret_slot_in_the_example_holds_a_literal(self) -> None:
        literal: list[str] = []

        def walk(node: object, where: str) -> None:
            items = node.items() if isinstance(node, dict) else enumerate(node) if isinstance(node, list) else ()
            for key, value in items:
                if key in SECRET_KEYS and not REFERENCE_RE.fullmatch(str(value)):
                    literal.append(f"{where}.{key}")
                walk(value, f"{where}.{key}")

        walk(json.loads(self.raw), "config")
        self.assertEqual(literal, [])

    def test_every_referenced_variable_is_in_the_env_example(self) -> None:
        referenced = set(REFERENCE_RE.findall(self.raw))

        self.assertIn("NOTION_API_TOKEN", referenced)
        self.assertEqual(sorted(referenced - set(env_example())), [])

    def test_every_variable_the_code_reads_is_in_the_env_example(self) -> None:
        read: set[str] = set()
        for path in [*tracked_code(), *imported_helpers()]:
            source = path.read_text(encoding="utf-8")
            for pattern in ENV_READ_RES:
                for groups in pattern.findall(source):
                    read.update(name for name in (groups if isinstance(groups, tuple) else (groups,)) if name)

        self.assertLessEqual({"SERPAPI_KEY", "RECORDER_TURN_USERNAME", "FLEET_ROOT", "db_user{"}, read)
        listed = env_example()
        # An f-string read (``db_user{suffix}``) needs a listed name that starts with its fixed part.
        missing = [name for name in read - OS_VARIABLES
                   if name not in listed and not (name.endswith("{") and any(k.startswith(name[:-1]) for k in listed))]
        self.assertEqual(sorted(missing), [])

    def test_the_env_example_holds_no_value_and_explains_every_name(self) -> None:
        lines = (REPO_ROOT / ".env.example").read_text(encoding="utf-8").splitlines()

        self.assertEqual([name for name, value in env_example().items() if value], [])
        self.assertEqual([line for before, line in zip(lines, lines[1:])
                          if "=" in line and not line.startswith("#") and not before.startswith("# ")], [])


if __name__ == "__main__":
    unittest.main()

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

from config import loader
from tools.reporting.notion._client import load_project_config

REPO_ROOT = Path(__file__).resolve().parents[1]
SECRET_KEYS = {"api_key", "api_token", "key", "service_role_key", "anon_key",
               "serpapi_key", "imgur_client_id", "imgur_access_token"}
REFERENCE_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")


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
        listed = (REPO_ROOT / "config" / ".env_example").read_text(encoding="utf-8").splitlines()
        names = {line.split("=", 1)[0] for line in listed if "=" in line and not line.startswith("#")}
        referenced = set(REFERENCE_RE.findall(self.raw))

        self.assertIn("NOTION_API_TOKEN", referenced)
        self.assertEqual(sorted(referenced - names), [])


if __name__ == "__main__":
    unittest.main()

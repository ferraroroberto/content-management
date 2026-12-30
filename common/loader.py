"""Single-source config.json loader.

Every module that needs the project config reads it through here instead of
re-implementing its own open/parse helper. ``load_full_config`` is cached so
the file is read once per process; ``load_block`` resolves a named top-level
block and fails loud when it's missing.

A string value that is wholly ``${VAR}`` is a secret kept out of the file: it is
replaced by ``VAR`` from the environment, else from the repo-root ``.env``. An
unset variable becomes ``""``, so the reader's own missing-value check fires, and
is named in a warning.

Both raise on a missing or corrupt ``config.json`` rather than returning
``None`` — config is mandatory, so a clear exception beats a silent skip.
This matches the contracts already used by ``tools/reporting/scrape_client/base.py``
and ``tools/planning/_session_base.py``.
"""

import json
import logging
import os
import re
from functools import lru_cache
from pathlib import Path
from typing import Any, Mapping, Optional, Union

from dotenv import dotenv_values

CONFIG_PATH = Path(__file__).parent.parent / "config" / "config.json"
ENV_PATH = Path(__file__).parent.parent / ".env"
_PLACEHOLDER_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")

logger = logging.getLogger("common.loader")


def _expand(value: Any, dotenv: Mapping[str, Optional[str]], unset: set[str]) -> Any:
    """Replace every whole-``${VAR}`` string under ``value``, noting the unset names."""
    if isinstance(value, dict):
        return {key: _expand(item, dotenv, unset) for key, item in value.items()}
    if isinstance(value, list):
        return [_expand(item, dotenv, unset) for item in value]
    match = _PLACEHOLDER_RE.fullmatch(value) if isinstance(value, str) else None
    if not match:
        return value
    name = match.group(1)
    resolved = os.environ.get(name) or dotenv.get(name) or ""
    if not resolved:
        unset.add(name)
    return resolved


def read_config(path: Union[str, Path]) -> dict:
    """Read one config JSON file with its ``${VAR}`` secrets filled in."""
    with open(path, "r", encoding="utf-8") as fp:
        config = json.load(fp)
    unset: set[str] = set()
    config = _expand(config, dotenv_values(ENV_PATH), unset)
    if unset:
        logger.warning(
            "⚠️ %s names unset variable(s): %s — set them in the repo-root .env",
            Path(path).name, ", ".join(sorted(unset)),
        )
    return config


@lru_cache(maxsize=1)
def load_full_config() -> dict:
    """Load and return the full ``config.json`` as a dict (cached per process)."""
    return read_config(CONFIG_PATH)


def load_block(name: str) -> dict:
    """Return a named top-level block from ``config.json``.

    Raises ``RuntimeError`` if the block is missing or empty.
    """
    block = load_full_config().get(name)
    if not block:
        raise RuntimeError(f"Missing '{name}' block in config.json")
    return block

"""Rows of the local data service, through the client module it ships.

``fleet_database_client`` is installed into this repo's ``.venv`` from a checkout
of the service. The address and the token are FLEET_DATABASE_URL and
FLEET_DATABASE_TOKEN, from the environment or the repo-root ``.env``. A table
answers to the id of the hosted database it was imported from and has the same
property names; a row is ``{"id", "created_at", "edited_at", "values": {name: value}}``.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from typing import Any, TypeVar

from dotenv import dotenv_values

from common.loader import ENV_PATH

T = TypeVar("T")


class TableNotAvailable(RuntimeError):
    """The service gave no answer, or this computer is not set up to ask it."""


def ask(read: Callable[[Any], T]) -> T:
    """What ``read`` gets from an open connection, or ``TableNotAvailable`` with the reason."""
    try:
        from fleet_database_client import (  # noqa: PLC0415
            FleetDatabase,
            FleetDatabaseError,
            FleetDatabaseUnreachable,
        )
    except ImportError as exc:
        raise TableNotAvailable("fleet_database_client is not installed in this .venv") from exc
    dotenv = dotenv_values(ENV_PATH)
    url, token = (os.environ.get(name) or dotenv.get(name) for name in ("FLEET_DATABASE_URL", "FLEET_DATABASE_TOKEN"))
    try:
        with FleetDatabase(url, token) as database:
            return read(database)
    except (FleetDatabaseError, FleetDatabaseUnreachable, ValueError) as exc:
        raise TableNotAvailable(str(exc)) from exc

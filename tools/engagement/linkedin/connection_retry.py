"""Bounded retry for the scrape's remote calls when the connection itself fails.

A short DNS blip raises ``httpx.ConnectError`` before any HTTP response exists,
so nothing the server said can be misread: only errors raised while *opening*
the connection are retried here. An HTTP 4xx/5xx response, a timeout after the
request was sent and every other exception propagate on the first attempt.
"""

from __future__ import annotations

import logging
import socket
import time
from typing import Callable, Optional, TypeVar

import httpx

logger = logging.getLogger("engagement.linkedin.scrape")

T = TypeVar("T")

# Three attempts, so two waits sit between them; a longer blip is a real outage
# the next scheduled run should pick up.
BACKOFF_SECONDS: tuple[float, ...] = (5.0, 15.0)

_NAME_RESOLUTION_MARKERS = (
    "getaddrinfo", "name or service not known", "temporary failure in name resolution",
    "nodename nor servname", "name resolution",
)


class ConnectionRetryExhausted(RuntimeError):
    """Every attempt failed to open a connection; the message names the cause."""


def _is_transient(err: BaseException) -> bool:
    return isinstance(err, (httpx.ConnectError, httpx.ConnectTimeout))


def _is_name_resolution(err: BaseException) -> bool:
    """True when the error chain holds a DNS failure (``gaierror`` or its message)."""
    seen: Optional[BaseException] = err
    while seen is not None:
        if isinstance(seen, socket.gaierror):
            return True
        if any(marker in str(seen).lower() for marker in _NAME_RESOLUTION_MARKERS):
            return True
        seen = seen.__cause__ or seen.__context__
    return False


def call_with_connection_retry(
    fn: Callable[[], T],
    *,
    label: str,
    backoff: tuple[float, ...] = BACKOFF_SECONDS,
    sleep: Optional[Callable[[float], None]] = None,
) -> T:
    """Run ``fn``, retrying only a failure to open the connection.

    ``len(backoff) + 1`` attempts are made, waiting ``backoff[i]`` seconds after
    attempt ``i + 1``. ``fn`` must be safe to run again (a read or an upsert).
    Raises :class:`ConnectionRetryExhausted` once the budget is spent.
    """
    attempts = len(backoff) + 1
    for attempt in range(1, attempts + 1):
        try:
            return fn()
        except Exception as err:
            if not _is_transient(err):
                raise
            kind = "name resolution failed" if _is_name_resolution(err) else "connection failed"
            if attempt == attempts:
                raise ConnectionRetryExhausted(
                    f"{label}: {kind} after {attempts} attempts — {err}"
                ) from err
            wait = backoff[attempt - 1]
            logger.info(
                "ℹ️ %s: %s (attempt %d/%d) — retrying in %gs", label, kind, attempt, attempts, wait,
            )
            (sleep or time.sleep)(wait)
    raise AssertionError("unreachable")  # pragma: no cover — the loop returns or raises

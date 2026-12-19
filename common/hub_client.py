"""What every call from this repo to a local LLM hub shares: who is calling, and
whether the hub serves the model asked for.

A hub names the caller on its request and error rows only from ``X-Client-Id``,
and neither hub serves a fixed set of models, so both are settled here.
"""

from __future__ import annotations

import json
import logging
from functools import lru_cache

from src.safe_outbound import fetch

logger = logging.getLogger("common.hub_client")

APP_ID = "content-management"


class ModelNotServed(RuntimeError):
    """The hub's model list was read and the model is not on it."""


def hub_headers(feature: str) -> dict[str, str]:
    """The headers that name ``feature`` of this repo to the hub."""
    return {"X-Client-Id": f"{APP_ID}/{feature}"}


def listed_model_ids(base_url: str, *, feature: str, timeout: float = 10) -> list[str]:
    """The ids on the hub's ``GET /v1/models``, in the hub's order. Raises when the list cannot be read.

    The hub is a sibling service on this PC, so the fetch allows loopback and nothing else: a configured
    URL that names the LAN or a public host is refused rather than followed.
    """
    resp = fetch(f"{base_url.rstrip('/')}/v1/models", headers=hub_headers(feature), timeout=timeout,
                 allow_loopback=True)
    if resp.status >= 400:
        raise RuntimeError(f"the hub answered {resp.status} to its model list")
    ids = [str(m.get("id", "")) for m in json.loads(resp.body)["data"] if isinstance(m, dict)]
    if not ids:
        raise ValueError("the hub listed no models")
    return ids


@lru_cache(maxsize=None)
def _listed(base_url: str, model: str, feature: str) -> bool:
    # Cached per process so a skipped model is logged once, not once per item. A raise is not cached.
    served = model in listed_model_ids(base_url, feature=feature)
    if not served:
        logger.error("❌ %s: the hub at %s does not serve model %r, skipping", feature, base_url, model)
    return served


def require_served(base_url: str, model: str, *, feature: str) -> None:
    """Raise :class:`ModelNotServed` when the hub's list was read and ``model`` is not on it.

    A list that cannot be read proves nothing about the model: it is logged as not confirmed and the
    call goes ahead, so the call itself reports what is wrong with the hub.
    """
    try:
        served = _listed(base_url.rstrip("/"), model, feature)
    except Exception as exc:  # noqa: BLE001 — unknown, not fatal
        logger.warning("⚠️ %s: could not list the hub's models, %r is not confirmed (%s)",
                       feature, model, type(exc).__name__)
        return
    if not served:
        raise ModelNotServed(f"{feature}: the hub does not serve model {model!r}")

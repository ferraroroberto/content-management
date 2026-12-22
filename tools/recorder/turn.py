"""Short-lived credentials for the call's TURN relay, minted from Cloudflare Realtime.

The key id and API token stay on this machine (``.env``:
``CLOUDFLARE_TURN_KEY_ID`` / ``CLOUDFLARE_TURN_API_TOKEN``). The page only ever
receives the username and password Cloudflare mints from them, which expire.
"""

from __future__ import annotations

import http.client
import json
import logging
import ssl
import threading
import time
from typing import Optional
from urllib.parse import quote

from src import safe_outbound

logger = logging.getLogger("recorder.turn")

KEY_ID_ENV, API_TOKEN_ENV = "CLOUDFLARE_TURN_KEY_ID", "CLOUDFLARE_TURN_API_TOKEN"
MINT_URL = "https://rtc.live.cloudflare.com/v1/turn/keys/{key_id}/credentials/generate-ice-servers"
MINT_TIMEOUT_S = 5
# Cloudflare drops a relayed call soon after its credential expires, so the life is
# longer than any episode, and the page fetches a new one at half of it.
TTL_S = 6 * 3600
REFRESH_S = TTL_S // 2
RETRY_S = 60    # how soon the page asks again after a failed mint
_TLS = ssl.create_default_context()  # loads the CA store, too slow to repeat per mint
REUSE_S = 60    # a page whose signalling reconnects in a loop gets the same credential


class RelayUnavailable(Exception):
    """No credential could be minted; the message is safe to log and names the cause."""


def _has_relay(servers: object) -> bool:
    return isinstance(servers, list) and all(isinstance(s, dict) and s.get("urls") for s in servers) and any(
        s.get("username") and s.get("credential") for s in servers)


class CloudflareTurn:
    """Mints ICE server lists for the two sides of one episode's call."""

    def __init__(self, key_id: str, api_token: str) -> None:
        self._url = MINT_URL.format(key_id=quote(key_id, safe=""))
        self._token = api_token
        self._minted: dict[str, tuple[float, list[dict]]] = {}  # side -> (when, servers)
        self._lock = threading.Lock()

    def mint(self) -> list[dict]:
        """A fresh ``iceServers`` list (STUN and TURN), or :class:`RelayUnavailable`."""
        try:
            reply = safe_outbound.fetch(
                self._url, method="POST", body=json.dumps({"ttl": TTL_S}).encode(), timeout=MINT_TIMEOUT_S,
                headers={"Authorization": f"Bearer {self._token}", "Content-Type": "application/json"},
                max_redirects=0, tls_context=_TLS)
        except (safe_outbound.OutboundRefused, OSError, http.client.HTTPException, ValueError) as exc:
            # The class only: the message can quote the URL, which carries the key id, or the header.
            raise RelayUnavailable(f"Cloudflare could not be reached ({type(exc).__name__})") from None
        if reply.status in (401, 403, 404):
            raise RelayUnavailable(f"Cloudflare refused the TURN key (HTTP {reply.status}): "
                                   f"check {KEY_ID_ENV} and {API_TOKEN_ENV}")
        if reply.status not in (200, 201):
            raise RelayUnavailable(f"Cloudflare answered HTTP {reply.status}")
        try:
            servers = json.loads(reply.body)["iceServers"]
        except (ValueError, KeyError, TypeError):
            servers = None
        if not _has_relay(servers):
            raise RelayUnavailable("Cloudflare's answer held no relay credential")
        return servers

    def ice_for(self, side: str, fallback: list[dict]) -> dict:
        """The page's ``/ice`` answer for ``side``. When minting fails the call still
        gets ``fallback`` (STUN), marked ``unavailable`` so the page can say so."""
        with self._lock:
            when, servers = self._minted.get(side, (0.0, []))
            if not servers or time.monotonic() - when > REUSE_S:
                try:
                    servers = self.mint()
                except RelayUnavailable as exc:
                    logger.warning("⚠️ no relay for %s: %s", side, exc)
                    return {"iceServers": fallback, "relay": "unavailable", "refresh_s": RETRY_S}
                self._minted[side] = (time.monotonic(), servers)
                logger.info("ℹ️ relay ready for %s (%d h)", side, TTL_S // 3600)
        return {"iceServers": servers, "relay": "ready", "refresh_s": REFRESH_S}


def from_env(env: dict) -> Optional[CloudflareTurn]:
    """The minter when both values are set; ``None`` when neither is. Only one
    set is a mistake worth a warning, not a silent STUN-only call."""
    key_id, token = (env.get(KEY_ID_ENV) or "").strip(), (env.get(API_TOKEN_ENV) or "").strip()
    if key_id and token:
        return CloudflareTurn(key_id, token)
    if key_id or token:
        logger.warning("⚠️ %s is not set in .env, so the Cloudflare relay is off", API_TOKEN_ENV if key_id else KEY_ID_ENV)
    return None

"""The one door for fetching a URL that arrived in an email or a Notion row.

A newsletter link is untrusted: it can name this PC, the LAN or a cloud metadata address, directly
or through a redirect. Every such fetch goes through ``src.safe_outbound``, which re-checks the
address on every hop and connects to the address it checked. This module adds only the shared TLS
context (building one loads the CA store, too slow to repeat per link) and the exception set a
caller has to treat as "this URL could not be fetched".
"""

from __future__ import annotations

import http.client
import logging
import ssl
from collections.abc import Mapping

from src import safe_outbound
from src.safe_outbound import OutboundRefused, Response

logger = logging.getLogger("newsletter.outbound")

# A policy refusal and a transport failure are different conditions; callers branch on `OutboundRefused.reason`.
FETCH_ERRORS = (OutboundRefused, OSError, http.client.HTTPException, ValueError)

_TLS = ssl.create_default_context()


def fetch_untrusted(url: str, *, method: str = "GET", headers: Mapping[str, str] | None = None,
                    timeout: float, max_redirects: int, max_body: int) -> Response:
    """Fetch `url` with every redirect hop checked; raises `FETCH_ERRORS` members on any failure."""
    try:
        return safe_outbound.fetch(url, method=method, headers=headers, timeout=timeout,
                                   max_redirects=max_redirects, max_body=max_body, tls_context=_TLS)
    except OutboundRefused as exc:
        logger.info("ℹ️ fetch refused (%s) for %s", exc.reason, url[:80])
        raise

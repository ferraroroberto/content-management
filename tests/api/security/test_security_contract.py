"""Remote-control security contract: this app's redirect, replay and ticket behaviour.

The checks live in fleet_ratchets.security_contract; the contract is docs/ratchets/safety/security-ratchet.md
("Safe remote control"). The redirect control drives the one outbound path that fetches a
configured URL, the hub model list. Replay and ticket carry a reasoned exemption below.
"""

from __future__ import annotations

import unittest

from fleet_ratchets.security_contract import assert_redirect_to_metadata_refused

from common.hub_client import listed_model_ids
from src.safe_outbound import OutboundRefused


class SecurityContractTests(unittest.TestCase):
    """A TestCase, not a bare function: the gate collects tests with unittest discovery."""

    def test_a_redirect_to_the_metadata_address_is_refused(self) -> None:
        # The hub URL is configuration, and listed_model_ids fetches it through safe_outbound with
        # loopback allowed: the test server's loopback first hop passes, the metadata hop must not.
        assert_redirect_to_metadata_refused(
            lambda url: listed_model_ids(url, feature="security-contract"), refused=OutboundRefused,
        )


# security-contract-exempt: replay: the app serves no webhook route and verifies no request signature; its inbound HTTP is the recorder's link-token routes and the control panel.
# security-contract-exempt: ticket: the recorder's one WebSocket (/ws/{token}) is authenticated by the per-side link token in its path, the same token every recorder route takes, reusable on purpose so a phone reconnects; the app mints no socket ticket.

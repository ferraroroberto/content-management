"""Playwright session manager for the Meta Business Suite content calendar.

Drives the Instagram + Facebook scheduling planner at
``https://business.facebook.com/latest/content_calendar``. Uses **real Chrome**
(channel="chrome") with a **dedicated, separate** user-data directory
configured under ``instagram.user_data_dir``. The user's regular Chrome
profile is never read or written by anything in this package.

Meta bounces an unauthenticated user to ``facebook.com/login.php`` or a
checkpoint page. Meta is also slower than the other platforms — the SPA fires
several XHRs before the calendar grid mounts — so this session keeps the base
class's longer default navigation timeout.

The persistent-context lifecycle, the ``_resolve_user_data_dir`` safety guard,
the failure-screenshot helper, the logger factory and ``LoginRequiredError``
all live in :mod:`planning._session_base`; this module only declares what is
specific to Meta.
"""

from __future__ import annotations

import logging
import sys
from pathlib import Path
from urllib.parse import urlsplit

sys.path.append(str(Path(__file__).parents[3]))
from tools.planning._session_base import (  # noqa: E402
    LoginRequiredError,
    PlatformSession,
    _resolve_user_data_dir,
    _user_data_dir_initialized,
    load_config_block,
    load_notion_token,
)
from tools.planning._session_base import configure_logger as _configure_logger  # noqa: E402

__all__ = [
    "InstagramSession",
    "LoginRequiredError",
    "configure_logger",
    "load_instagram_config",
    "load_clone_config",
    "load_notion_token",
    "_resolve_user_data_dir",
    "_user_data_dir_initialized",
]


def configure_logger(name: str = "instagram", debug: bool = False) -> logging.Logger:
    """Set up a logger using the project-wide pattern."""
    return _configure_logger(name, debug=debug)


def load_instagram_config() -> dict:
    """Load and return the `instagram` block from config.json."""
    return load_config_block("instagram")


def load_clone_config() -> dict:
    """Load and return the `clone_ig_to_others` block from config.json."""
    return load_config_block("clone_ig_to_others")


class InstagramSession(PlatformSession):
    """Persistent-context Meta (Instagram + Facebook) session — see :class:`PlatformSession`."""

    platform_name = "instagram"
    session_display = "Instagram (Meta planner)"
    default_timeout_ms = 45000
    login_markers = (
        "facebook.com/login",
        "/checkpoint",
        "/two_step_verification",
        "/recover/",
    )

    def raise_if_login_page(self) -> None:
        """Also treat an account security step as signed out.

        Meta serves a ``/challenge/…`` page to a session it holds until the owner
        completes a step by hand; it has no profile, grid or post date. Only the
        path counts: a normal page can carry "challenge" in its query.
        """
        if urlsplit(self.page.url or "").path.lower().startswith("/challenge/"):
            raise LoginRequiredError(
                f"{self._display} sign-in needed — the session is held at an account security "
                "step (/challenge/). Run `python -m tools.planning.instagram.bootstrap_session` "
                "and complete the step on instagram.com."
            )
        super().raise_if_login_page()

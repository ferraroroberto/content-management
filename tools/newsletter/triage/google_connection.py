"""Which Gmail token the triage reads with, and what Settings says about it.

The fleet shares one Google OAuth client and every app holds its own token
(vendored ``src/google_oauth``). Until the owner has run this app's consent the
shared-client token does not exist, so the earlier token at
``gmail_token_path`` keeps being read. That stand-in is never silent: the run
log and the Settings section both name it.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Optional

from src.google_connection_routes import GoogleConnection, connection_payload
from src.google_oauth import CONNECTED, EXPIRED, GMAIL_READONLY, MISSING, UNKNOWN

REPO_ROOT = Path(__file__).resolve().parents[3]
SHARED_TOKEN_DEFAULT = "auth/google/gmail_token.json"
EARLIER_TOKEN_DEFAULT = "auth/gmail/token.json"

# The words and notes of the fleet's Google connection settings row
# (`google-connection.js`), which a Streamlit page cannot load.
_STATE_WORDS = {
    CONNECTED: ("Connected", ""),
    MISSING: ("Missing", "No consent yet, or a permission this app needs was not granted."),
    EXPIRED: ("Expired", "Google refused the sign-in: it expired or was revoked."),
    UNKNOWN: ("Unknown", "The connection could not be checked, so it is not known whether it works."),
}
_NOT_KNOWN = "Not known"


@dataclass(frozen=True)
class TokenChoice:
    """The token to read with; ``earlier`` marks the stand-in for a missing shared-client one."""

    path: Path
    earlier: bool


@dataclass(frozen=True)
class ConnectionView:
    """One connection as a person reads it. ``command`` is empty when connected."""

    state: str
    word: str
    note: str
    account: str
    scopes: str
    last_used: str
    command: str


def shared_token_path(cfg: Dict[str, Any]) -> Path:
    # security-exempt: only the owner's hand-edited config.json sets this; a token outside the repo is allowed.
    return REPO_ROOT / cfg.get("gmail_shared_token_path", SHARED_TOKEN_DEFAULT)


def earlier_token_path(cfg: Dict[str, Any]) -> Path:
    # security-exempt: only the owner's hand-edited config.json sets this; a token outside the repo is allowed.
    return REPO_ROOT / cfg.get("gmail_token_path", EARLIER_TOKEN_DEFAULT)


def consent_command(cfg: Dict[str, Any]) -> str:
    """The one-line consent the owner runs from the repo folder."""
    token = str(cfg.get("gmail_shared_token_path", SHARED_TOKEN_DEFAULT)).replace("/", "\\")
    return rf".venv\Scripts\python.exe -m src.google_oauth --token {token} --scope gmail.readonly"


def _confirmed_absent(path: Path) -> bool:
    # A file that cannot be inspected is not proof of absence: it stays chosen,
    # so its failure surfaces instead of another token quietly taking over.
    try:
        path.stat()
    except FileNotFoundError:
        return True
    except OSError:
        return False
    return False


def choose_token(cfg: Dict[str, Any]) -> Optional[TokenChoice]:
    """The shared-client token, else the earlier one; ``None`` when there is neither.

    Only an absent shared-client token is stood in for. One that is there and
    broken is chosen and fails, so a lost consent is seen.
    """
    shared = shared_token_path(cfg)
    if not _confirmed_absent(shared):
        return TokenChoice(shared, earlier=False)
    earlier = earlier_token_path(cfg)
    if not _confirmed_absent(earlier):
        return TokenChoice(earlier, earlier=True)
    return None


def _view(payload: Dict[str, Any]) -> ConnectionView:
    state = payload["state"] if payload.get("state") in _STATE_WORDS else UNKNOWN
    word, note = _STATE_WORDS[state]
    last = payload.get("last_success")
    return ConnectionView(
        state=state,
        word=word,
        note=note,
        account=payload.get("account") or _NOT_KNOWN,
        scopes=", ".join(payload.get("scopes") or []) or _NOT_KNOWN,
        last_used=datetime.fromisoformat(last).astimezone().strftime("%Y-%m-%d %H:%M") if last else _NOT_KNOWN,
        command="" if state == CONNECTED else str(payload.get("consent_command") or ""),
    )


def _probe_view(token_path: Path, command: str, **probe: Any) -> ConnectionView:
    connection = GoogleConnection(
        id="gmail", label="Gmail", token_path=token_path, scopes=(GMAIL_READONLY,), consent_command=command
    )
    return _view(connection_payload(connection, **probe))


def connection_report(cfg: Dict[str, Any], **probe: Any) -> tuple[ConnectionView, Optional[ConnectionView]]:
    """``(shared-client connection, earlier token)``; the second only while it stands in.

    Each view costs one live read-only call to Google, so ask when Settings
    opens, never on a poll. ``probe`` goes to ``connection_status`` (fakes in a test).
    """
    command = consent_command(cfg)
    shared = _probe_view(shared_token_path(cfg), command, **probe)
    choice = choose_token(cfg)
    if choice is None or not choice.earlier:
        return shared, None
    return shared, _probe_view(choice.path, command, **probe)


def stand_in_note(earlier: ConnectionView) -> str:
    """What the earlier token means for the triage while the consent has not run."""
    lead = "This app's consent has not run, so newsletter triage reads with the earlier token, not the shared client."
    if earlier.state == CONNECTED:
        return f"{lead} Google answered with it just now."
    if earlier.state == UNKNOWN:
        return f"{lead} It could not be checked, so it is not known whether Gmail can be read."
    return f"{lead} That token is {earlier.word.lower()} too: Gmail cannot be read until the consent runs."

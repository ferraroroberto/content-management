"""Google connection of the newsletter triage: token choice, Settings, mailbox.

Every Google object is a fake: no network, no real client file or token, no
consent. Run: & .\\.venv\\Scripts\\python.exe -m unittest tests.unit.newsletter.test_triage_google_connection -v
"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from streamlit.testing.v1 import AppTest

from src.google_oauth import CONNECTED, EXPIRED, GMAIL_READONLY, MISSING, UNKNOWN
from tools.newsletter.triage import gmail as gm
from tools.newsletter.triage import google_connection as gc

_ADDRESS = "someone@example.com"
_SECRET = "fake-refresh-token-value"


def _write_token(path: Path, scopes: tuple[str, ...] = (GMAIL_READONLY,)) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"scopes": list(scopes), "refresh_token": _SECRET}), encoding="utf-8")


class _Credentials:
    valid = True
    refresh_token = _SECRET


class _Profile:
    """``service.users().getProfile(userId="me").execute()``."""

    def __init__(self, error: Exception | None) -> None:
        self._error = error

    def users(self) -> "_Profile":
        return self

    def getProfile(self, userId: str) -> "_Profile":  # noqa: N802, N803 - Google's names
        return self

    def execute(self) -> dict:
        if self._error is not None:
            raise self._error
        return {"emailAddress": _ADDRESS}


class _Unauthorized(Exception):
    class resp:  # noqa: N801 - the shape of a googleapiclient HttpError
        status = 401


def _probe(error: Exception | None = None) -> dict:
    return {
        "credential_loader": lambda data, scopes: _Credentials(),
        "request_factory": lambda: None,
        "service_builder": lambda api, version, credentials: _Profile(error),
    }


class _Tokens(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.shared = root / "google" / "gmail_token.json"
        self.earlier = root / "gmail" / "token.json"
        self.cfg = {"gmail_shared_token_path": str(self.shared), "gmail_token_path": str(self.earlier)}


class ChooseTokenTests(_Tokens):
    def test_shared_client_token_wins(self) -> None:
        _write_token(self.shared)
        _write_token(self.earlier)
        self.assertEqual(gc.choose_token(self.cfg), gc.TokenChoice(self.shared, earlier=False))

    def test_earlier_token_stands_in_while_the_shared_one_is_absent(self) -> None:
        _write_token(self.earlier)
        self.assertEqual(gc.choose_token(self.cfg), gc.TokenChoice(self.earlier, earlier=True))

    def test_broken_shared_token_is_not_stood_in_for(self) -> None:
        self.shared.parent.mkdir(parents=True)
        self.shared.write_text("not json", encoding="utf-8")
        _write_token(self.earlier)
        self.assertFalse(gc.choose_token(self.cfg).earlier)

    def test_uninspectable_shared_token_is_not_stood_in_for(self) -> None:
        _write_token(self.earlier)
        real_stat = Path.stat

        def _stat(path, *args, **kwargs):
            if path == self.shared:
                raise PermissionError("denied")
            return real_stat(path, *args, **kwargs)

        with mock.patch.object(Path, "stat", _stat):
            self.assertFalse(gc.choose_token(self.cfg).earlier)

    def test_no_token_at_all(self) -> None:
        self.assertIsNone(gc.choose_token(self.cfg))

    def test_default_paths_differ_and_the_command_names_the_shared_one(self) -> None:
        self.assertNotEqual(gc.shared_token_path({}), gc.earlier_token_path({}))
        self.assertEqual(
            gc.consent_command({}),
            r".venv\Scripts\python.exe -m src.google_oauth --token auth\google\gmail_token.json "
            "--scope gmail.readonly",
        )


class ConnectionReportTests(_Tokens):
    def test_missing_shared_token_reports_missing_and_the_stand_in(self) -> None:
        _write_token(self.earlier)
        shared, earlier = gc.connection_report(self.cfg, **_probe())
        self.assertEqual(shared.state, MISSING)
        self.assertEqual(shared.command, gc.consent_command(self.cfg))
        self.assertEqual(earlier.state, CONNECTED)
        self.assertIn("earlier token", gc.stand_in_note(earlier))
        self.assertNotIn(_ADDRESS, earlier.account)
        self.assertNotIn(_SECRET, f"{shared}{earlier}")

    def test_connected_shared_token_has_no_stand_in_and_no_command(self) -> None:
        _write_token(self.shared)
        _write_token(self.earlier)
        shared, earlier = gc.connection_report(self.cfg, **_probe())
        self.assertEqual((shared.state, shared.command, earlier), (CONNECTED, "", None))
        self.assertEqual(shared.scopes, "gmail.readonly")

    def test_refused_grant_is_expired(self) -> None:
        _write_token(self.shared)
        shared, _ = gc.connection_report(self.cfg, **_probe(_Unauthorized()))
        self.assertEqual(shared.state, EXPIRED)

    def test_failed_probe_is_unknown_never_connected(self) -> None:
        _write_token(self.earlier)
        _, earlier = gc.connection_report(self.cfg, **_probe(TimeoutError()))
        self.assertEqual(earlier.state, UNKNOWN)
        self.assertIn("not known", gc.stand_in_note(earlier))

    def test_refused_stand_in_says_gmail_cannot_be_read(self) -> None:
        _write_token(self.earlier)
        _, earlier = gc.connection_report(self.cfg, **_probe(_Unauthorized()))
        self.assertIn("cannot be read", gc.stand_in_note(earlier))

    def test_no_token_at_all_is_missing_without_a_stand_in(self) -> None:
        shared, earlier = gc.connection_report(self.cfg, **_probe())
        self.assertEqual((shared.state, earlier), (MISSING, None))


class BuildMailboxTests(_Tokens):
    def _build(self):
        with mock.patch.object(gm, "build_gmail_client", return_value=mock.Mock()) as build:
            gm.build_mailbox(self.cfg)
        return build

    def test_stand_in_is_used_and_logged(self) -> None:
        _write_token(self.earlier)
        with self.assertLogs(gm.logger, level="WARNING") as logs:
            build = self._build()
        build.assert_called_once_with(self.earlier)
        self.assertIn("-m src.google_oauth", logs.output[0])

    def test_shared_token_is_used_once_there(self) -> None:
        _write_token(self.shared)
        _write_token(self.earlier)
        self._build().assert_called_once_with(self.shared)

    def test_no_token_names_the_consent_command(self) -> None:
        with self.assertRaises(FileNotFoundError) as raised:
            gm.build_mailbox(self.cfg)
        self.assertIn(gc.consent_command(self.cfg), str(raised.exception))
        self.assertNotIn("copy", str(raised.exception).lower())


def _settings_script() -> None:
    from tools.app import tab_settings

    tab_settings.run()


class SettingsSectionTests(unittest.TestCase):
    def _run(self, report) -> AppTest:
        # A fresh checkout has no config.json: stub the triage block, and the tab's
        # data-structure section, which reads its own paths from it.
        with mock.patch.object(gm, "load_block", return_value={}), \
                mock.patch("tools.app.data_structure.render"), \
                mock.patch("tools.newsletter.triage.google_connection.connection_report", report):
            app = AppTest.from_function(_settings_script, default_timeout=30).run()
        self.assertEqual(list(app.exception), [])
        return app

    def test_missing_shows_the_command_and_the_stand_in(self) -> None:
        missing = gc.ConnectionView(MISSING, "Missing", "No consent yet.", "Not known", "Not known",
                                    "Not known", "the consent command")
        earlier = gc.ConnectionView(CONNECTED, "Connected", "", "s***@example.com", "gmail.readonly",
                                    "Not known", "")
        app = self._run(mock.Mock(return_value=(missing, earlier)))
        self.assertIn("Missing", app.warning[0].value)
        self.assertIn("Earlier token", app.warning[1].value)
        self.assertEqual(app.code[0].value, "the consent command")

    def test_unreadable_report_reads_unknown(self) -> None:
        app = self._run(mock.Mock(side_effect=OSError("config unreadable")))
        self.assertIn("Unknown", app.info[0].value)
        self.assertNotIn("Connected", " ".join(block.value for block in app.markdown))


if __name__ == "__main__":
    unittest.main()

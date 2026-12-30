r"""The panel restart refuses while a run is active, and stops nothing but the panel.

The refusal is proven against real processes: a stand-in ``tools.app.run_app`` started with this
venv, with a Python child like the ones the panel's runner starts. Stop and start are
replaced there, so no running panel can be touched.

Run: & .\.venv\Scripts\python.exe -m unittest discover tests -v
"""

from __future__ import annotations

import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest import mock

from common.no_window import NO_WINDOW
from tools.app import restart_panel as rp

ROOT = Path("C:/repo-a") if sys.platform == "win32" else Path("/repo")
VENV_PYTHON = str(ROOT / ".venv" / "Scripts" / "python.exe")
BASE_PYTHON = str(ROOT.parent / "Python" / "python.exe")

# Listens like the panel, starts one long-lived run, and says when both are up.
STAND_IN_PANEL = textwrap.dedent("""
    import socket, subprocess, sys
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen()
    run = subprocess.Popen(
        [sys.executable, "-c", "import sys; sys.stdin.read()", "tools/planning/planning_pipeline.py"],
        stdin=subprocess.PIPE, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    print(server.getsockname()[1], flush=True)
    sys.stdin.read()
    run.communicate()
""")


def _proc(pid: int, ppid: int, name: str, exe: str, cmdline: str) -> rp.Proc:
    return rp.Proc(pid=pid, ppid=ppid, name=name, exe=exe, cmdline=cmdline, created=pid)


CONSOLE = _proc(10, 1, "cmd.exe", "cmd.exe", f"cmd  /k {ROOT}\\launch_app.bat")
LAUNCHER = _proc(20, 10, "python.exe", VENV_PYTHON, '".\\.venv\\Scripts\\python.exe"  -m tools.app.run_app')
SERVER = _proc(30, 20, "python.exe", BASE_PYTHON, '".\\.venv\\Scripts\\python.exe"  -m tools.app.run_app')
BROWSER = _proc(40, 30, "chrome.exe", "chrome.exe", "chrome.exe http://localhost:8501")
# A shell whose command line merely mentions the script is not a panel.
SHELL = _proc(50, 1, "bash.exe", "bash.exe", 'bash -c "grep -m tools.app.run_app"')


@unittest.skipUnless(sys.platform == "win32", "the panel and its restart are Windows-only")
class RefusalAgainstRealProcessesTests(unittest.TestCase):
    def test_refuses_while_a_run_started_by_the_panel_is_alive(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            script = Path(folder) / "tools" / "app" / "run_app.py"
            script.parent.mkdir(parents=True)
            script.write_text(STAND_IN_PANEL, encoding="utf-8")
            panel = subprocess.Popen(
                [sys.executable, "-m", "tools.app.run_app"], cwd=folder, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                text=True, creationflags=NO_WINDOW,
            )
            try:
                port = int(panel.stdout.readline())
                kill, start = mock.Mock(), mock.Mock()
                # sys.executable is <checkout>/.venv/Scripts/python.exe.
                checkout = Path(sys.executable).parents[2]
                with self.assertLogs("app.restart_panel", level="ERROR") as logs:
                    code = rp.restart(port, root=checkout, kill=kill, start=start)
            finally:
                panel.communicate(timeout=30)
        self.assertEqual(code, rp.EXIT_REFUSED)
        message = "\n".join(logs.output)
        self.assertIn("still active", message)
        self.assertIn("tools/planning/planning_pipeline.py", message)
        kill.assert_not_called()
        start.assert_not_called()


@unittest.skipUnless(sys.platform == "win32", "process paths are Windows paths")
class RestartDecisionTests(unittest.TestCase):
    def _restart(self, *snapshots, **seams):
        feed = iter(snapshots)
        seams.setdefault("kill", mock.Mock())
        seams.setdefault("start", mock.Mock())
        seams.setdefault("verify", mock.Mock(return_value=0))
        code = rp.restart(8501, root=ROOT, snapshot=lambda port: next(feed),
                          fetch=lambda port: None, sleep=lambda s: None, **seams)
        return code, seams

    def test_idle_panel_is_stopped_alone_then_started_and_verified(self) -> None:
        running = rp.Snapshot((CONSOLE, LAUNCHER, SERVER, BROWSER, SHELL), frozenset({SERVER.pid}))
        code, seams = self._restart(running, rp.Snapshot((BROWSER, SHELL), frozenset()))
        self.assertEqual(code, 0)
        self.assertEqual(
            [call.args[0] for call in seams["kill"].call_args_list],
            [CONSOLE.pid, SERVER.pid, LAUNCHER.pid],
        )
        seams["start"].assert_called_once_with(ROOT, 8501)
        seams["verify"].assert_called_once()

    def test_port_held_by_something_else_is_refused(self) -> None:
        other = _proc(60, 1, "python.exe", BASE_PYTHON, "python -m streamlit run review_app.py")
        code, seams = self._restart(rp.Snapshot((other,), frozenset({other.pid})))
        self.assertEqual(code, rp.EXIT_REFUSED)
        seams["kill"].assert_not_called()
        seams["start"].assert_not_called()

    def test_unreadable_process_list_stops_nothing(self) -> None:
        code, seams = self._restart(None)
        self.assertEqual(code, rp.restart_check.EXIT_NOT_CONFIRMED)
        seams["kill"].assert_not_called()
        seams["start"].assert_not_called()

    def test_a_panel_that_will_not_stop_is_not_started_twice(self) -> None:
        running = rp.Snapshot((LAUNCHER, SERVER), frozenset({SERVER.pid}))
        code, seams = self._restart(*[running] * 20)
        self.assertEqual(code, rp.restart_check.EXIT_FAILED)
        seams["start"].assert_not_called()


if __name__ == "__main__":
    unittest.main()

r"""Restart this checkout's control panel, and prove the new one serves ``HEAD``.

    & .\.venv\Scripts\python.exe -m tools.app.restart_panel

The panel is the process running ``tools.app.run_app`` with this checkout's venv. Only it, its venv
launcher and the ``launch_app.bat`` console hosting it are stopped, each by pid and never as a
tree, so a browser or Chrome window the panel opened stays up.

A pipeline run started from the panel is a Python child of that process. While one is alive
nothing is stopped. The check reads the OS process list rather than the panel's session state,
which one browser session cannot see for another.

Exit codes: ``0`` a new process serves ``HEAD``; ``1`` the old panel did not stop or the new one
did not come up; ``2`` the outcome cannot be established; ``3`` refused, nothing was stopped.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import re
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from common.no_window import NO_WINDOW
from src import restart_check

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_PORT = 8501  # Streamlit's default; the restarted panel is pinned to --port
EXIT_REFUSED = 3

# A full process listing through CIM takes a few seconds on a loaded PC.
_SNAPSHOT_TIMEOUT_S = 60
_KILL_TIMEOUT_S = 15
_START_TIMEOUT_S = 15
_STOP_ATTEMPTS = 10
_STOP_WAIT_S = 1.0

_PYTHON_NAMES = ("python.exe", "pythonw.exe")
_PANEL_SCRIPT = re.compile(r'(?:^|\s)-m\s+tools\.app\.run_app\s*$')
_LAUNCHER_BAT = re.compile(r'([A-Za-z]:\\[^"]*?)\\launch_app\.bat', re.IGNORECASE)
# An agent session's markers must not reach the new panel: it spawns `claude` itself.
_AGENT_ENV = re.compile(r"^(CLAUDECODE|CLAUDE_CODE_.*|CLAUDE_PID|CLAUDE_EFFORT|APP_LAUNCHER_.*|AI_AGENT)$")

# A failed query must fail the script: an empty list would read as "nothing is running".
_SNAPSHOT_PS = """
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$procs = Get-CimInstance Win32_Process | Select-Object ProcessId, ParentProcessId, Name,
    ExecutablePath, CommandLine,
    @{n='Created'; e={ if ($_.CreationDate) { $_.CreationDate.ToFileTimeUtc() } else { 0 } }}
# netstat, not Get-NetTCPConnection: that CIM provider can return nothing on a PC with live
# listeners. A listener is the row whose remote end is all zeros; state words are localised.
$netstat = & "$env:SystemRoot\\System32\\netstat.exe" -ano
if ($LASTEXITCODE -ne 0) { throw "netstat exited $LASTEXITCODE" }
$owners = $netstat | ForEach-Object {
    if ($_ -match '^\\s*TCP\\s+\\S+:__PORT__\\s+(0\\.0\\.0\\.0|\\[::\\]):0\\s+\\S+\\s+(\\d+)\\s*$') { $Matches[2] }
}
@{ processes = @($procs); listeners = @($owners) } | ConvertTo-Json -Depth 3 -Compress
"""

_log = logging.getLogger("app.restart_panel")


@dataclass(frozen=True)
class Proc:
    pid: int
    ppid: int
    name: str
    exe: str
    cmdline: str
    created: int


@dataclass(frozen=True)
class Snapshot:
    procs: tuple[Proc, ...]
    listeners: frozenset[int]


def take_snapshot(port: int) -> Optional[Snapshot]:
    """Every process plus who listens on ``port``, or ``None`` when that cannot be read."""
    try:
        powershell = Path(os.environ["SystemRoot"], "System32", "WindowsPowerShell", "v1.0", "powershell.exe")
        done = subprocess.run(
            # security-exempt: list argv, no shell; the executable is Windows PowerShell under the OS's own
            # SystemRoot, and the only value placed in the script is the port as an int.
            [str(powershell), "-NoProfile", "-NonInteractive", "-Command",
             _SNAPSHOT_PS.replace("__PORT__", str(int(port)))],
            capture_output=True,
            stdin=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=_SNAPSHOT_TIMEOUT_S,
            creationflags=NO_WINDOW,
            check=True,
        )
        data = json.loads(done.stdout)
        procs = tuple(
            Proc(
                pid=int(row["ProcessId"]),
                ppid=int(row["ParentProcessId"]),
                name=str(row["Name"] or "").lower(),
                exe=str(row["ExecutablePath"] or ""),
                cmdline=str(row["CommandLine"] or ""),
                created=int(row["Created"] or 0),
            )
            for row in data["processes"]
        )
        return Snapshot(procs, frozenset(int(pid) for pid in data["listeners"]))
    except (KeyError, TypeError, ValueError, OSError, subprocess.SubprocessError) as exc:
        _log.error("❌ could not read the process list: %s", exc)
        return None


def _is_child(child: Proc, parent: Proc) -> bool:
    # Windows reuses pids, so a process older than its named parent is not its child.
    return child.ppid == parent.pid and child.created >= parent.created


def _is_this_checkout(folder: Path, root: Path) -> bool:
    return os.path.normcase(folder.resolve()) == os.path.normcase(root.resolve())


def panel_processes(snap: Snapshot, root: Path) -> list[Proc]:
    """The venv launcher(s) running ``tools.app.run_app`` from ``root``'s venv, and their Python child."""
    candidates = [p for p in snap.procs if p.name in _PYTHON_NAMES and _PANEL_SCRIPT.search(p.cmdline)]
    # <root>/.venv/Scripts/python.exe. The root is resolved, never the .venv: a worktree
    # junctions that to another checkout's.
    launchers = [
        p for p in candidates
        if len(Path(p.exe).parents) > 2 and _is_this_checkout(Path(p.exe).parents[2], root)
    ]
    # On Windows the venv python.exe only launches the base interpreter, which serves the port.
    served = [p for p in candidates if any(_is_child(p, parent) for parent in launchers)]
    return served + [p for p in launchers if p not in served]


def active_runs(snap: Snapshot, panel: list[Proc]) -> list[Proc]:
    """The runs the panel started: its Python children. Every run is launched as Python."""
    return [
        p for p in snap.procs
        if p.name in _PYTHON_NAMES and p not in panel and any(_is_child(p, parent) for parent in panel)
    ]


def panel_consoles(snap: Snapshot, panel: list[Proc], root: Path) -> list[Proc]:
    """The ``cmd`` running this checkout's ``launch_app.bat`` around the panel, if any."""
    consoles = []
    for proc in snap.procs:
        match = _LAUNCHER_BAT.search(proc.cmdline)
        if proc.name != "cmd.exe" or not match:
            continue
        folder = Path(match.group(1).replace("\\", "/"))
        if _is_this_checkout(folder, root) and any(_is_child(child, proc) for child in panel):
            consoles.append(proc)
    return consoles


def _describe(run: Proc) -> str:
    command = re.sub(r'^\s*("[^"]*"|\S+)\s*', "", run.cmdline)
    return f"pid {run.pid}: {command or run.name}"


def kill_process(pid: int) -> None:
    """Force-stop one process, not its tree. The caller re-reads the process list for the outcome."""
    done = subprocess.run(
        ["taskkill", "/F", "/PID", str(pid)],
        capture_output=True,
        stdin=subprocess.DEVNULL,
        timeout=_KILL_TIMEOUT_S,
        creationflags=NO_WINDOW,
        check=False,
    )
    if done.returncode != 0:
        # Normal for a venv launcher that exited with its child.
        _log.info("ℹ️ taskkill pid %s exited %s", pid, done.returncode)


def _panel_env(port: int) -> dict[str, str]:
    env = {key: value for key, value in os.environ.items() if not _AGENT_ENV.match(key.upper())}
    # Pinned, so a taken port fails loudly instead of moving the panel to the next one;
    # headless, so a restart does not open another browser tab.
    env["STREAMLIT_SERVER_PORT"] = str(port)
    env["STREAMLIT_SERVER_HEADLESS"] = "true"
    return env


def start_panel(root: Path, port: int) -> None:
    """Open ``launch_app.bat`` in its own console, outside the caller's process tree."""
    # `start` re-parents the console, so stopping the caller's tree leaves the panel up.
    subprocess.run(
        ["cmd", "/c", "start", "", "cmd", "/k", str(root / "launch_app.bat")],
        cwd=str(root),
        env=_panel_env(port),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=_START_TIMEOUT_S,
        creationflags=NO_WINDOW,
        check=True,
    )


def _stop(
    targets: list[Proc],
    port: int,
    *,
    snapshot: Callable[[int], Optional[Snapshot]],
    kill: Callable[[int], None],
    sleep: Callable[[float], None],
) -> int:
    """Kill ``targets`` and confirm they are gone and ``port`` is free."""
    for proc in targets:
        _log.info("ℹ️ stopping %s pid %s", proc.name, proc.pid)
        kill(proc.pid)
    gone = {(p.pid, p.created) for p in targets}
    for _ in range(_STOP_ATTEMPTS):
        snap = snapshot(port)
        if snap is None:
            return restart_check.EXIT_NOT_CONFIRMED
        if not snap.listeners and not gone & {(p.pid, p.created) for p in snap.procs}:
            return restart_check.EXIT_OK
        sleep(_STOP_WAIT_S)
    _log.error("❌ restart FAILED: the old panel did not stop, or :%s is still held", port)
    return restart_check.EXIT_FAILED


def restart(
    port: int = DEFAULT_PORT,
    timeout_s: float = restart_check.DEFAULT_VERIFY_TIMEOUT_S,
    *,
    root: Path = REPO_ROOT,
    snapshot: Callable[[int], Optional[Snapshot]] = take_snapshot,
    kill: Callable[[int], None] = kill_process,
    start: Callable[[Path, int], None] = start_panel,
    fetch: Callable[[int], Optional[dict]] = restart_check.fetch_version,
    verify: Callable[..., int] = restart_check.verify,
    sleep: Callable[[float], None] = time.sleep,
) -> int:
    """Refuse while a run is active, else stop the panel, start it and verify the build."""
    snap = snapshot(port)
    if snap is None:
        _log.error("❌ restart NOT CONFIRMED: cannot tell what is running, so nothing was stopped")
        return restart_check.EXIT_NOT_CONFIRMED
    panel = panel_processes(snap, root)
    strangers = snap.listeners - {p.pid for p in panel}
    if strangers:
        _log.error("❌ restart REFUSED: :%s is held by pid %s, which is not this checkout's panel; "
                   "nothing was stopped", port, ", ".join(str(pid) for pid in sorted(strangers)))
        return EXIT_REFUSED
    runs = active_runs(snap, panel)
    if runs:
        _log.error("❌ restart REFUSED: %s run(s) started from the panel still active; nothing was "
                   "stopped. Wait for them to finish, or stop them in the panel.", len(runs))
        for run in runs:
            _log.error("   | %s", _describe(run))
        return EXIT_REFUSED
    # A panel from before /api/version answers nothing, which leaves `before` empty.
    before = fetch(port) if panel else None
    if panel:
        # The console goes first, so it never reaches the bat's `pause`.
        stopped = _stop(panel_consoles(snap, panel, root) + panel, port,
                        snapshot=snapshot, kill=kill, sleep=sleep)
        if stopped != restart_check.EXIT_OK:
            return stopped
    else:
        _log.info("ℹ️ no panel from this checkout is running; starting one")
    try:
        start(root, port)
    except (OSError, subprocess.SubprocessError) as exc:
        _log.error("❌ restart FAILED: the panel did not start (%s)", exc)
        return restart_check.EXIT_FAILED
    return verify(port, before, timeout_s)


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m tools.app.restart_panel",
                                     description="Restart the control panel and verify its build.")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help="the panel's port")
    parser.add_argument("--timeout", type=float, default=restart_check.DEFAULT_VERIFY_TIMEOUT_S,
                        help="seconds to wait for the new build")
    args = parser.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    logging.basicConfig(level=logging.INFO, format="%(message)s", stream=sys.stdout)
    return restart(args.port, args.timeout)


if __name__ == "__main__":
    sys.exit(main())

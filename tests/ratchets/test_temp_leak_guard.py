r"""A test run leaves nothing behind in the temp folder.

Importing this module (test discovery does, before any test runs) points the
process's temp folder, and the one its child processes inherit, at a fresh
per-run folder. When the run ends, `TextTestRunner.run` lists that folder: any
leftover fails the run and names what is there, so the leaking test is found
from the folder's contents. The per-run folder is removed at exit either way,
so a failing run adds nothing to the host's temp folder.

Fix a hit by giving the test a `TemporaryDirectory` registered through
`self.enterContext`, or by waiting for the child process that still holds a
handle in the folder. Never ignore cleanup errors.

Run: & .\.venv\Scripts\python.exe -m unittest discover tests -v
"""

from __future__ import annotations

import atexit
import fnmatch
import io
import os
import shutil
import stat
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

# Tool caches that outlive one run by design; the scaffold guard names the same ones.
SINGLETON_CACHES = ("pytest-of-*", "node-compile-cache", "semgrep-mcp")
_REMOVE_ATTEMPTS = 5
_REMOVE_PAUSE_SECONDS = 0.5


def leftovers(root: Path) -> list[str]:
    """Names directly inside ``root`` that no tool cache explains, with up to three children each."""
    found = []
    for entry in sorted(root.iterdir(), key=lambda p: p.name):
        if any(fnmatch.fnmatch(entry.name, pattern) for pattern in SINGLETON_CACHES):
            continue
        children = sorted(child.name for child in entry.iterdir())[:3] if entry.is_dir() else []
        found.append(f"{entry.name}/" + (f" ({', '.join(children)})" if children else ""))
    return found


def _clear_read_only_and_retry(function: Any, path: str, _error: BaseException) -> None:
    # git writes its object files read-only on Windows, and rmtree stops at the first one.
    os.chmod(path, stat.S_IWRITE)
    function(path)


def remove_tree(root: Path) -> bool:
    """Remove ``root`` for good, retrying while a just-exited child still holds a handle."""
    for attempt in range(_REMOVE_ATTEMPTS):
        try:
            shutil.rmtree(root, onexc=_clear_read_only_and_retry)
        except OSError:
            time.sleep(_REMOVE_PAUSE_SECONDS * (attempt + 1))
        if not root.exists():
            return True
    return False


def install(root: Path) -> None:
    """Fail any run through `TextTestRunner.run` that leaves something in ``root``."""
    original = unittest.TextTestRunner.run

    def guarded(self: unittest.TextTestRunner, test: Any) -> unittest.TestResult:
        result = original(self, test)
        left = leftovers(guard_root())
        if left:
            message = "the run left these in the temp folder:\n  " + "\n  ".join(left)
            try:
                raise AssertionError(message)
            except AssertionError:
                result.addFailure(unittest.FunctionTestCase(lambda: None, description="the temp folder is clean after the run"),
                                  sys.exc_info())
            self.stream.writeln(f"FAILED (temp folder not clean): {message}")
            self.stream.flush()
        return result

    guarded._temp_leak_root = root  # type: ignore[attr-defined]  # one guard per process, whichever import came first
    unittest.TextTestRunner.run = guarded  # type: ignore[method-assign]


def guard_root() -> Path:
    return unittest.TextTestRunner.run._temp_leak_root  # type: ignore[attr-defined]


def _start() -> None:
    if hasattr(unittest.TextTestRunner.run, "_temp_leak_root"):
        return
    root = Path(tempfile.mkdtemp(prefix="cm-tests-"))
    tempfile.tempdir = str(root)
    for name in ("TEMP", "TMP", "TMPDIR"):
        os.environ[name] = str(root)

    def cleanup() -> None:
        if not remove_tree(root):
            sys.stderr.write(f"⚠️ could not remove the per-run temp folder {root}\n")

    atexit.register(cleanup)
    install(root)


_start()


class TempLeakGuardTests(unittest.TestCase):
    def setUp(self) -> None:
        # A root of its own, so the guard is tested without the folders this run's tests hold.
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())) / "run"
        self.root.mkdir()

    def _run(self, case: type[unittest.TestCase]) -> tuple[unittest.TestResult, str]:
        out = io.StringIO()
        with mock.patch.object(unittest.TextTestRunner.run, "_temp_leak_root", self.root, create=True):
            result = unittest.TextTestRunner(stream=out, verbosity=0).run(
                unittest.defaultTestLoader.loadTestsFromTestCase(case))
        return result, out.getvalue()

    def test_a_clean_run_passes(self) -> None:
        class Clean(unittest.TestCase):
            def test_nothing(self) -> None:
                pass

        result, _ = self._run(Clean)
        self.assertTrue(result.wasSuccessful())

    def test_a_folder_left_behind_fails_the_run_and_is_named(self) -> None:
        root = self.root

        class Leaky(unittest.TestCase):
            def test_leaks(self) -> None:
                folder = Path(tempfile.mkdtemp(dir=root, prefix="stray-"))
                (folder / "kept.txt").write_text("x", encoding="utf-8")

        result, output = self._run(Leaky)
        self.assertFalse(result.wasSuccessful())
        self.assertRegex(output, r"stray-\w+/ \(kept\.txt\)")

    def test_a_folder_the_test_removes_passes(self) -> None:
        root = self.root

        class Tidy(unittest.TestCase):
            def test_tidy(self) -> None:
                with tempfile.TemporaryDirectory(dir=root):
                    pass

        result, _ = self._run(Tidy)
        self.assertTrue(result.wasSuccessful())

    def test_a_tool_cache_is_not_a_leak(self) -> None:
        (self.root / "node-compile-cache").mkdir()
        self.assertEqual([], leftovers(self.root))

    def test_a_read_only_file_does_not_stop_the_removal(self) -> None:
        folder = self.root / "objects"
        folder.mkdir()
        locked = folder / "pack"
        locked.write_text("x", encoding="utf-8")
        os.chmod(locked, stat.S_IREAD)
        self.assertTrue(remove_tree(folder))

    def test_the_run_folder_is_the_process_temp_folder(self) -> None:
        self.assertEqual(str(guard_root()), tempfile.gettempdir())
        self.assertEqual(str(guard_root()), os.environ["TEMP"])


if __name__ == "__main__":
    unittest.main()

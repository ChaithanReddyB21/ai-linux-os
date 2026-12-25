"""Focused offline tests: real Today store, controlled KDialog input boundary."""
from __future__ import annotations

import configparser
import contextlib
import importlib.util
import io
import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from aios.routines import RoutineStore

ROOT = Path(__file__).resolve().parents[1]
ENTRY = ROOT / "desktop/plasma/ai-linux-os-add-today.desktop"
HELPER = ROOT / "desktop/plasma/ai-linux-os-add-today.py"
spec = importlib.util.spec_from_file_location("dusk_quick_add", HELPER)
quick = importlib.util.module_from_spec(spec)
spec.loader.exec_module(quick)


class QuickAddTest(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.addCleanup(self.td.cleanup)
        self.state = Path(self.td.name)
        env = patch.dict(os.environ, {"XDG_STATE_HOME": str(self.state)})
        env.start()
        self.addCleanup(env.stop)

    def invoke(self, code=0, raw=b"Task\n", *, error_on_feedback=False):
        calls = []
        def dialog(kind, message):
            calls.append((kind, message))
            if len(calls) == 1:
                return code, raw
            if error_on_feedback:
                raise OSError("dialog was closed")
            return 0, b""
        with contextlib.redirect_stdout(io.StringIO()) as stdout, contextlib.redirect_stderr(io.StringIO()) as stderr:
            result = quick.run(ask=dialog)
        self.assertEqual((stdout.getvalue(), stderr.getvalue()), ("", ""))
        return result, calls

    def test_confirmed_task_round_trips_to_only_the_real_local_today_store(self):
        private = "  Write --help; $(never-run) /  పని  "
        code, calls = self.invoke(raw=(private + "\n").encode())
        self.assertEqual(code, 0)
        self.assertEqual([c[0] for c in calls], ["--inputbox", "--msgbox"])
        self.assertNotIn(private.strip(), repr(calls))
        dirname = self.state / "ai-linux-os"
        self.assertEqual({f.name for f in dirname.iterdir()}, {"routines.sqlite3"})
        store = RoutineStore(dirname / "routines.sqlite3", create=False)
        self.assertEqual([(r["title"], r["done"], r["routine_id"]) for r in store.today()],
                         [(private.strip(), False, None)])
        self.assertEqual(store.list(), [])

    def test_cancel_or_input_error_creates_no_state(self):
        for code, expected in ((1, 0), (2, 1), (-15, 1)):
            with self.subTest(code=code):
                self.assertEqual(self.invoke(code)[:1], (expected,))
                self.assertEqual(list(self.state.iterdir()), [])

    def test_invalid_input_is_never_stored_or_echoed(self):
        for raw in (b"", b" \n", b"\xff\n", b"A\x00B\n", b"A\nB\n",
                    b"A\t\n", b"A\r\n", b"A" * 241, b"X" * 1500):
            with self.subTest(raw=raw[:15]):
                code, calls = self.invoke(raw=raw)
                self.assertEqual((code, calls[-1]), (1, ("--error", quick.FORMAT_ERROR)))
                self.assertFalse((self.state / "ai-linux-os").exists())

    def test_character_limit_counts_unicode_characters_not_bytes(self):
        self.assertEqual(quick.title_from(("🟢" * 240 + "\n").encode()), "🟢" * 240)
        with self.assertRaises(ValueError):
            quick.title_from(("🟢" * 241 + "\n").encode())

    def test_feedback_failure_cannot_repeat_or_undo_committed_task(self):
        self.assertEqual(self.invoke(error_on_feedback=True)[0], 0)
        self.assertEqual(len(RoutineStore(self.state / "ai-linux-os/routines.sqlite3", create=False).today()), 1)

    def test_storage_failure_never_claims_success(self):
        with patch.object(RoutineStore, "add_today", side_effect=sqlite3.OperationalError("locked")):
            self.assertEqual(self.invoke()[1][-1], ("--error", quick.STORE_ERROR))

    def test_native_launcher_and_fixed_dialog_arguments(self):
        parser = configparser.ConfigParser(interpolation=None)
        parser.read(ENTRY)
        entry = parser["Desktop Entry"]
        self.assertEqual(entry["Exec"], "/usr/bin/python3 -I -B /usr/libexec/ai-linux-os-add-today.py")
        self.assertEqual((entry["TryExec"], entry["Terminal"]), (quick.DIALOG, "false"))
        self.assertIn("today", entry["Keywords"].lower())
        self.assertNotIn("X-KDE-Shortcuts", entry)
        with patch.object(quick.subprocess, "run") as run:
            run.return_value.stdout = b"\n"
            run.return_value.returncode = 0
            self.assertEqual(quick.dialog("--inputbox", quick.PROMPT), (0, b"\n"))
            self.assertEqual(run.call_args.args, ([quick.DIALOG, "--title", quick.APP, "--inputbox", quick.PROMPT],))
            self.assertNotIn("shell", run.call_args.kwargs)


if __name__ == "__main__":
    unittest.main()

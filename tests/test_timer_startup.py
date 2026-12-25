"""The systemd timer supplies its state directory and clears the environment."""
from datetime import UTC, datetime, timedelta
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest

from aios.routines import RoutineStore


ROOT = Path(__file__).resolve().parents[1]
# Run from a fresh interpreter: with an already-imported zoneinfo, testing
# imports here in the test process would silently miss both startup lookups.
CLI = """
import pwd, runpy, sys
root, zoned, *command = sys.argv[1:]
sys.path.insert(0, root)
lookups = []
def unavailable(*args):
    lookups.append(True)
    raise KeyError('test: home lookup unavailable')
pwd.getpwuid = pwd.getpwnam = unavailable
if 'zoneinfo' in sys.modules:
    raise AssertionError('zoneinfo must start unloaded')
sys.argv = ['aios', *command]
try:
    runpy.run_module('aios', run_name='__main__', alter_sys=True)
except SystemExit as e:
    if e.code != 0:
        raise
else:
    raise AssertionError('CLI did not return an exit code')
if zoned == 'no':
    if lookups or 'zoneinfo' in sys.modules:
        raise AssertionError('unnecessary account lookup or IANA loader')
elif 'zoneinfo' not in sys.modules:
    raise AssertionError('named timezone was not resolved')
"""


@unittest.skipUnless(os.name == "posix", "systemd timer on a POSIX host")
class TimerStartupTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.state = self.root / "private"
        self.state.mkdir(mode=0o700)

    def call(self, *args, zoned=False, env=None):
        return subprocess.run(
            [sys.executable, "-I", "-B", "-c", CLI, str(ROOT), "yes" if zoned else "no", *args],
            env={} if env is None else env, cwd=self.root,
            capture_output=True, text=True, timeout=10,
        )

    def quiet(self, *args, **kw):
        r = self.call(*args, "run-due", "--quiet", **kw)
        self.assertEqual((r.returncode, r.stdout, r.stderr), (0, "", ""))

    @staticmethod
    def past_occurrence(store, title, zone):
        # For UTC and +05:30 the next cursor stays hours away from a test run.
        now = datetime.now(UTC)
        at = (now + timedelta(hours=12)).strftime("%H:%M")
        return store.add(title, at, tz=zone, now=now - timedelta(days=2))

    def seed(self, zone):
        store = RoutineStore(self.state / "routines.sqlite3")
        self.past_occurrence(store, "sample", zone)
        return store

    def test_explicit_missing_and_empty_database(self):
        self.quiet("--state-dir", str(self.state))
        self.assertEqual(list(self.state.iterdir()), [])
        RoutineStore(self.state / "routines.sqlite3")
        self.quiet("--state-dir", str(self.state))

    def test_due_and_restarted_tick_avoid_lookups_for_fixed_zones(self):
        store = self.seed("UTC")
        self.past_occurrence(store, "offset", "+05:30")
        for _ in range(2):
            self.quiet("--state-dir", str(self.state))
        with sqlite3.connect(store.path) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM routine_entry").fetchone(), (2,))
            self.assertEqual(db.execute("SELECT count(*) FROM routine_run WHERE status='posted'").fetchone(), (2,))

    def test_named_zone_still_resolves_on_demand(self):
        store = self.seed("Asia/Kolkata")
        self.quiet("--state-dir", str(self.state), zoned=True)
        self.quiet("--state-dir", str(self.state))  # no due work; don't import IANA data
        self.assertEqual(len(store.history()), 1)

    def test_unspecified_state_uses_xdg_and_home_fallbacks(self):
        for base, env in ((self.root / "xdg", {"XDG_STATE_HOME": str(self.root / "xdg")}),
                          (self.root / ".local" / "state", {"HOME": str(self.root)})):
            with self.subTest(default=base.name):
                state = base / "ai-linux-os"
                state.mkdir(parents=True, mode=0o700)
                store = RoutineStore(state / "routines.sqlite3")
                self.past_occurrence(store, "default", "UTC")
                self.quiet(env=env)
                self.assertEqual(len(store.history()), 1)


if __name__ == "__main__":
    unittest.main()

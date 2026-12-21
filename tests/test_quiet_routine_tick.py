"""Local-only quiet routine CLI regressions. No actual systemd or network."""
from contextlib import redirect_stderr
from datetime import UTC, datetime, timedelta
import io
import json
import os
from pathlib import Path
import sqlite3
import stat
import subprocess
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from aios.routines import RoutineStore
from aios.timer_tick import _quiet_routine_tick, _routine_state_path_matches

ROOT = Path(__file__).resolve().parents[1]
TITLE = "Synthetic routine title should stay local"
GUARDED = """
import sys

class LocalOnly:
    def find_spec(self, fullname, path=None, target=None):
        blocked = {'aios.service', 'aios.usage', 'aios.agent_desk', 'aios.trial',
                   'aios.guest_supervisor', 'aios.provider', 'aios.workbench', 'webbrowser',
                   'http.server', 'socket', 'ssl', 'argparse'}
        if fullname in blocked:
            raise AssertionError('non-routine component imported')

def guard(event, args):
    if event in ('socket.__new__', 'socket.connect', 'subprocess.Popen', 'webbrowser.open'):
        raise AssertionError('unexpected external action')

sys.path.insert(0, sys.argv[1])
sys.meta_path.insert(0, LocalOnly())
sys.addaudithook(guard)
from aios.__main__ import main
sys.argv = ['aios', *sys.argv[2:]]
raise SystemExit(main())
"""


@unittest.skipUnless(os.name == "posix", "private POSIX routine scheduler CLI")
class QuietRoutine(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.state = self.root / "private state ?check"
        self.state.mkdir(mode=0o700)
        self.db = self.state / "routines.sqlite3"
        self.env = {"HOME": str(self.root), "XDG_STATE_HOME": str(self.root / "xdg"),
                    "TZ": "Pacific/Kiritimati"}

    def argv(self, *, state=None, normal=False, guarded=False):
        task = ["--state-dir", str(self.state if state is None else state), "run-due"]
        if normal:
            return [sys.executable, "-B", "-m", "aios", *task]
        if guarded:
            return [sys.executable, "-I", "-O", "-B", "-c", GUARDED, str(ROOT), *task, "--quiet"]
        return [sys.executable, "-B", "-m", "aios", *task, "--quiet"]

    def run_tick(self, *, timeout=25, **options):
        return subprocess.run(self.argv(**options), cwd=ROOT, env=self.env,
                              capture_output=True, text=True, timeout=timeout)

    def seed(self):
        store = RoutineStore(self.db)
        now = datetime.now(UTC) - timedelta(minutes=15)
        due = now.replace(second=0, microsecond=0)
        return store.add(TITLE, due.strftime("%H:%M"), tz="UTC", now=due - timedelta(days=1))

    def quiet_success(self, result):
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, "", ""))

    def quiet_failure(self, result, label="BLOCKED ROUTINE_STATE_PATH", code=1):
        self.assertEqual((result.returncode, result.stdout, result.stderr), (code, "", label + "\n"))

    def entries(self):
        return RoutineStore(self.db).today("UTC")

    def test_missing_database_and_missing_directory_have_no_side_effects(self):
        self.quiet_success(self.run_tick(guarded=True))
        self.assertEqual(list(self.state.iterdir()), [])
        missing = self.root / "uncreated"
        self.quiet_success(self.run_tick(state=missing, guarded=True))
        self.assertFalse(missing.exists())
        self.assertFalse((self.root / "xdg").exists())

    def test_one_post_and_zero_disclosure_across_restarted_cli(self):
        item = self.seed()
        self.db.chmod(0o644)  # Existing store, still protected by the 0700 directory.
        self.quiet_success(self.run_tick(guarded=True))
        self.quiet_success(self.run_tick(guarded=True))
        store = RoutineStore(self.db)
        self.assertEqual([e["title"] for e in store.today("UTC")], [TITLE])
        self.assertEqual([e["routine_id"] for e in store.today("UTC")], [item["id"]])
        self.assertEqual([r["status"] for r in store.history()], ["posted"])
        self.assertEqual(list(self.state.iterdir()), [self.db])

    def test_parallel_quiet_processes_post_once(self):
        self.seed()
        cmds = [subprocess.Popen(self.argv(guarded=True), cwd=ROOT, env=self.env,
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE) for _ in range(2)]
        try:
            for worker in cmds:
                out, err = worker.communicate(timeout=25)
                self.assertEqual((worker.returncode, out, err), (0, b"", b""))
        finally:
            for worker in cmds:
                if worker.poll() is None:
                    worker.kill()
                    worker.wait()
        self.assertEqual(len(self.entries()), 1)

    def test_manual_command_still_returns_ordinary_json(self):
        self.seed()
        first = self.run_tick(normal=True)
        self.assertEqual(first.returncode, 0, first.stderr)
        result = json.loads(first.stdout)
        self.assertEqual([e["title"] for e in result], [TITLE])
        self.assertEqual(json.loads(self.run_tick(normal=True).stdout), [])
        self.assertEqual(self.entries(), result)

    def test_reject_nonprivate_parent_and_foreign_owner_before_opening(self):
        self.seed()
        before = self.db.read_bytes()
        self.state.chmod(0o755)
        self.quiet_failure(self.run_tick(guarded=True))
        self.state.chmod(0o700)
        output = io.StringIO()
        with patch("aios.timer_tick.os.geteuid", return_value=self.state.stat().st_uid + 1), redirect_stderr(output):
            self.assertEqual(_quiet_routine_tick(self.state), 1)
        self.assertEqual(output.getvalue(), "BLOCKED ROUTINE_STATE_PATH\n")
        self.assertEqual(self.db.read_bytes(), before)

    def test_reject_mutable_file_permissions_hardlink_and_symlink(self):
        self.seed()
        before = self.db.read_bytes()
        self.db.chmod(0o666)
        self.quiet_failure(self.run_tick(guarded=True))
        self.db.chmod(0o600)
        alias = self.root / "external"
        alias.hardlink_to(self.db)
        self.quiet_failure(self.run_tick(guarded=True))
        alias.unlink()
        self.db.rename(alias)
        self.db.symlink_to(alias)
        self.quiet_failure(self.run_tick(guarded=True))
        self.assertEqual(alias.read_bytes(), before)

    def test_reject_linked_or_shared_sqlite_sidecars_before_tick(self):
        self.seed()
        target = self.root / "untouched"
        payload = b"outside the routine database"
        target.write_bytes(payload)
        for suffix in ("-journal", "-wal", "-shm"):
            with self.subTest(suffix=suffix):
                sidecar = self.db.with_name(self.db.name + suffix)
                sidecar.symlink_to(target)
                self.quiet_failure(self.run_tick(guarded=True))
                self.assertEqual(target.read_bytes(), payload)
                sidecar.unlink()
                sidecar.write_bytes(payload)
                sidecar.chmod(0o666)
                self.quiet_failure(self.run_tick(guarded=True))
                self.assertEqual(sidecar.read_bytes(), payload)
                sidecar.unlink()
        self.quiet_success(self.run_tick(guarded=True))
        self.assertEqual(len(self.entries()), 1)

    def test_reject_direct_or_ancestor_symlink_directory(self):
        self.seed()
        target = self.root / "alias"
        target.symlink_to(self.state, target_is_directory=True)
        self.quiet_failure(self.run_tick(state=target, guarded=True))
        target.unlink()
        target.symlink_to(self.root, target_is_directory=True)
        self.quiet_failure(self.run_tick(state=target / self.state.name, guarded=True))
        self.assertEqual(self.entries(), [])

    def test_only_exact_system_home_alias_is_supported(self):
        state = Path("/home/fixture/.local/state/ai-linux-os")
        expected = Path("/var/home/fixture/.local/state/ai-linux-os")
        for mode, uid, link, allowed in [
            (stat.S_IFLNK, 0, Path("/var/home"), True),
            (stat.S_IFLNK, 12345, Path("/var/home"), False),
            (stat.S_IFDIR, 0, Path("/var/home"), False),
            (stat.S_IFLNK, 0, Path("/tmp"), False),
        ]:
            with self.subTest(mode=mode, uid=uid, link=link):
                with patch.object(Path, "lstat", return_value=SimpleNamespace(st_mode=mode, st_uid=uid)), \
                     patch.object(Path, "resolve", return_value=link):
                    self.assertEqual(_routine_state_path_matches(state, expected), allowed)
                    self.assertFalse(_routine_state_path_matches(state, expected.parent / "other"))

    def test_corruption_has_fixed_error_without_details(self):
        self.db.write_bytes(("not sqlite: " + TITLE).encode())
        original = self.db.read_bytes()
        self.quiet_failure(self.run_tick(guarded=True), "BLOCKED ROUTINE_STORE")
        self.assertEqual(self.db.read_bytes(), original)

    def test_uninitialized_store_does_not_get_schema(self):
        with sqlite3.connect(self.db) as con:
            con.execute("CREATE TABLE other_table (marker TEXT)")
        before = self.db.read_bytes()
        self.quiet_failure(self.run_tick(guarded=True), "BLOCKED ROUTINE_STORE")
        self.assertEqual(self.db.read_bytes(), before)

    def test_existing_only_never_recreates_deleted_database(self):
        self.seed()
        self.db.unlink()
        with self.assertRaises(sqlite3.OperationalError):
            RoutineStore(self.db, create=False).tick()
        self.assertFalse(self.db.exists())
        self.assertEqual(list(self.state.iterdir()), [])

    def test_no_due_tick_leaves_existing_writer_lock_alone(self):
        RoutineStore(self.db)
        before = self.db.read_bytes()
        with sqlite3.connect(self.db, isolation_level=None) as writer:
            writer.execute("BEGIN IMMEDIATE")
            try:
                self.quiet_success(self.run_tick(guarded=True))
                self.assertEqual(self.db.read_bytes(), before)
            finally:
                writer.rollback()
        self.assertEqual(list(self.state.iterdir()), [self.db])

    def test_live_sqlite_lock_reports_retry_and_preserves_private_state(self):
        self.seed()
        with sqlite3.connect(self.db, isolation_level=None) as con:
            con.execute("BEGIN IMMEDIATE")
            first = self.run_tick(guarded=True, timeout=5)
            self.quiet_failure(first, "BLOCKED ROUTINE_BUSY", 75)
            con.rollback()
        self.assertEqual(self.entries(), [])
        self.quiet_success(self.run_tick(guarded=True))
        self.assertEqual(len(self.entries()), 1)

    def test_read_admission_and_contended_commit_retry_without_partial_post(self):
        # EXCLUSIVE blocks the preflight read. A held read transaction allows
        # BEGIN IMMEDIATE and INSERT but blocks COMMIT in rollback-journal mode.
        for statement in ("BEGIN EXCLUSIVE", "BEGIN"):
            with self.subTest(lock=statement):
                if not self.db.exists():
                    self.seed()
                with sqlite3.connect(self.db, isolation_level=None) as holder:
                    holder.execute(statement)
                    holder.execute("SELECT * FROM routine_schedule").fetchall()
                    self.quiet_failure(self.run_tick(guarded=True, timeout=5),
                                       "BLOCKED ROUTINE_BUSY", 75)
                    self.assertEqual(holder.execute(
                        "SELECT COUNT(*) FROM routine_run").fetchone(), (0,))
                    self.assertEqual(holder.execute(
                        "SELECT COUNT(*) FROM routine_entry").fetchone(), (0,))
                    holder.rollback()
                self.assertEqual(self.entries(), [])
        self.quiet_success(self.run_tick(guarded=True))
        self.quiet_success(self.run_tick(guarded=True))
        self.assertEqual(len(self.entries()), 1)

    def test_sqlite_extended_lock_error_is_retryable_without_details(self):
        self.seed()
        wanted = sqlite3.OperationalError(TITLE)
        wanted.sqlite_errorcode = sqlite3.SQLITE_BUSY | (2 << 8)
        output = io.StringIO()
        with patch("aios.routines.RoutineStore.tick", side_effect=wanted), redirect_stderr(output):
            self.assertEqual(_quiet_routine_tick(self.state), 75)
        self.assertEqual(output.getvalue(), "BLOCKED ROUTINE_BUSY\n")
        self.assertEqual(self.entries(), [])
        self.quiet_success(self.run_tick(guarded=True))
        self.assertEqual(len(self.entries()), 1)


if __name__ == "__main__":
    unittest.main()

"""Timing and filesystem policy for the optional, unattended Linux timer."""
from contextlib import closing, contextmanager
from datetime import UTC, datetime
import os
from pathlib import Path
import sqlite3
import stat
import sys

from .routines import RoutineStore

# Interactive callers retain their normal busy timeout. Background work can
# always retry the next minute; do not occupy the oneshot for that whole wait.
_BUSY_MS = 750


class _TimerStore(RoutineStore):
    """Same schedule calculation/atomic claim; shorter unattended lock waits."""

    def has_due(self):
        # The idle fast path must NOT acquire a write lock or recreate the DB.
        with closing(sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True,
                                     timeout=_BUSY_MS / 1000)) as db:
            stamp = datetime.now(UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")
            return db.execute("SELECT 1 FROM routine_schedule "
                              "WHERE paused=0 AND next_at<=? LIMIT 1", (stamp,)).fetchone() is not None

    @contextmanager
    def _db(self, *, write=False):
        # Base context retains existing-only URI, foreign keys, SQLite row
        # factory, and closes/rolls back on every exception, including COMMIT.
        with super()._db(write=False) as db:
            db.execute(f"PRAGMA busy_timeout={_BUSY_MS}")
            if write:
                db.execute("BEGIN IMMEDIATE")
            yield db
            if write:
                db.commit()


def _routine_state_path_matches(state: Path, resolved: Path) -> bool:
    if state == resolved:
        return True
    # Fedora Atomic Desktops use this root-owned compatibility symlink.
    # Reject any additional redirection, including links inside the home.
    home, target = Path("/home"), Path("/var/home")
    if not state.is_relative_to(home) or resolved != target / state.relative_to(home):
        return False
    info = home.lstat()
    return (stat.S_ISLNK(info.st_mode) and info.st_uid == 0
            and home.resolve(strict=True) == target)


def _quiet_routine_tick(state_dir: Path) -> int:
    """An offline tick of the existing private store, with no user data in logs."""
    if os.name != "posix":
        print("BLOCKED ROUTINE_QUIET_UNAVAILABLE", file=sys.stderr)
        return 1

    state = state_dir.absolute()
    try:
        try:
            directory = state.lstat()
        except FileNotFoundError:
            return 0
        resolved = state.resolve(strict=True)
        if (not stat.S_ISDIR(directory.st_mode) or directory.st_uid != os.geteuid()
                or stat.S_IMODE(directory.st_mode) & 0o077
                or not _routine_state_path_matches(state, resolved)):
            print("BLOCKED ROUTINE_STATE_PATH", file=sys.stderr)
            return 1
        db = resolved / "routines.sqlite3"
        try:
            info = db.lstat()
        except FileNotFoundError:
            return 0
        # A private directory also protects existing owner-created 0644 databases.
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) & 0o022):
            print("BLOCKED ROUTINE_STATE_PATH", file=sys.stderr)
            return 1

        # An interrupted transaction may leave journal/WAL files. Never let
        # the unattended path open a redirected or shared SQLite sidecar.
        for suffix in ("-journal", "-wal", "-shm"):
            try:
                sidecar = db.with_name(db.name + suffix).lstat()
            except FileNotFoundError:
                continue
            if (not stat.S_ISREG(sidecar.st_mode) or sidecar.st_uid != os.geteuid()
                    or sidecar.st_nlink != 1 or stat.S_IMODE(sidecar.st_mode) & 0o022):
                print("BLOCKED ROUTINE_STATE_PATH", file=sys.stderr)
                return 1

        store = _TimerStore(db, create=False)
        if store.has_due():
            store.tick()
    except sqlite3.Error as exc:
        # Extended SQLite result codes retain the primary code in the low byte.
        code = (getattr(exc, "sqlite_errorcode", None) or 0) & 0xff
        if code in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
            print("BLOCKED ROUTINE_BUSY", file=sys.stderr)
            return 75
        print("BLOCKED ROUTINE_STORE", file=sys.stderr)
        return 1
    except (ImportError, OSError, ValueError, RuntimeError):
        print("BLOCKED ROUTINE_STORE", file=sys.stderr)
        return 1
    return 0

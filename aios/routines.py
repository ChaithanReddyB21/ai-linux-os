"""Local, pull-driven wall-clock routines. Posting to Today is the only action."""
from __future__ import annotations

import re
import sqlite3
from contextlib import contextmanager, closing
from datetime import UTC, datetime, time, timedelta, timezone, tzinfo
from pathlib import Path
from typing import Iterable, Iterator

DEFAULT_TZ = "Asia/Kolkata"
GRACE_SECONDS = 300
_CLOCK = re.compile(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]")
_OFFSET = re.compile(r"([+-])([0-9]{2}):([0-5][0-9])")
_SCHEMA = """
CREATE TABLE IF NOT EXISTS routine_schedule (
  id INTEGER PRIMARY KEY,
  title TEXT NOT NULL,
  at TEXT NOT NULL,
  tz TEXT NOT NULL,
  days TEXT NOT NULL,
  missed TEXT NOT NULL CHECK (missed IN ('latest', 'skip')),
  paused INTEGER NOT NULL DEFAULT 0 CHECK (paused IN (0, 1)),
  next_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS routine_due ON routine_schedule (paused, next_at);
CREATE TABLE IF NOT EXISTS routine_run (
  routine_id INTEGER NOT NULL REFERENCES routine_schedule(id),
  scheduled_at TEXT NOT NULL,
  window_start TEXT NOT NULL,
  recorded_at TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('posted','skipped','expired','paused')),
  PRIMARY KEY (routine_id, scheduled_at)
);
CREATE TABLE IF NOT EXISTS routine_entry (
  id INTEGER PRIMARY KEY,
  title TEXT NOT NULL,
  routine_id INTEGER,
  scheduled_at TEXT NOT NULL,
  created_at TEXT NOT NULL,
  completed_at TEXT,
  UNIQUE (routine_id, scheduled_at),
  FOREIGN KEY (routine_id, scheduled_at) REFERENCES routine_run(routine_id, scheduled_at)
);
CREATE INDEX IF NOT EXISTS routine_today ON routine_entry (completed_at, created_at);
"""


def _utc(value: datetime | None) -> datetime:
    if value is None:
        return datetime.now(UTC)
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ValueError("Use a timezone-aware datetime")
    return value.astimezone(UTC)


def _stamp(value: datetime) -> str:
    return value.astimezone(UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")


def _zone(name: str) -> tzinfo:
    if not isinstance(name, str) or not name or len(name) > 128:
        raise ValueError("Use an IANA timezone, UTC or a signed HH:MM offset")
    if name == "UTC":
        return UTC
    match = _OFFSET.fullmatch(name)
    if match:
        minutes = int(match[2]) * 60 + int(match[3])
        if minutes > 14 * 60:
            raise ValueError("UTC offset must not exceed 14 hours")
        return timezone(timedelta(minutes=minutes if match[1] == "+" else -minutes))
    # An empty timer tick or a UTC/fixed-offset routine needs no IANA database.
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        # Stock Windows Python often has no IANA data. India's modern offset
        # is constant; never substitute a machine-local offset for other zones.
        if name == DEFAULT_TZ:
            return timezone(timedelta(hours=5, minutes=30), name)
        raise ValueError(f"Timezone unavailable: {name}. Install system tzdata or use UTC.") from None


def _days(days: Iterable[int] | None) -> list[int]:
    if days is None:
        return list(range(7))
    if not isinstance(days, (list, tuple, set, frozenset, range)) or not days:
        raise ValueError("Choose at least one weekday")
    if any(type(day) is not int or not 0 <= day <= 6 for day in days):
        raise ValueError("Weekdays are integers from 0 (Monday) to 6 (Sunday)")
    return sorted(set(days))


def _title(value: str) -> str:
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= 240:
        raise ValueError("Title must be 1 to 240 characters")
    if not value.strip().isprintable():
        raise ValueError("Title must be a single line of text")
    return value.strip()


def _id(value: int) -> int:
    if type(value) is not int or not 1 <= value < 2**63:
        raise ValueError("Expected a positive integer ID")
    return value


def _find(at: str, tz: str, days: Iterable[int] | None, anchor: datetime,
          *, backward: bool = False, inclusive: bool = False) -> datetime:
    if not isinstance(at, str) or not _CLOCK.fullmatch(at):
        raise ValueError("Use a 24-hour HH:MM time")
    clock, zone, weekdays = time.fromisoformat(at), _zone(tz), _days(days)
    start = anchor.astimezone(zone).date()
    # A weekly schedule can miss a whole week in a spring-forward gap.
    for distance in range(15):
        day = start + timedelta(days=-distance if backward else distance)
        if day.weekday() not in weekdays:
            continue
        wall = datetime.combine(day, clock)
        candidate = wall.replace(tzinfo=zone, fold=0).astimezone(UTC)
        if candidate.astimezone(zone).replace(tzinfo=None) != wall:
            continue  # Nonexistent local time. Repeated times use the first fold.
        if candidate == anchor:
            if inclusive:
                return candidate
        elif (candidate < anchor) == backward:
            return candidate
    raise ValueError("No valid occurrence found in the next two weeks")


def next_occurrence(at: str, *, after: datetime, tz: str = DEFAULT_TZ,
                    days: Iterable[int] | None = None) -> datetime:
    """First eligible instant strictly after 'after', as an aware UTC datetime."""
    return _find(at, tz, days, _utc(after))


def _routine(row: sqlite3.Row) -> dict:
    return {**dict(row), "paused": bool(row["paused"]), "days": [int(x) for x in row["days"]]}


def _entry(row: sqlite3.Row) -> dict:
    return {**dict(row), "done": row["completed_at"] is not None}


class RoutineStore:
    """A file-backed store. Operations use independent, short-lived connections."""

    def __init__(self, path: str | Path, *, create: bool = True):
        """Use create=False for an existing database without initializing its schema."""
        if not str(path).strip() or str(path) == ":memory:":
            raise ValueError("Routines need a persistent database filename")
        self.path = Path(path).expanduser().absolute()
        # mode=rw also closes the missing-file check/open race: never recreate it.
        self._existing_uri = None if create else self.path.as_uri() + "?mode=rw"
        if create:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self._db() as db:
                db.executescript(_SCHEMA)

    @contextmanager
    def _db(self, *, write: bool = False) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self._existing_uri or self.path, uri=self._existing_uri is not None,
                             timeout=10, isolation_level=None)
        try:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            if write:
                db.execute("BEGIN IMMEDIATE")
            yield db
            if write:
                db.commit()
        finally:
            db.close()  # Any uncommitted transaction is rolled back.

    @staticmethod
    def _get(db: sqlite3.Connection, routine_id: int) -> dict:
        row = db.execute("SELECT * FROM routine_schedule WHERE id=?", (_id(routine_id),)).fetchone()
        if row is None:
            raise ValueError("Unknown routine")
        return _routine(row)

    def add(self, title: str, at: str, *, tz: str = DEFAULT_TZ,
            days: Iterable[int] | None = None, missed: str = "latest",
            now: datetime | None = None) -> dict:
        """Create a recurring local reminder; no retroactive runs before creation."""
        title, weekdays = _title(title), _days(days)
        if missed not in ("latest", "skip"):
            raise ValueError("Missed policy must be latest or skip")
        first = _find(at, tz, weekdays, _utc(now), inclusive=True)
        with self._db(write=True) as db:
            cur = db.execute(
                "INSERT INTO routine_schedule(title,at,tz,days,missed,next_at) VALUES(?,?,?,?,?,?)",
                (title, at, tz, "".join(map(str, weekdays)), missed, _stamp(first)))
            return self._get(db, cur.lastrowid)

    def list(self) -> list[dict]:
        with self._db() as db:
            return [_routine(row) for row in db.execute(
                "SELECT * FROM routine_schedule ORDER BY paused, next_at, id")]

    def pause(self, routine_id: int) -> dict:
        with self._db(write=True) as db:
            db.execute("UPDATE routine_schedule SET paused=1 WHERE id=?", (_id(routine_id),))
            return self._get(db, routine_id)

    def resume(self, routine_id: int, *, now: datetime | None = None) -> dict:
        """Discard paused occurrences; never rewind a previously advanced cursor."""
        instant = _utc(now)
        with self._db(write=True) as db:
            item = self._get(db, routine_id)
            if item["paused"]:
                if item["next_at"] <= _stamp(instant):
                    self._advance(db, item, instant, "paused")
                db.execute("UPDATE routine_schedule SET paused=0 WHERE id=?", (routine_id,))
            return self._get(db, routine_id)

    def skip(self, routine_id: int, *, now: datetime | None = None,
             expected_next_at: str | None = None) -> dict:
        """Skip the next occurrence or the outstanding catch-up window."""
        with self._db(write=True) as db:
            item = self._get(db, routine_id)
            if expected_next_at is not None and expected_next_at != item["next_at"]:
                raise ValueError("Schedule changed; refresh before skipping")
            self._advance(db, item, _utc(now), "skipped")
            return self._get(db, routine_id)

    def _advance(self, db: sqlite3.Connection, item: dict, instant: datetime,
                 status: str) -> dict | None:
        cursor = datetime.fromisoformat(item["next_at"])
        times = item["at"], item["tz"], item["days"]
        due = cursor
        if instant > cursor:
            due = max(cursor, _find(*times, instant, backward=True, inclusive=True))
        if status == "posted" and item["missed"] == "skip" and (
                instant - due).total_seconds() > GRACE_SECONDS:
            status = "expired"
        following = _find(*times, due)
        claim = db.execute(
            "INSERT INTO routine_run(routine_id,scheduled_at,window_start,recorded_at,status) "
            "VALUES(?,?,?,?,?) ON CONFLICT(routine_id, scheduled_at) DO NOTHING",
            (item["id"], _stamp(due), item["next_at"], _stamp(instant), status))
        db.execute("UPDATE routine_schedule SET next_at=? WHERE id=?",
                   (_stamp(following), item["id"]))
        if claim.rowcount == 1 and status == "posted":
            return self._insert(db, item["title"], instant, item["id"], due)
        return None

    def has_due(self, *, now: datetime | None = None) -> bool:
        """Cheap read-only probe; tick still owns the authoritative transaction."""
        with closing(sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True, timeout=10)) as db:
            return db.execute(
                "SELECT 1 FROM routine_schedule WHERE paused = 0 AND next_at <= ? LIMIT 1",
                (_stamp(_utc(now)),),
            ).fetchone() is not None

    def tick(self, *, now: datetime | None = None) -> list[dict]:
        """Claim due windows and post entries in the same transaction, at most once."""
        instant = _utc(now)
        posted = []
        with self._db(write=True) as db:
            due = db.execute(
                "SELECT * FROM routine_schedule WHERE paused=0 AND next_at<=? ORDER BY next_at,id",
                (_stamp(instant),)).fetchall()
            for row in due:
                entry = self._advance(db, _routine(row), instant, "posted")
                if entry is not None:
                    posted.append(entry)
        return posted

    def history(self, *, limit: int = 100) -> list[dict]:
        if type(limit) is not int or not 1 <= limit <= 1000:
            raise ValueError("History limit must be between 1 and 1000")
        with self._db() as db:
            return [dict(row) for row in db.execute(
                "SELECT * FROM routine_run ORDER BY recorded_at DESC, rowid DESC LIMIT ?", (limit,))]

    @staticmethod
    def _insert(db: sqlite3.Connection, title: str, instant: datetime,
                routine_id: int | None, due: datetime) -> dict:
        cur = db.execute(
            "INSERT INTO routine_entry(title,routine_id,scheduled_at,created_at) VALUES(?,?,?,?)",
            (title, routine_id, _stamp(due), _stamp(instant)))
        return _entry(db.execute("SELECT * FROM routine_entry WHERE id=?", (cur.lastrowid,)).fetchone())

    def add_today(self, title: str, *, now: datetime | None = None) -> dict:
        instant = _utc(now)
        with self._db(write=True) as db:
            return self._insert(db, _title(title), instant, None, instant)

    def today(self, tz: str = DEFAULT_TZ, *, now: datetime | None = None,
              include_overdue: bool = True) -> list[dict]:
        """Today's posts/completions and, by default, unfinished older tasks."""
        zone = _zone(tz)
        day = _utc(now).astimezone(zone).date()
        start = datetime.combine(day, time.min, zone)
        end = start + timedelta(days=1)
        with self._db() as db:
            return [_entry(row) for row in db.execute(
                "SELECT * FROM routine_entry WHERE created_at < :end AND "
                "(created_at >= :start OR (completed_at >= :start AND completed_at < :end) "
                "OR (:carry AND completed_at IS NULL)) "
                "ORDER BY completed_at IS NOT NULL, created_at, id",
                {"start": _stamp(start), "end": _stamp(end), "carry": int(include_overdue)})]

    def complete(self, entry_id: int, done: bool = True, *, now: datetime | None = None) -> dict:
        if type(done) is not bool:
            raise ValueError("done must be a boolean")
        with self._db(write=True) as db:
            db.execute("UPDATE routine_entry SET completed_at=CASE WHEN ? "
                       "THEN COALESCE(completed_at, ?) ELSE NULL END WHERE id=?",
                       (done, _stamp(_utc(now)), _id(entry_id)))
            row = db.execute("SELECT * FROM routine_entry WHERE id=?", (entry_id,)).fetchone()
            if row is None:
                raise ValueError("Unknown Today entry")
            return _entry(row)

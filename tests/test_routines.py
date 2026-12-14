"""Integration tests for the local schedule ledger, with no wall-clock sleeps."""
import io
import struct
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch
from zoneinfo import ZoneInfo

from aios.routines import RoutineStore, next_occurrence


def utc(text):
    return datetime.fromisoformat(text).replace(tzinfo=UTC)


def eastern_2026():
    # Small TZif fixture: standard -05:00, spring to -04:00, fall back to -05:00.
    # Use a real ZoneInfo parser even on Windows machines without a tz database.
    transitions = (utc("2026-03-08T07:00"), utc("2026-11-01T06:00"))
    table = b"TZif" + bytes(16) + struct.pack(">6I", 0, 0, 0, 2, 2, 8)
    table += struct.pack(">iiBB", *(int(t.timestamp()) for t in transitions), 1, 0)
    table += struct.pack(">iBBiBB", -18000, 0, 0, -14400, 1, 4) + b"EST\0EDT\0"
    return ZoneInfo.from_file(io.BytesIO(table), key="Test/Eastern")


class RoutineTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "state" / "routines.sqlite3"
        self.db = RoutineStore(self.path)
        self.start = utc("2026-12-14T02:00")  # Monday 07:30 in Hyderabad
        self.due = utc("2026-12-14T03:30")

    def add(self, **kwargs):
        return self.db.add("Review assignments", "09:00", now=self.start, **kwargs)

    def test_due_early_duplicate_restart_and_clock_rewind(self):
        item = self.add()
        self.assertEqual(datetime.fromisoformat(item["next_at"]), self.due)
        self.assertEqual(self.db.tick(now=self.due - timedelta(microseconds=1)), [])
        first, = self.db.tick(now=self.due)
        self.assertEqual(first["routine_id"], item["id"])
        self.assertFalse(first["done"])
        reopened = RoutineStore(self.path)
        self.assertEqual(reopened.tick(now=self.due), [])
        self.assertEqual(reopened.tick(now=self.start), [])
        self.assertEqual(reopened.today(now=self.due), [first])
        self.assertEqual(len(reopened.tick(now=self.due + timedelta(days=1))), 1)
        self.assertEqual(len(reopened.history()), 2)

    def test_create_at_exact_time_and_strict_next(self):
        self.db.add("Start", "09:00", now=self.due)
        self.assertEqual(len(self.db.tick(now=self.due)), 1)
        self.assertEqual(next_occurrence("09:00", after=self.due), self.due + timedelta(days=1))
        self.assertEqual(next_occurrence("03:30", tz="UTC", after=self.start), self.due)
        self.assertEqual(next_occurrence("09:00", tz="+05:30", after=self.start), self.due)

    def test_weekday_rollover_and_storage(self):
        item = self.add(days=[4, 2, 2])
        self.assertEqual(item["days"], [2, 4])
        self.assertEqual(datetime.fromisoformat(item["next_at"]), self.due + timedelta(days=2))
        self.assertEqual(self.db.tick(now=self.due), [])
        self.db.tick(now=self.due + timedelta(days=4))
        self.assertEqual(datetime.fromisoformat(self.db.list()[0]["next_at"]),
                         self.due + timedelta(days=9))

    def test_long_downtime_posts_one_latest_and_records_window(self):
        item = self.add()
        late = self.due + timedelta(days=1000, minutes=4)
        row, = self.db.tick(now=late)
        self.assertEqual(datetime.fromisoformat(row["scheduled_at"]), late - timedelta(minutes=4))
        self.assertEqual(datetime.fromisoformat(row["created_at"]), late)
        self.assertEqual(self.db.history()[0]["window_start"], item["next_at"])
        self.assertEqual(self.db.tick(now=late), [])

    def test_skip_policy_grace_boundary(self):
        self.add(missed="skip")
        self.assertEqual(len(self.db.tick(now=self.due + timedelta(minutes=5))), 1)
        late = self.due + timedelta(days=1, minutes=5, microseconds=1)
        self.assertEqual(self.db.tick(now=late), [])
        self.assertEqual(self.db.history(limit=1)[0]["status"], "expired")

    def test_pause_survives_restart_resume_discards_backlog(self):
        item = self.add()
        self.assertTrue(self.db.pause(item["id"])["paused"])
        reopened = RoutineStore(self.path)
        late = self.due + timedelta(days=3)
        self.assertEqual(reopened.tick(now=late), [])
        self.assertFalse(reopened.resume(item["id"], now=late)["paused"])
        self.assertEqual(reopened.tick(now=late), [])
        self.assertEqual(reopened.history()[0]["status"], "paused")
        self.assertEqual(len(reopened.tick(now=late + timedelta(days=1))), 1)

    def test_skip_future_and_duplicate_click(self):
        item = self.add()
        self.db.skip(item["id"], now=self.start, expected_next_at=item["next_at"])
        with self.assertRaises(ValueError):
            self.db.skip(item["id"], now=self.start, expected_next_at=item["next_at"])
        self.assertEqual(self.db.tick(now=self.due), [])
        self.assertEqual(self.db.history()[0]["status"], "skipped")
        self.assertEqual(len(self.db.tick(now=self.due + timedelta(days=1))), 1)

    def test_skip_overdue_window_and_preserve_cursor_after_clock_change(self):
        item = self.add()
        late = self.due + timedelta(days=10)
        skipped = self.db.skip(item["id"], now=late)
        self.db.pause(item["id"])
        resumed = self.db.resume(item["id"], now=self.start)
        self.assertEqual(skipped["next_at"], resumed["next_at"])
        self.assertEqual(self.db.tick(now=late), [])

    def test_parallel_pollers_claim_once(self):
        self.add()
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(lambda _: self.db.tick(now=self.due), range(16)))
        self.assertEqual(sum(map(len, results)), 1)
        self.assertEqual(len(self.db.history()), 1)
        self.assertEqual(len(self.db.today(now=self.due)), 1)

    def test_failed_insert_rolls_back_cursor_and_ledger(self):
        item = self.add()
        with patch.object(self.db, "_insert", side_effect=RuntimeError("simulated disk error")):
            with self.assertRaises(RuntimeError):
                self.db.tick(now=self.due)
        self.assertEqual(self.db.history(), [])
        self.assertEqual(self.db.list(), [item])
        self.assertEqual(len(self.db.tick(now=self.due)), 1)

    def test_manual_entries_carry_forward_complete_and_reopen(self):
        moment = utc("2026-12-14T18:29")  # 23:59 local
        tomorrow = moment + timedelta(minutes=1)
        row = self.db.add_today(" Finish report ", now=moment)
        self.assertIsNone(row["routine_id"])
        self.assertEqual(row["title"], "Finish report")
        self.assertEqual(self.db.today(now=tomorrow), [row])
        self.assertEqual(self.db.today(now=tomorrow, include_overdue=False), [])
        self.assertEqual(self.db.today("UTC", now=tomorrow, include_overdue=False), [row])
        done = self.db.complete(row["id"], now=tomorrow)
        self.assertTrue(done["done"])
        self.assertEqual(self.db.complete(row["id"], now=tomorrow + timedelta(hours=1)), done)
        self.assertEqual(self.db.today(now=tomorrow), [done])
        self.assertEqual(self.db.today(now=tomorrow + timedelta(days=1)), [])
        self.assertFalse(self.db.complete(row["id"], False, now=tomorrow)["done"])

    def test_dst_gap_skips_week_and_fold_posts_once(self):
        with patch("aios.routines._zone", return_value=eastern_2026()):
            spring = next_occurrence("02:30", after=utc("2026-03-01T07:30"), days=[6])
            self.assertEqual(spring, utc("2026-03-15T06:30"))
            self.db.add("Sunday", "01:30", days=[6], now=utc("2026-11-01T04:00"))
            self.assertEqual(len(self.db.tick(now=utc("2026-11-01T05:30"))), 1)
            self.assertEqual(self.db.tick(now=utc("2026-11-01T06:30")), [])
            self.assertEqual(datetime.fromisoformat(self.db.list()[0]["next_at"]),
                             utc("2026-11-08T06:30"))

    def test_invalid_input_never_writes(self):
        for kwargs in ({"days": []}, {"days": [False]}, {"days": [7]}, {"days": "01"},
                       {"missed": "all"}, {"tz": "+15:00"}, {"tz": "Nowhere/Missing"}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                self.add(**kwargs)
        for title, at in (("", "09:30"), ("x\ny", "09:30"), ("x" * 241, "09:30"),
                          ("x", "9:30"), ("x", "24:00"), ("x", "05:60")):
            with self.subTest(title=title, at=at), self.assertRaises(ValueError):
                self.db.add(title, at, now=self.start)
        with self.assertRaises(ValueError):
            self.db.tick(now=datetime(2026, 1, 1))
        with self.assertRaises(ValueError):
            self.db.pause(9999)
        with self.assertRaises(ValueError):
            self.db.complete(9999)
        self.assertEqual(self.db.list(), [])
        self.assertEqual(self.db.history(), [])


if __name__ == "__main__":
    unittest.main()

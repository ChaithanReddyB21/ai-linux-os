from datetime import datetime, timezone
from pathlib import Path
import tempfile
import unittest

from aios.service import LocalService


class SystemSliceTest(unittest.TestCase):
    def test_persistent_routine_visible_in_workbench(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            first = LocalService(root)
            self.assertIsNotNone(first.routines)
            first.routines.add("Prepare agenda", "09:00", tz="UTC",
                               now=datetime(2026, 1, 1, 8, 59, tzinfo=timezone.utc))
            due = datetime(2026, 1, 1, 9, 1, tzinfo=timezone.utc)
            self.assertEqual(len(first.routines.tick(now=due)), 1)
            self.assertEqual(first.routines.tick(now=due), [])
            reopened = LocalService(root)
            status = reopened.project_status()
            self.assertTrue(status["routines_available"])
            self.assertEqual(status["routines"][0]["title"], "Prepare agenda")
            self.assertFalse(status["agent"]["available"])
            self.assertTrue(status["usage"]["available"])
            self.assertFalse(status["usage"]["api_enabled"])
            self.assertEqual(status["usage"]["settled_calls"], 0)
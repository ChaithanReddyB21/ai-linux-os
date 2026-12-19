"""Cost provenance for Dusk's local status command (no external account I/O)."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from aios.usage import UsageLedger


class LocalCostBasisTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.state = Path(temp.name, "state")
        self.db = self.state / "usage.sqlite3"
        self.ledger = UsageLedger(self.db, api_enabled=True, token_limit=100,
                                  budget_micros=2000, request_limit=10)

    def reserve(self, identifier):
        self.ledger.reserve(identifier, input_tokens=4, max_output_tokens=8,
                            input_micros_per_million=1_000_000,
                            output_micros_per_million=1_000_000)

    def check(self, ledger, basis, reported, estimated):
        summary = ledger.summary()
        self.assertEqual((basis, reported, estimated),
                         (summary["settled_cost_basis"], summary["reported_subtotal_micros"],
                          summary["estimated_subtotal_micros"]))
        self.assertEqual(summary["spent_micros"], (reported or 0) + (estimated or 0))
        return summary

    def test_missing_read_only_no_db_or_state_dir(self):
        self.check(self.ledger, "unknown", None, None)
        self.assertFalse(self.state.exists())

    def test_reserved_cancelled_or_unknown_are_not_settled_charges(self):
        for name in ("reserved", "cancelled", "dispatched"):
            self.reserve(name)
        self.ledger.cancel("cancelled")
        self.ledger.begin_dispatch("dispatched")
        result = self.check(self.ledger, "unknown", None, None)
        self.assertEqual((result["held_micros"], result["unknown_calls"]), (24, 1))

    def test_real_zero_report_and_unknown_are_distinct(self):
        self.reserve("one")
        self.ledger.reconcile("one", input_tokens=3, output_tokens=2, reported_micros=0)
        self.check(UsageLedger(self.db), "reported", 0, None)

    def test_zero_estimate_is_not_labelled_reported(self):
        self.reserve("one")
        self.ledger.reconcile("one", input_tokens=0, output_tokens=0)
        self.check(self.ledger, "estimated", None, 0)

    def test_mixed_reopened_with_unsettled_hold_via_real_cli(self):
        for name in ("report", "estimated", "hold"):
            self.reserve(name)
        self.ledger.reconcile("report", input_tokens=3, output_tokens=5, reported_micros=31)
        self.ledger.reconcile("estimated", input_tokens=3, output_tokens=2)
        self.ledger.begin_dispatch("hold")
        self.check(UsageLedger(self.db), "mixed", 31, 5)
        run = subprocess.run([sys.executable, "-B", "-m", "aios", "--state-dir", str(self.state),
                              "status"], cwd=Path(__file__).resolve().parents[1],
                             env={"HOME": str(self.state.parent), "PYTHONNOUSERSITE": "1"},
                             capture_output=True, text=True, timeout=8, check=True)
        usage = json.loads(run.stdout)["usage"]
        self.assertEqual((usage["spent_micros"], usage["held_micros"], usage["unknown_calls"]),
                         (36, 12, 1))
        self.assertEqual((usage["settled_cost_basis"], usage["reported_subtotal_micros"],
                          usage["estimated_subtotal_micros"]), ("mixed", 31, 5))
        self.assertFalse(usage["api_enabled"])


if __name__ == "__main__":
    unittest.main()

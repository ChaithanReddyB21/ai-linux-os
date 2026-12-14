"""Exercise the actual SQLite ledger, including independent concurrent clients."""
import json
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

from aios.usage import BudgetError, UsageLedger


class UsageTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "usage #1.sqlite3"
        self.policy = dict(api_enabled=True, token_limit=100, budget_micros=200)
        self.ledger = UsageLedger(self.path, **self.policy)

    def reserve(self, call="one", ledger=None, **kw):
        params = dict(input_tokens=10, max_output_tokens=20,
                      input_micros_per_million=1_000_000,
                      output_micros_per_million=2_000_000)
        return (ledger or self.ledger).reserve(call, **(params | kw))

    def test_default_off_no_file_or_credentials(self):
        off = UsageLedger(self.path)
        status = json.loads(json.dumps(off.summary()))
        self.assertFalse(status["api_enabled"])
        self.assertEqual(status["spent_micros"], 0)
        self.assertEqual(status["held_tokens"], 0)
        self.assertEqual(off.pending(), [])
        with self.assertRaisesRegex(BudgetError, "off"):
            self.reserve(ledger=off)
        self.assertFalse(self.path.exists())

    def test_bound_and_settlement_do_not_double_count(self):
        before = self.ledger.summary()
        self.assertEqual(self.reserve(), 50)
        snapshot = self.ledger.summary()
        self.assertEqual(snapshot.keys(), before.keys())
        self.assertEqual(snapshot["remaining_tokens"], 70)
        self.assertEqual(snapshot["remaining_micros"], 150)
        self.assertEqual(snapshot["spent_micros"], 0)
        self.assertEqual(snapshot["reserved_calls"], 1)
        self.ledger.begin_dispatch("one")
        self.assertEqual(self.ledger.reconcile("one", input_tokens=8, output_tokens=6), 20)
        done = self.ledger.summary()
        self.assertEqual(done["settled_calls"], 1)
        self.assertEqual(done["spent_tokens"], 14)
        self.assertEqual(done["spent_micros"], 20)
        self.assertEqual(done["held_tokens"], 0)
        self.assertEqual(done["held_micros"], 0)
        self.assertEqual(done["remaining_tokens"], 86)
        self.assertEqual(done["remaining_micros"], 180)
        self.assertIsNone(self.ledger.receipt("one")["reported_micros"])

    def test_integer_rounding_one_ceiling_per_call(self):
        self.assertEqual(self.reserve(input_tokens=1, max_output_tokens=1,
                                      input_micros_per_million=100_000,
                                      output_micros_per_million=900_001), 2)
        self.assertEqual(self.ledger.reconcile("one", input_tokens=0, output_tokens=1), 1)
        self.assertEqual(self.reserve("two", input_tokens=1, max_output_tokens=1,
                                      input_micros_per_million=1,
                                      output_micros_per_million=1), 1)

    def test_unknown_survives_restart_and_api_disable(self):
        self.reserve()
        self.ledger.begin_dispatch("one")
        # Simulate loss of the entire client before a response arrived.
        off = UsageLedger(self.path)
        off.mark_unknown("one")
        self.assertEqual(off.pending()[0]["state"], "unknown")
        self.assertEqual(off.summary()["held_micros"], 50)
        self.assertEqual(off.summary()["unknown_calls"], 1)
        with self.assertRaises(BudgetError):
            self.ledger.begin_dispatch("one")
        with self.assertRaises(BudgetError):
            off.cancel("one")
        with self.assertRaises(BudgetError):
            self.reserve()
        self.assertEqual(off.reconcile("one", input_tokens=0, output_tokens=0), 0)
        self.assertEqual(off.pending(), [])

    def test_cancel_only_before_dispatch_and_id_never_reused(self):
        self.reserve()
        self.ledger.cancel("one")
        self.ledger.cancel("one")
        self.assertEqual(self.ledger.summary()["remaining_micros"], 200)
        self.assertEqual(self.ledger.summary()["cancelled_calls"], 1)
        with self.assertRaises(BudgetError):
            self.reserve()
        with self.assertRaises(BudgetError):
            self.ledger.reconcile("one", input_tokens=0, output_tokens=0)
        with self.assertRaises(BudgetError):
            self.ledger.mark_unknown("one")

    def test_cannot_dispatch_after_policy_reduction(self):
        self.reserve()
        for config in ({"api_enabled": False}, {"token_limit": 29},
                       {"request_limit": 0}, {"budget_micros": 49}):
            with self.subTest(config=config), self.assertRaises(BudgetError):
                UsageLedger(self.path, **(self.policy | config)).begin_dispatch("one")
        self.assertEqual(self.ledger.pending()[0]["state"], "reserved")

    def test_all_limits_include_holds_and_reject_without_partial_charge(self):
        for rule, message in [({"token_limit": 29}, "Token"), ({"budget_micros": 49}, "Cost"),
                              ({"request_limit": 0}, "Request")]:
            ledger = UsageLedger(self.path, **(self.policy | rule))
            before = ledger.summary()
            with self.assertRaisesRegex(BudgetError, message):
                self.reserve(ledger=ledger)
            self.assertEqual(ledger.summary(), before)
        tight = UsageLedger(self.path, **self.policy, request_limit=1)
        self.reserve(ledger=tight)
        tight.mark_unknown("one")
        with self.assertRaisesRegex(BudgetError, "Request"):
            self.reserve("two", ledger=tight)
        tight.reconcile("one", input_tokens=1, output_tokens=0)
        self.assertEqual(tight.summary()["remaining_requests"], 0)

    def test_reconcile_idempotency_not_last_writer_wins(self):
        self.reserve()
        for _ in range(2):
            self.assertEqual(self.ledger.reconcile("one", input_tokens=1, output_tokens=4), 9)
        with self.assertRaisesRegex(BudgetError, "Conflicting"):
            self.ledger.reconcile("one", input_tokens=1, output_tokens=5)
        self.assertEqual(self.ledger.summary()["spent_micros"], 9)
        self.assertEqual(self.ledger.summary()["settled_calls"], 1)

    def test_overrun_is_recorded_and_blocks_further_dispatch(self):
        self.reserve()
        self.reserve("two")
        self.ledger.reconcile("one", input_tokens=10, output_tokens=100)
        totals = self.ledger.summary()
        self.assertEqual(totals["spent_micros"], 210)
        self.assertEqual(totals["remaining_micros"], 0)
        self.assertEqual(totals["overage_micros"], 60)
        self.assertEqual(totals["overage_tokens"], 40)
        with self.assertRaises(BudgetError):
            self.ledger.begin_dispatch("two")
        with self.assertRaises(BudgetError):
            self.reserve("three")

    def test_optional_metering_and_all_in_amount_not_added_twice(self):
        held = self.reserve(cache_micros_per_million=500_000, max_tool_micros=15,
                            task_id="task-3", run_id="run-5", provider="sample", model="demo/v1")
        self.assertEqual(held, 65)
        self.ledger.begin_dispatch("one")
        with self.assertRaisesRegex(BudgetError, "Unresolved"):
            self.ledger.reconcile("one", input_tokens=7, output_tokens=3)
        self.assertEqual(self.ledger.summary()["held_micros"], 65)
        billed = self.ledger.reconcile("one", input_tokens=7, output_tokens=3,
                                       cached_input_tokens=4, tool_micros=9,
                                       reported_micros=17, latency_ms=115)
        self.assertEqual(billed, 17)
        receipt = self.ledger.receipt("one")
        self.assertEqual(receipt["computed_micros"], 20)
        self.assertEqual(receipt["reported_micros"], 17)
        self.assertEqual(receipt["run_id"], "run-5")
        self.assertEqual(receipt["latency_ms"], 115)
        self.assertEqual(self.ledger.summary()["reported_calls"], 1)
        self.assertEqual(self.ledger.summary()["spent_micros"], 17)

    def test_invalid_inputs_fail_without_losing_holds(self):
        for invalid in (False, -1, 3.14, "42", 2**63):
            with self.subTest(invalid=invalid), self.assertRaises(BudgetError):
                self.reserve(input_tokens=invalid)
        for invalid in (0, True, -1):
            with self.assertRaises(BudgetError):
                self.reserve(input_micros_per_million=invalid)
        with self.assertRaises(BudgetError):
            self.reserve("not an opaque ID")
        with self.assertRaises(BudgetError):
            UsageLedger(self.path, api_enabled="false")
        self.reserve()
        self.ledger.mark_unknown("one")
        for bad in ({"cached_input_tokens": 8}, {"reported_micros": -2}, {"tool_micros": 0.3}):
            with self.assertRaises(BudgetError):
                self.ledger.reconcile("one", input_tokens=7, output_tokens=4, **bad)
        self.assertEqual(self.ledger.summary()["held_micros"], 50)

    def test_concurrent_clients_cannot_overspend_or_double_dispatch(self):
        ready = Barrier(6)

        def try_call(n):
            ledger = UsageLedger(self.path, api_enabled=True, token_limit=30, budget_micros=50)
            ready.wait(timeout=5)
            try:
                self.reserve(str(n), ledger=ledger)
            except BudgetError:
                return False
            return True

        with ThreadPoolExecutor(max_workers=6) as pool:
            self.assertEqual(sum(pool.map(try_call, range(6))), 1)
        call_id = self.ledger.pending()[0]["call_id"]

        def try_dispatch(_):
            ready.wait(timeout=5)
            try:
                UsageLedger(self.path, **self.policy).begin_dispatch(call_id)
            except BudgetError:
                return False
            return True

        with ThreadPoolExecutor(max_workers=6) as pool:
            self.assertEqual(sum(pool.map(try_dispatch, range(6))), 1)
        self.assertEqual(self.ledger.summary()["unknown_calls"], 1)

    def test_unreadable_ledger_is_not_silently_reset(self):
        self.path.write_bytes(b"not a database")
        with self.assertRaises(sqlite3.DatabaseError):
            self.ledger.summary()
        with self.assertRaises(sqlite3.DatabaseError):
            self.reserve()
        self.assertEqual(self.path.read_bytes(), b"not a database")


if __name__ == "__main__":
    unittest.main()

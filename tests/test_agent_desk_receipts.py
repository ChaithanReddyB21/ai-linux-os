"""Exercise the real broker and Workbench status projection, never guest I/O."""
import http.client
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread
from unittest import TestCase

from aios.agent_desk import AgentDesk, DeskError, GuestInput, Viewport
from aios.service import LocalService
from aios.workbench import make_server


class Adapter:
    guest_only = True

    def __init__(self):
        self.effect = Event()
        self.ack = Event()
        self.effects = 0
        self.cancel = None

    def open(self, deadline, cancel):
        return Viewport(100, 100)

    def fence(self, epoch, owner, expiry, deadline, cancel):
        return True

    def send(self, epoch, event, deadline, cancel):
        # Only touch a fixture counter. Simulate losing the reply AFTER an
        # action has happened, rather than simply sleeping before the action.
        self.effects += 1
        self.cancel = cancel
        self.effect.set()
        self.ack.wait(2)
        return True

    def close(self, deadline):
        return True


class ReceiptTests(TestCase):
    def start(self):
        adapter = Adapter()
        desk = AgentDesk(adapter, timeout=1)
        self.addCleanup(desk.stop)
        self.addCleanup(adapter.ack.set)
        desk.start()
        return adapter, desk, desk.grant_agent()

    def pending(self, adapter, desk, lease):
        errors = []
        def target():
            try:
                desk.send(lease, GuestInput(1, "tab"))
            except DeskError as exc:
                errors.append(str(exc))
        worker = Thread(target=target, daemon=True)
        worker.start()
        self.assertTrue(adapter.effect.wait(1))
        return worker, errors

    def test_stop_after_effect_never_claims_undo_or_replays(self):
        adapter, desk, lease = self.start()
        worker, errors = self.pending(adapter, desk, lease)
        self.assertEqual(desk.status()["last_input_outcome"], "awaiting_ack")
        stopped = desk.stop()
        self.assertEqual(stopped["state"], "stopped")  # locally revoked
        self.assertEqual(stopped["channel_evidence"], "close_acknowledged")
        self.assertEqual(stopped["last_input_outcome"], "unconfirmed")
        self.assertEqual(stopped["unconfirmed_input_count"], 1)
        self.assertIsNone(stopped["guest_running"])
        self.assertEqual(stopped["owner_scope"], "local_control_lease")
        self.assertIn("may already have reached", stopped["reason"])
        adapter.ack.set()
        worker.join(2)
        self.assertFalse(worker.is_alive())
        self.assertTrue(errors)
        self.assertEqual(adapter.effects, 1)
        self.assertEqual(stopped, desk.stop())  # duplicate Stop and late ACK

    def test_uncertainty_survives_takeover_and_later_success(self):
        adapter, desk, lease = self.start()
        worker, errors = self.pending(adapter, desk, lease)
        # Release the blocked test adapter only once the takeover revokes the lease.
        revoked = adapter.cancel
        def unlock():
            if revoked.wait(2):
                adapter.ack.set()
        Thread(target=unlock, daemon=True).start()
        human = desk.takeover()
        worker.join(2)
        self.assertFalse(worker.is_alive())
        self.assertTrue(errors)
        self.assertEqual(desk.status()["owner"], "human")
        self.assertEqual(desk.status()["last_input_outcome"], "unconfirmed")
        self.assertRaises(DeskError, desk.send, lease, GuestInput(2, "down"))
        desk.send(human, GuestInput(2, "up"))
        state = desk.status()
        self.assertEqual((state["last_input_outcome"], state["unconfirmed_input_count"]),
                         ("confirmed", 1))
        self.assertEqual(adapter.effects, 2)
        self.assertIn("Do not retry", state["reason"])

    def test_explicit_nonack_after_handoff_and_failed_close_are_separate(self):
        adapter, desk, lease = self.start()
        adapter.send = lambda *args: False
        adapter.close = lambda *args: False
        self.assertRaises(DeskError, desk.send, lease, GuestInput(1, "escape"))
        state = desk.status()
        self.assertEqual(state["state"], "fault")
        self.assertIsNone(state["connected"])
        self.assertEqual(state["last_input_outcome"], "unconfirmed")
        self.assertEqual(state["channel_evidence"], "close_unconfirmed")
        self.assertEqual(state["unconfirmed_input_count"], 1)
        for secret in ("frame_id", "escape", "expires_at"):
            self.assertNotIn(secret, json.dumps(state))

    def test_workbench_reads_uncertainty_on_loopback_without_adding_controls(self):
        adapter, desk, lease = self.start()
        worker, errors = self.pending(adapter, desk, lease)
        adapter.close = lambda deadline: False
        desk.stop()
        adapter.ack.set()
        worker.join(2)
        self.assertTrue(errors)
        with TemporaryDirectory() as folder:
            service = LocalService(Path(folder))
            self.assertEqual(service.project_status()["agent"]["channel_evidence"], "not_configured")
            service.desk = desk
            ui = Path(__file__).resolve().parents[1] / "ui"
            with make_server(ui, service.project_status) as server:
                thread = Thread(target=server.handle_request, daemon=True)
                thread.start()
                conn = http.client.HTTPConnection(*server.server_address, timeout=2)
                try:
                    conn.request("GET", "/api/status")
                    response = conn.getresponse()
                    self.assertEqual(response.status, 200)
                    body = json.load(response)
                    self.assertEqual(body["agent"], desk.status())
                    self.assertIsNone(body["agent"]["connected"])
                    self.assertEqual(body["agent"]["owner"], "none")
                finally:
                    conn.close()
                    thread.join(2)
                self.assertFalse(thread.is_alive())

    def test_stop_before_backend_handoff_has_no_unknown_guest_effect(self):
        # Suspend only the worker trampoline before dispatch, not stop/close.
        # This deterministically exercises the admitted-but-not-handed-off race.
        from aios import agent_desk
        from unittest.mock import patch
        adapter, desk, lease = self.start()
        started, go = Event(), Event()
        bounded = agent_desk._bounded
        def hold(call, deadline):
            if not started.is_set():
                started.set()
                go.wait(2)
            return bounded(call, deadline)
        errors = []
        def send():
            try:
                desk.send(lease, GuestInput(1, "up"))
            except DeskError as exc:
                errors.append(str(exc))
        with patch.object(agent_desk, "_bounded", hold):
            worker = Thread(target=send, daemon=True)
            worker.start()
            try:
                self.assertTrue(started.wait(1))
                self.assertEqual(desk.status()["last_input_outcome"], "admitted")
                status = desk.stop()
            finally:
                go.set()
                worker.join(2)
            self.assertFalse(worker.is_alive())
            self.assertTrue(errors)
            self.assertEqual(status["last_input_outcome"], "not_dispatched")
            self.assertEqual(status["unconfirmed_input_count"], 0)
            self.assertEqual(desk.status(), status)
            self.assertEqual(adapter.effects, 0)

    def test_never_opened_or_rejected_input_does_not_become_uncertain(self):
        adapter = Adapter()
        self.assertEqual(AgentDesk(adapter).stop()["channel_evidence"], "never_opened")
        desk = AgentDesk(adapter)
        self.addCleanup(desk.stop)
        desk.start()
        lease = desk.grant_agent()
        self.assertRaises(DeskError, desk.send, lease, GuestInput(0, "tab"))
        self.assertEqual(desk.status()["last_input_outcome"], "none")
        self.assertEqual(desk.stop()["unconfirmed_input_count"], 0)

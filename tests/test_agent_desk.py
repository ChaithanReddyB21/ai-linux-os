"""No VM, network, host screen, keyboard, or mouse is used in these tests."""
import json
import threading
import unittest
from dataclasses import replace
from time import monotonic
from unittest.mock import patch

from aios.agent_desk import AgentDesk, DeskError, GuestInput, Viewport


class FakeGuest:
    guest_only = True

    def __init__(self):
        self.epoch = 0
        self.inputs = []
        self.closes = 0
        self.closed = threading.Event()

    def open(self, deadline, cancelled):
        return Viewport(800, 600)

    def fence(self, epoch, owner, expires_at, deadline, cancelled):
        if self.closed.is_set() or cancelled.is_set() or epoch <= self.epoch:
            return False
        self.epoch = epoch
        self.expires_at = expires_at
        return True

    def send(self, epoch, event, deadline, cancelled):
        if (cancelled.is_set() or self.closed.is_set() or self.epoch != epoch
                or monotonic() >= min(deadline, self.expires_at)):
            return False
        self.inputs.append((epoch, event))
        return True

    def close(self, deadline):
        self.closes += 1
        self.closed.set()
        return True


class AgentDeskTest(unittest.TestCase):
    def create(self, timeout=1.0):
        guest = FakeGuest()
        desk = AgentDesk(guest, timeout=timeout)
        self.addCleanup(desk.stop)
        return desk, guest

    def pending(self, func, *args):
        outcome = []

        def run():
            try:
                outcome.append(func(*args))
            except DeskError:
                outcome.append("revoked")

        thread = threading.Thread(target=run, daemon=True)
        thread.start()

        def finish():
            thread.join(2)
            self.assertFalse(thread.is_alive(), "Worker did not finish")
            self.assertEqual(outcome, ["revoked"])

        return finish

    def test_unavailable_by_default_even_after_stop(self):
        desk = AgentDesk()
        state = json.loads(json.dumps(desk.status()))
        self.assertFalse(state["available"])
        self.assertFalse(state["connected"])
        self.assertEqual(state["state"], "unavailable")
        self.assertEqual(state, desk.stop())
        for action in (desk.start, desk.takeover, desk.grant_agent, desk.release):
            self.assertRaises(DeskError, action)
        self.assertRaises(DeskError, desk.send, None, GuestInput(1, "tab"))

    def test_refuses_unmarked_or_non_guest_adapter(self):
        self.assertRaises(DeskError, AgentDesk, object())
        for mark in (False, "yes", 1):
            guest = FakeGuest()
            guest.guest_only = mark
            self.assertRaises(DeskError, AgentDesk, guest)

    def test_start_once_and_stop_is_terminal(self):
        desk, guest = self.create()
        self.assertRaises(DeskError, desk.grant_agent)
        self.assertEqual(desk.start()["state"], "ready")
        self.assertRaises(DeskError, desk.start)
        lease = desk.grant_agent()
        self.assertEqual(desk.status()["owner"], "agent")
        self.assertRaises(DeskError, desk.grant_agent)
        self.assertEqual(desk.stop()["state"], "stopped")
        self.assertEqual(desk.stop()["owner"], "none")
        self.assertEqual(guest.closes, 1)
        self.assertRaises(DeskError, desk.send, lease, GuestInput(1, "tab"))
        self.assertRaises(DeskError, desk.start)

    def test_invalid_handshake_closes_channel(self):
        for bad in (None, True, Viewport(0, 500), Viewport(True, 500), Viewport(20000, 2)):
            desk, guest = self.create()
            guest.open = lambda d, c: bad
            self.assertRaises(DeskError, desk.start)
            self.assertEqual(desk.status()["state"], "fault")
            self.assertEqual(guest.closes, 1)

    def test_lease_is_local_and_identity_based(self):
        desk, guest = self.create()
        other, _ = self.create()
        desk.start()
        other.start()
        lease = desk.grant_agent()
        for foreign in (replace(lease), other.grant_agent(), None, object()):
            self.assertRaises(DeskError, desk.send, foreign, GuestInput(1, "up"))
        self.assertNotIn("expires_at", json.dumps(desk.status()))
        self.assertEqual(guest.inputs, [])

    def test_expiration_and_duration_rejection(self):
        desk, guest = self.create()
        desk.start()
        for ttl in (0, -1, 121, True, "2", float("inf"), float("nan"), 10**1000):
            self.assertRaises(DeskError, desk.grant_agent, ttl)
        lease = desk.grant_agent(10)
        with patch("aios.agent_desk.monotonic", return_value=lease.expires_at):
            self.assertRaises(DeskError, desk.send, lease, GuestInput(1, "tab"))
            self.assertEqual(desk.status()["owner"], "none")
            self.assertGreater(desk.status()["epoch"], lease.epoch)
        self.assertEqual(guest.inputs, [])
        self.assertGreater(desk.grant_agent().epoch, lease.epoch)

    def test_takeover_fences_both_directions(self):
        desk, guest = self.create()
        desk.start()
        old = desk.grant_agent()
        desk.send(old, GuestInput(1, "tab"))
        human = desk.takeover()
        self.assertEqual(desk.status()["owner"], "human")
        self.assertRaises(DeskError, desk.grant_agent)
        self.assertRaises(DeskError, desk.send, old, GuestInput(2, "tab"))
        # Even the current human lease cannot replay the prior epoch's frame.
        with self.assertRaisesRegex(DeskError, "stale frame"):
            desk.send(human, GuestInput(1, "escape"))
        desk.send(human, GuestInput(2, "escape"))
        desk.release()
        new = desk.grant_agent()
        self.assertRaises(DeskError, desk.send, human, GuestInput(3, "tab"))
        desk.send(new, GuestInput(3, "click", 799, 599))
        self.assertEqual([e for e, _ in guest.inputs], [old.epoch, human.epoch, new.epoch])

    def test_frame_replay_and_invalid_input_are_local_denials(self):
        desk, guest = self.create()
        desk.start()
        lease = desk.grant_agent()
        desk.send(lease, GuestInput(5, "click", 0, 0))
        bad = [
            GuestInput(5, "tab"), GuestInput(2, "up"), GuestInput(True, "down"),
            GuestInput(6, "click", 0, 600), GuestInput(6, "click", 800, 0),
            GuestInput(6, "click", True, 0), GuestInput(6, "click", -1, 300),
            GuestInput(6, "click"), GuestInput(6, "tab", 1, 2),
            GuestInput(6, "shell"), GuestInput(2**63, "tab"), {"kind": "tab"},
        ]
        for event in bad:
            self.assertRaises(DeskError, desk.send, lease, event)
        desk.send(lease, GuestInput(6, "down"))
        self.assertEqual(len(guest.inputs), 2)

    def test_takeover_interrupts_pending_input_and_never_queues_another(self):
        desk, guest = self.create()
        desk.start()
        agent = desk.grant_agent()
        active = threading.Event()
        original = guest.send

        def wait_for_revoke(epoch, event, deadline, cancelled):
            active.set()
            cancelled.wait(2)
            return original(epoch, event, deadline, cancelled)

        guest.send = wait_for_revoke
        finish = self.pending(desk.send, agent, GuestInput(1, "tab"))
        self.assertTrue(active.wait(1))
        self.assertRaises(DeskError, desk.send, agent, GuestInput(2, "up"))
        human = desk.takeover()
        finish()
        self.assertEqual(guest.inputs, [])
        guest.send = original
        desk.send(human, GuestInput(3, "tab"))
        self.assertEqual(guest.inputs[0][0], human.epoch)

    def test_release_during_blocked_input_requires_a_fresh_grant(self):
        desk, guest = self.create(timeout=2)
        desk.start()
        agent = desk.grant_agent()
        active = threading.Event()
        original_send = guest.send
        original_fence = guest.fence
        dispatch = []

        def blocked_send(epoch, event, deadline, cancelled):
            dispatch.append(("send", epoch, event.frame_id))
            active.set()
            if not cancelled.wait(3):
                return False
            original_send(epoch, event, deadline, cancelled)
            return True  # The broker must still deny a stale ACK.

        def traced_fence(epoch, owner, expiry, deadline, cancelled):
            dispatch.append(("fence", epoch, owner))
            return original_fence(epoch, owner, expiry, deadline, cancelled)

        guest.send, guest.fence = blocked_send, traced_fence
        finish = self.pending(desk.send, agent, GuestInput(1, "tab"))
        self.assertTrue(active.wait(1))
        desk.release()
        finish()
        paused = desk.status()
        self.assertEqual((paused["state"], paused["owner"]), ("ready", "none"))
        self.assertGreater(paused["epoch"], agent.epoch)
        self.assertRaises(DeskError, desk.send, agent, GuestInput(2, "up"))
        self.assertEqual(dispatch, [("send", agent.epoch, 1), ("fence", paused["epoch"], "none")])
        self.assertEqual(guest.inputs, [])
        self.assertEqual(guest.closes, 0)

        guest.send = original_send
        resumed = desk.grant_agent()
        self.assertGreater(resumed.epoch, paused["epoch"])
        self.assertRaises(DeskError, desk.send, agent, GuestInput(2, "up"))
        desk.send(resumed, GuestInput(2, "up"))
        self.assertEqual(guest.inputs, [(resumed.epoch, GuestInput(2, "up"))])

    def test_stop_aborts_blocked_input_without_waiting_for_its_ack(self):
        desk, guest = self.create(timeout=2)
        desk.start()
        agent = desk.grant_agent()
        active = threading.Event()
        allow_reply = threading.Event()
        self.addCleanup(allow_reply.set)
        dispatch = []
        final_write = []
        original_send = guest.send

        def blocked_send(epoch, event, deadline, cancelled):
            dispatch.append((epoch, event))
            active.set()
            if not allow_reply.wait(3):
                return False
            final_write.append((cancelled.is_set(), guest.closed.is_set()))
            original_send(epoch, event, deadline, cancelled)
            return True  # A stale positive ACK still cannot revive the send.

        guest.send = blocked_send
        finish = self.pending(desk.send, agent, GuestInput(1, "tab"))
        self.assertTrue(active.wait(1))
        try:
            stopped = desk.stop()
            self.assertEqual((stopped["state"], stopped["owner"]), ("stopped", "none"))
            self.assertTrue(guest.closed.is_set(), "Stop queued behind a blocked send")
            self.assertEqual(final_write, [], "The adapter replied before Stop returned")
            self.assertRaises(DeskError, desk.send, agent, GuestInput(2, "tab"))
            self.assertRaises(DeskError, desk.takeover)
        finally:
            allow_reply.set()
        finish()
        self.assertEqual(final_write, [(True, True)])
        self.assertEqual(dispatch, [(agent.epoch, GuestInput(1, "tab"))])
        self.assertEqual(guest.inputs, [])
        self.assertEqual(desk.status(), stopped)
        self.assertEqual(guest.closes, 1)

    def test_stop_during_open_or_transfer_cannot_be_undone_by_late_reply(self):
        for phase in ("open", "fence"):
            desk, guest = self.create()
            active = threading.Event()

            def delayed(*args):
                active.set()
                guest.closed.wait(2)
                return Viewport(800, 600) if phase == "open" else True

            setattr(guest, phase, delayed)
            if phase == "fence":
                desk.start()
            finish = self.pending(desk.start if phase == "open" else desk.takeover)
            self.assertTrue(active.wait(1))
            self.assertEqual(desk.stop()["state"], "stopped")
            finish()
            self.assertEqual(desk.status()["owner"], "none")
            self.assertEqual(guest.closes, 1)

    def test_unknown_send_result_is_not_retried(self):
        desk, guest = self.create()
        desk.start()
        lease = desk.grant_agent()
        guest.send = lambda *args: 1  # not an explicit ACK
        self.assertRaises(DeskError, desk.send, lease, GuestInput(1, "up"))
        self.assertEqual(desk.status()["state"], "fault")
        self.assertRaises(DeskError, desk.grant_agent)
        self.assertEqual(guest.closes, 1)

    def test_failed_transfer_cannot_restore_prior_controller_or_expose_errors(self):
        desk, guest = self.create()
        desk.start()
        lease = desk.grant_agent()

        def fail(*args):
            raise OSError("private-transport-details")

        guest.fence = fail
        with self.assertRaises(DeskError) as failure:
            desk.takeover()
        self.assertNotIn("private-transport-details", str(failure.exception))
        self.assertNotIn("private-transport-details", json.dumps(desk.status()))
        self.assertEqual(desk.status()["owner"], "none")
        self.assertRaises(DeskError, desk.send, lease, GuestInput(2, "tab"))

    def test_timeout_bounds_wait_and_closes_channel(self):
        desk, guest = self.create(timeout=0.15)
        desk.start()
        lease = desk.grant_agent()
        guest.send = lambda *args: guest.closed.wait(3)
        start = monotonic()
        self.assertRaises(DeskError, desk.send, lease, GuestInput(1, "tab"))
        self.assertLess(monotonic() - start, 2)
        self.assertEqual(desk.status()["state"], "fault")
        self.assertTrue(guest.closed.is_set())

    def test_shutdown_failure_does_not_claim_guest_stopped(self):
        desk, guest = self.create()
        desk.start()
        desk.grant_agent()
        guest.close = lambda deadline: False
        state = desk.stop()
        self.assertEqual(state["state"], "fault")
        self.assertIn("unconfirmed", state["reason"])
        self.assertEqual(state["owner"], "none")
        self.assertEqual(state, desk.stop())


if __name__ == "__main__":
    unittest.main()

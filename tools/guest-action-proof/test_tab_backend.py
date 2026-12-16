"""In-memory send/fence tests; no socketpair, QEMU or unrelated process launched."""
import json
import threading
from types import SimpleNamespace
from unittest import TestCase,main
from unittest.mock import Mock
from aios.agent_desk import GuestInput,Viewport
import tab_backend as b

def check_fixture(condition):
    if not condition:
        raise AssertionError("mock Tab fixture invariant failed")


class Fixture:
    def __init__(self):
        self.peer=object()
        self.cancel=threading.Event()
        self.t=100.0
        self.inflight=[]
        self.permit=None
        self.port=Mock()
        self.port.write_tab_now.return_value=len(b._TAB)
        self.port.quiescent.return_value=True
        self.port.abort.return_value=True
        self.port.read_tab_ack.return_value=b.TabAck(self.peer,"dusk-tab-once",True)
        self.port.read_witness.side_effect=self.next_witness
        self.backend=b.TabOnlyBackend(self.port,self.peer,now=lambda:self.t)

    def next_witness(self,deadline,cancel):
        check_fixture(not cancel.is_set() and self.t<deadline)
        return self.inflight.pop(0)

    def frame(self,seq,state="READY",offset=0,peer=None,geometry=(1024,768)):
        self.inflight.append(b.FrameWitness(self.peer if peer is None else peer,
                              seq,self.t+offset,*geometry,state))

    def open(self):
        self.frame(1)
        check_fixture(self.backend.open(104,self.cancel)==Viewport(1024,768))

    def start(self):
        self.open()
        check_fixture(self.backend.fence(2,"human",105,104,self.cancel))
        self.frame(2)
        self.permit=self.backend.observe(2,104,self.cancel)
        check_fixture(self.permit==GuestInput(2,"tab"))

    def ack(self):
        self.t+=0.05
        self.frame(3,"TABBED")
        return b.TabAck(self.peer,"dusk-tab-once",True)

    def send(self,seq=None,epoch=2,event=None):
        if event is None:
            event=self.permit if seq is None else GuestInput(seq,"tab")
        return self.backend.send(epoch,event,104,self.cancel)


class TestPrivateTab(TestCase):
    def test_wire_is_one_fixed_guest_pair_and_one_nonblocking_attempt(self):
        record=json.loads(b._TAB)
        self.assertEqual(record,{"execute":"input-send-event","arguments":{"device":"dusk-screen","head":0,"events":[
            {"type":"key","data":{"down":True,"key":{"type":"qcode","data":"tab"}}},
            {"type":"key","data":{"down":False,"key":{"type":"qcode","data":"tab"}}}]},"id":"dusk-tab-once"})
        self.assertEqual(b._TAB.count(b"\n"),1)
        fd=Mock()
        fd.send.return_value=7
        self.assertEqual(b.InheritedUnixTabWriter.write_tab_now(SimpleNamespace(_socket=fd)),7)
        fd.send.assert_called_once_with(b._TAB,b.socket.MSG_DONTWAIT|b.socket.MSG_NOSIGNAL)

    def test_one_tab_requires_fresh_guest_witness_and_replay_is_denied(self):
        f=Fixture()
        f.start()
        f.port.read_tab_ack.side_effect=lambda *args:f.ack()
        self.assertTrue(f.send())
        self.assertFalse(f.send(3))
        f.port.write_tab_now.assert_called_once()
        self.assertTrue(f.backend.fence(3,"none",105,104,f.cancel))
        self.assertFalse(f.send(3,epoch=3))
        self.assertTrue(f.backend.close(104))
        self.assertTrue(f.backend.close(104))
        f.port.abort.assert_called_once()

    def test_closed_guest_receipts_do_not_enter_healthy_replacement(self):
        from test_witness_coordinator import Contract,DONE,READY,exact_ack,frame
        from witness_coordinator import Refused

        old=Contract()
        old.arm()
        dispatch=Mock()
        dispatch(old.claim())
        old_action_ack=old.ack()
        old_ticket=old.w.issue(*old.caps)
        old.clock.bump()
        old_capture_ack=exact_ack(old_ticket)
        pixels=frame(1)
        old_frame=old.w.accept(old_ticket,old_capture_ack,pixels,DONE,*old.caps)
        self.assertTrue(old.w.verified(old_action_ack.peer))
        self.assertIs(old_frame.peer,old_action_ack.peer)
        old.w.abort(old_frame.peer)
        with self.assertRaises(Refused):
            old.w.verified(old_frame.peer)
        dispatch.assert_called_once_with("tab")

        new=Contract()
        new.clock.t=old.clock()
        new.begin()
        active_ticket=new.w.issue(*new.caps)
        self.assertIsNot(old_frame.peer,new.peer)
        self.assertLess(new.clock()/1_000_000_000-old_frame.captured_at,0.01)

        # Keep the original identity and the new guest's otherwise-valid lease.
        # Rejection later in either admission path would destroy active_ticket.
        with self.assertRaises(Refused):
            new.w.confirm_ack({"id":old_action_ack.request_id,"return":{}},
                              old_action_ack.peer,new.lease,new.caps[2],True)
        with self.assertRaises(Refused):
            new.w.accept(old_ticket,old_capture_ack,pixels,DONE,
                         old_frame.peer,new.lease,new.caps[2])

        healthy=new.w.accept(active_ticket,exact_ack(active_ticket),frame(0),READY,*new.caps)
        self.assertEqual(healthy.state,"READY")
        self.assertIs(healthy.peer,new.peer)
        self.assertFalse(new.w.verified(new.peer))

        port=Mock()
        port.read_witness.return_value=new.first
        backend=b.TabOnlyBackend(port,new.peer,now=lambda:new.clock()/1_000_000_000)
        self.assertEqual(backend.open(4,threading.Event()),Viewport(800,540))
        self.assertFalse(backend.send(2,GuestInput(old_frame.frame_id,"tab"),4,threading.Event()))
        port.write_tab_now.assert_not_called()

    def test_equal_epoch_and_frame_do_not_retarget_a_queued_action(self):
        old=Fixture()
        old.start()
        queued=old.permit
        self.assertTrue(old.backend.close(104))
        new=Fixture()
        new.start()
        new.port.read_tab_ack.side_effect=lambda *_:new.ack()
        self.assertIsNot(new.peer,old.peer)
        self.assertEqual(queued,new.permit)
        self.assertIsNot(queued,new.permit)
        for event in (queued,GuestInput(new.permit.frame_id,"tab")):
            self.assertFalse(new.send(event=event))
        old.port.write_tab_now.assert_not_called()
        new.port.write_tab_now.assert_not_called()
        new.port.read_tab_ack.assert_not_called()
        self.assertTrue(new.send(event=new.permit))
        self.assertFalse(new.send(event=new.permit))
        new.port.write_tab_now.assert_called_once()

    def test_broker_retains_original_permit_and_rejects_replaced_lease(self):
        from aios.agent_desk import AgentDesk,DeskError
        from time import monotonic

        def arm():
            port=Mock()
            peer=object()
            frames=iter(((1,"READY"),(2,"READY"),(3,"TABBED")))
            def read(*_):
                seq,state=next(frames)
                return b.FrameWitness(peer,seq,monotonic(),1024,768,state)
            port.read_witness.side_effect=read
            port.quiescent.return_value=port.abort.return_value=True
            port.write_tab_now.return_value=len(b._TAB)
            port.read_tab_ack.return_value=b.TabAck(peer,"dusk-tab-once",True)
            backend=b.TabOnlyBackend(port,peer)
            desk=AgentDesk(backend)
            self.addCleanup(desk.stop)
            desk.start()
            lease=desk.takeover()
            event=backend.observe(lease.epoch,monotonic()+2,threading.Event())
            self.assertEqual(event,GuestInput(2,"tab"))
            return desk,port,lease,event

        old,old_port,old_lease,queued=arm()
        self.assertEqual(old.stop()["state"],"stopped")
        new,port,lease,permit=arm()
        self.assertEqual(old_lease.epoch,lease.epoch)
        self.assertEqual(queued,permit)
        with self.assertRaises(DeskError):
            new.send(old_lease,queued)
        old_port.write_tab_now.assert_not_called()
        port.write_tab_now.assert_not_called()
        new.send(lease,permit)
        port.write_tab_now.assert_called_once()
        self.assertEqual(new.stop()["state"],"stopped")

    def test_no_agent_or_unowned_or_stale_epoch_actions(self):
        f=Fixture()
        f.open()
        self.assertFalse(f.backend.observe(1,104,f.cancel))
        self.assertFalse(f.send(2))
        self.assertFalse(f.backend.fence(2,"agent",105,104,f.cancel))
        self.assertFalse(f.backend.fence(3,"human",105,104,f.cancel))
        f.port.write_tab_now.assert_not_called()

    def test_fence_disarms_old_observation_and_never_grants_on_ambiguous_drain(self):
        f=Fixture()
        f.start()
        self.assertTrue(f.backend.fence(3,"none",105,104,f.cancel))
        self.assertFalse(f.send(2,epoch=2))
        self.assertFalse(f.send(2,epoch=3))
        self.assertTrue(f.backend.fence(4,"human",105,104,f.cancel))
        self.assertFalse(f.send(2,epoch=4))
        f.frame(3)
        self.assertEqual(f.backend.observe(4,104,f.cancel),GuestInput(3,"tab"))
        self.assertFalse(f.send(2,epoch=4))
        self.assertFalse(f.backend.fence(4,"human",105,104,f.cancel))
        f.port.quiescent.return_value=1
        self.assertFalse(f.backend.fence(5,"human",105,104,f.cancel))
        self.assertFalse(f.send(3,epoch=5))
        f.port.write_tab_now.assert_not_called()

    def test_unsupported_coordinates_stale_epoch_and_stale_frame_before_write(self):
        f=Fixture()
        f.start()
        for args in (dict(event=GuestInput(2,"escape")),dict(event=GuestInput(2,"tab",8)),
                     dict(event=GuestInput(True,"tab")),dict(epoch=True),dict(seq=3)):
            self.assertFalse(f.send(**args))
        f.t=102.01
        self.assertFalse(f.send())
        f.cancel.set()
        self.assertFalse(f.send())
        f.port.write_tab_now.assert_not_called()

    def test_expired_at_final_boundary_not_dispatched(self):
        f=Fixture()
        f.start()
        times=iter([100.0,100.0,105.0])
        f.backend._now=lambda:next(times)
        self.assertFalse(f.send())
        f.port.write_tab_now.assert_not_called()

    def test_cancellation_in_last_check_prevents_write(self):
        f=Fixture()
        f.start()
        times=iter([100.0,100.0,100.1])
        def clock():
            t=next(times)
            if t==100.1:
                f.cancel.set()
            return t
        f.backend._now=clock
        self.assertFalse(f.send())
        f.port.write_tab_now.assert_not_called()

    def test_partial_external_cancellation_and_unknown_write_are_never_retried(self):
        for count in (0,3,True,10**9,OSError("PRIVATE")):
            f=Fixture()
            f.start()
            if isinstance(count,Exception):
                f.port.write_tab_now.side_effect=count
            else:
                f.port.write_tab_now.return_value=count
            self.assertFalse(f.send())
            self.assertFalse(f.send())
            f.port.read_tab_ack.assert_not_called()
            f.port.write_tab_now.assert_called_once()

    def test_ambiguous_ack_does_not_retry_or_take_witness(self):
        for ack in (True,b.TabAck(object(),"dusk-tab-once",True),b.TabAck(None,"wrong",True),
                    b.TabAck(None,"wrong",False),TimeoutError("PRIVATE")):
            f=Fixture()
            f.start()
            if isinstance(ack,Exception):
                f.port.read_tab_ack.side_effect=ack
            else:
                f.port.read_tab_ack.return_value=ack
            self.assertFalse(f.send())
            self.assertEqual(f.port.read_witness.call_count,2)
            self.assertFalse(f.send())
            f.port.write_tab_now.assert_called_once()

    def test_fresh_capture_must_be_authoritative_new_peer_state_and_time_bound(self):
        for name in ("oldid","wrongstate","oldtime","samewrite","future","wrongsize","wrongpeer","late"):
            f=Fixture()
            f.start()
            def ack(*_):
                f.t=104.1 if name=="late" else 100.05
                f.frame(2 if name=="oldid" else 3,"READY" if name=="wrongstate" else "TABBED",
                        -0.5 if name=="oldtime" else -0.05 if name=="samewrite" else
                        0.5 if name=="future" else 0,peer=object() if name=="wrongpeer" else None,
                        geometry=(1280,720) if name=="wrongsize" else (1024,768))
                return f.port.read_tab_ack.return_value
            f.port.read_tab_ack.side_effect=ack
            self.assertFalse(f.send(),name)
            self.assertFalse(f.send())
            f.port.write_tab_now.assert_called_once()

    def test_pending_witness_fence_fails_closed_without_grant_or_wait(self):
        f=Fixture()
        f.start()
        entered,released=threading.Event(),threading.Event()
        def ack(deadline,cancel):
            entered.set()
            check_fixture(released.wait(2))
            check_fixture(cancel.is_set())
            return b.TabAck(f.peer,"dusk-tab-once",True)
        f.port.read_tab_ack.side_effect=ack
        outcome=[]
        t=threading.Thread(target=lambda:outcome.append(f.send()),daemon=True)
        t.start()
        try:
            self.assertTrue(entered.wait(1))
            self.assertFalse(f.backend.fence(3,"human",105,104,f.cancel))
            self.assertFalse(f.backend.fence(4,"human",105,104,f.cancel))
            self.assertTrue(f.backend.close(104))
            f.port.abort.assert_called_once()
        finally:
            released.set()
            t.join(1)
        self.assertEqual(outcome,[False])
        f.port.write_tab_now.assert_called_once()

    def test_pending_open_cannot_resurrect_after_stop_and_no_uncertainty_retry(self):
        f=Fixture()
        f.frame(1)
        def abort(deadline):
            return False
        def read(deadline,cancel):
            self.assertFalse(f.backend.close(104))
            self.assertTrue(cancel.is_set())
            return f.inflight[0]
        f.port.abort.side_effect=abort
        f.port.read_witness.side_effect=read
        with self.assertRaises(ValueError):
            f.backend.open(104,f.cancel)
        self.assertFalse(f.backend.close(104))
        f.port.abort.assert_called_once()
        f.port.write_tab_now.assert_not_called()

if __name__=="__main__":
    main()


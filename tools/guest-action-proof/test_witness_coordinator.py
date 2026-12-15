"""Pure state + P6 tests. No sockets, real desktop/UI, or VM."""
from functools import lru_cache
from pathlib import Path
from threading import Event
from types import ModuleType
import hashlib
import os
import unittest

from test_guest_scanout import composite
from witness_coordinator import WitnessCoordinator, Refused, fixture_state

NONCE="a"*32
READY=f"DUSK-AGENT-UI:{NONCE}:READY\r\n".encode()
DONE=READY+f"DUSK-AGENT-UI:{NONCE}:TABBED\r\n".encode()
clock_min=3_000_000_000


def patterned(body,noise=0):
    data=bytearray(body)
    header=len(b"P6\n800 540\n255\n")
    for y in range(540):
        for z in range(26,87):
            p=header+3*(y*800+z)
            data[p:p+3]=bytes(((y+z+noise)%241,(y-z)%249,(3*y+z)%223))
    return bytes(data)


@lru_cache(maxsize=6)
def frame(state,x=220,noise=0):
    return patterned(composite([(x,150,state)]),noise)


def exact_ack(ticket):
    return {"id":ticket.ack_id,"return":{}}


class Clock:
    t=clock_min
    def __call__(self): return self.t
    def bump(self,n=1_000_000): self.t+=n


class Contract:
    def __init__(self):
        self.clock,self.peer,self.owner,self.lease=Clock(),object(),object(),object()
        self.plasma=ModuleType("_stock_plasma")
        self.plasma.__file__=str((Path(__file__).resolve().parents[1] / "cloud-bootc-compose" / "plasma.py").resolve())
        raw=(Path(__file__).resolve().parents[1] / "cloud-bootc-compose" / "plasma.py").read_bytes()
        assert hashlib.sha256(raw).hexdigest()=="111d55e9ae300a28b40340a3b1885c34b77228659eb9235d75a48d035a9f9697"
        exec(compile(raw,"<pinned stock>", "exec"),vars(self.plasma))
        self.w=WitnessCoordinator(self.plasma.frame_check,nonce=NONCE,channel=self.peer,
            authority=self.owner,width=800,height=540,clock=self.clock)
        self.caps=self.peer,self.lease,2

    def begin(self):
        t=self.w.issue(self.peer)
        self.clock.bump()
        self.first=self.w.accept(t,exact_ack(t),frame(0),READY,self.peer)
        self.w.fence(*self.caps,True)

    def show(self):
        self.begin()
        t=self.w.issue(*self.caps)
        self.clock.bump()
        return self.w.accept(t,exact_ack(t),frame(0),READY,*self.caps)

    def arm(self,data=None):
        self.show()
        self.w.approve(*self.caps,self.owner)
        t=self.w.issue(*self.caps)
        self.clock.bump()
        self.latest=self.w.accept(t,exact_ack(t),frame(0) if data is None else data,READY,*self.caps)
        self.clock.bump()

    def claim(self,cancel=None):
        return self.w.claim(*self.caps,self.latest.frame_id,self.clock()+100_000_000,
                            Event() if cancel is None else cancel)

    def ack(self,correct=True,write=True):
        self.clock.bump()
        return self.w.confirm_ack({"id":"dusk-tab-once" if correct else "forged","return":{}},
                                  *self.caps,write)


class PureWitness(unittest.TestCase):
    def test_exact_real_fixture_raster_pair_after_definite_ack(self):
        f=Contract()
        f.arm()
        self.assertFalse(f.w.verified(f.peer))
        self.assertEqual(f.claim(),"tab")
        a=f.ack()
        self.assertIs(a.peer,f.peer)
        self.assertFalse(f.w.verified(f.peer))
        t=f.w.issue(*f.caps)
        self.assertNotEqual(t.ack_id,"dusk-tab-once")
        self.assertTrue(t.ack_id.startswith("dusk-ui-after-"))
        f.clock.bump()
        after=f.w.accept(t,exact_ack(t),frame(1),DONE,*f.caps)
        self.assertEqual(after.state,"TABBED")
        self.assertGreater(after.frame_id,f.latest.frame_id)
        self.assertTrue(f.w.verified(f.peer))

    def test_full_frame_change_fails_even_with_same_fixture_geometry(self):
        f=Contract()
        f.arm(data=frame(0,noise=1))
        with self.assertRaises(Refused): f.claim()
        with self.assertRaises(Refused): f.w.issue(*f.caps)

    def test_approval_is_not_implicit_or_transferable(self):
        f=Contract()
        shown=f.show()
        with self.assertRaises(Refused):
            f.w.claim(*f.caps,shown.frame_id,f.clock()+10_000_000,Event())
        f=Contract()
        f.show()
        with self.assertRaises(Refused): f.w.approve(*f.caps,object())

    def test_wrong_or_missing_after_pixel_and_serial_evidence_fails(self):
        for after,serial in [(frame(0),DONE),(frame(1,221),DONE),(frame(1),READY),
                            (frame(1),DONE+DONE),(frame(1),DONE.replace(NONCE.encode(),b"b"*32))]:
            f=Contract()
            f.arm()
            f.claim()
            f.ack()
            t=f.w.issue(*f.caps)
            f.clock.bump()
            with self.assertRaises(Refused):
                f.w.accept(t,exact_ack(t),after,serial,*f.caps)

    def test_ack_alone_never_proves_ui_and_failed_or_second_claim_cannot_progress(self):
        for case in ("wrong-id","short","second"):
            f=Contract()
            f.arm()
            f.claim()
            with self.assertRaises(Refused):
                if case=="wrong-id": f.ack(correct=False)
                elif case=="short": f.ack(write=False)
                else: f.claim()
            with self.assertRaises(Refused): f.w.issue(*f.caps)

    def test_cancel_or_fence_disarms_synthetic_tab(self):
        f=Contract()
        f.arm()
        event=Event()
        event.set()
        with self.assertRaises(Refused): f.claim(event)
        f=Contract()
        f.arm()
        another=object()
        f.w.fence(f.peer,another,3,True)
        with self.assertRaises(Refused): f.claim()

    def test_post_ack_capture_must_be_new_within_bounds(self):
        for style in ("foreign-ticket","wrong-ack","old-time"):
            f=Contract()
            f.arm()
            f.claim()
            f.ack()
            t=f.w.issue(*f.caps)
            f.clock.bump(2_010_000_000 if style=="old-time" else 1)
            a=exact_ack(t)
            if style=="wrong-ack": a["id"]="dusk-tab-once"
            if style=="foreign-ticket": t=type(t)(t.ack_id)
            with self.assertRaises(Refused): f.w.accept(t,a,frame(1),DONE,*f.caps)

    def test_ui_committed_pixels_follow_delivery_not_ack(self):
        from aios.agent_desk import GuestInput, Viewport
        from dusk_tab_ui import HEIGHT, TAB, UI, WIDTH, ints, wstring
        from tab_backend import TabOnlyBackend, _TAB

        test=self

        class Surface:
            """Fake compositor: scan out only bytes attached and committed by UI."""
            def __init__(self):
                self.ui=UI(self,NONCE,self.report)
                self.serial=b""
                self.buffers={}
                self.pool=None
                self.attached=self.callback=self.visible=None
                self.commits=0

            def report(self,line,*,flush):
                self.serial+=line.encode("ascii")+b"\n"

            def send(self,obj,op,*values,data=b"",fd=None):
                x=self.ui
                if (obj,op)==(x.SHM,0):
                    test.assertIsNotNone(fd)
                    test.assertEqual(values,(x.POOL,2*WIDTH*HEIGHT*4))
                    self.pool=os.pread(fd,values[1],0)
                    test.assertEqual(len(self.pool),values[1])
                elif (obj,op)==(x.POOL,0):
                    buffer,offset,width,height,stride,format_id=values
                    test.assertEqual((width,height,stride,format_id),(WIDTH,HEIGHT,WIDTH*4,1))
                    self.buffers[buffer]=self.pool[offset:offset+stride*height]
                elif (obj,op)==(x.SURFACE,1):
                    self.attached=self.buffers[values[0]]
                elif (obj,op)==(x.SURFACE,3):
                    test.assertIsNone(self.callback)
                    self.callback=values[0]
                elif (obj,op)==(x.SURFACE,6) and self.attached is not None:
                    test.assertIsNotNone(self.callback)
                    test.assertEqual(len(self.attached),WIDTH*HEIGHT*4)
                    self.visible,self.attached=self.attached,None
                    self.commits+=1

            def event(self,obj,op,*values):
                self.ui.event(obj,op,ints(*values))

            def displayed(self):
                callback,self.callback=self.callback,None
                test.assertIsNotNone(callback)
                self.event(callback,0,self.commits)

            def boot(self):
                x=self.ui
                x.begin()
                for i,name in enumerate(x.IDS,37):
                    x.event(x.REG,0,ints(i)+wstring(name)+ints(17))
                self.event(x.SYNC,0,0)
                self.event(x.SHM,0,1)
                self.event(x.SEAT,0,3)
                self.event(x.TOP,0,0,0,0)
                self.event(x.XDG_SURFACE,0,19)
                self.event(x.KEYBOARD,1,21,x.SURFACE,0)
                self.event(x.KEYBOARD,4,22,0,0,0,0)
                test.assertEqual(self.serial,b"")
                self.displayed()

            def deliver_tab(self):
                before=self.serial
                self.event(self.ui.KEYBOARD,3,23,1,TAB,1)
                self.event(self.ui.KEYBOARD,3,24,2,TAB,0)
                test.assertEqual(self.serial,before)
                self.displayed()

            def capture(self):
                p6=bytearray(patterned(composite([])))
                header=len(b"P6\n800 540\n255\n")
                for row in range(HEIGHT):
                    src=self.visible[row*WIDTH*4:(row+1)*WIDTH*4]
                    rgb=bytearray(WIDTH*3)
                    rgb[0::3],rgb[1::3],rgb[2::3]=src[2::4],src[1::4],src[0::4]
                    dst=header+((150+row)*800+220)*3
                    p6[dst:dst+len(rgb)]=rgb
                return bytes(p6)

        for deliver in (True,False):
            with self.subTest(deliver=deliver):
                f=Contract()
                cancel=Event()
                writes,acks,post=[],[],[]
                surface=Surface()
                surface.boot()
                self.assertEqual(surface.serial,READY.replace(b"\r\n",b"\n"))
                initial=surface.capture()

                class Port:
                    phase="open"

                    def read_witness(self,deadline,token):
                        test.assertFalse(token.is_set())
                        caps=(f.peer,) if self.phase=="open" else f.caps
                        t=f.w.issue(*caps)
                        f.clock.bump()
                        pixels=surface.capture()
                        if self.phase=="post":
                            post.append(hashlib.sha256(pixels).digest())
                        witness=f.w.accept(t,exact_ack(t),pixels,surface.serial,*caps)
                        if self.phase=="recapture":
                            self.current=witness
                        return witness

                    def quiescent(self,deadline,token):
                        return not token.is_set()

                    def write_tab_now(self):
                        self.phase="post"
                        writes.append(f.w.claim(*f.caps,self.current.frame_id,4_000_000_000,cancel))
                        if deliver:
                            surface.deliver_tab()
                        return len(_TAB)

                    def read_tab_ack(self,deadline,token):
                        f.clock.bump()
                        ack={"id":"dusk-tab-once","return":{}}
                        result=f.w.confirm_ack(ack,*f.caps,True)
                        acks.append((result.request_id,result.accepted,result.peer is f.peer))
                        return result

                    def abort(self,deadline):
                        f.w.abort(f.peer)
                        return True

                port=Port()
                backend=TabOnlyBackend(port,f.peer,now=lambda:f.clock()/1_000_000_000)
                try:
                    self.assertEqual(backend.open(4,cancel),Viewport(800,540))
                    self.assertTrue(backend.fence(2,"human",5,4,cancel))
                    f.w.fence(*f.caps,True)
                    reviewed=f.w.issue(*f.caps)
                    f.clock.bump()
                    f.w.accept(reviewed,exact_ack(reviewed),surface.capture(),surface.serial,*f.caps)
                    f.w.approve(*f.caps,f.owner)
                    port.phase="recapture"
                    ref=backend.observe(2,4,cancel)
                    f.clock.bump()
                    self.assertIs(backend.send(2,GuestInput(ref,"tab"),4,cancel),deliver)
                    self.assertEqual(writes,["tab"])
                    self.assertEqual(acks,[("dusk-tab-once",True,True)])
                    self.assertEqual(post,[hashlib.sha256(surface.capture()).digest()])
                    self.assertEqual(surface.commits,2 if deliver else 1)
                    self.assertEqual(surface.serial,(DONE if deliver else READY).replace(b"\r\n",b"\n"))
                    if deliver:
                        self.assertNotEqual(initial,surface.capture())
                        self.assertTrue(f.w.verified(f.peer))
                    else:
                        self.assertEqual(initial,surface.capture())
                        with self.assertRaises(Refused): f.w.verified(f.peer)
                finally:
                    self.assertTrue(backend.close(4))

    def test_witness_cannot_outlive_action_deadline(self):
        f=Contract()
        f.arm()
        f.claim()
        f.ack()
        t=f.w.issue(*f.caps)
        f.clock.bump(110_000_000)
        with self.assertRaises(Refused):
            f.w.accept(t,exact_ack(t),frame(1),DONE,*f.caps)

    def test_serial_bounded_exact_nonces_and_no_early_tabbbed(self):
        fixture_state(READY,NONCE,"READY")
        for raw in (DONE,READY[:-1],b"x"*65536,DONE+READY,READY.replace(NONCE.encode(),b"b"*32)):
            with self.assertRaises(Refused): fixture_state(raw,NONCE,"READY")


if __name__=="__main__":
    unittest.main()


"""Private, no I/O to simulator or monitor. Frame bytes exist only in RAM."""
from contextlib import redirect_stderr, redirect_stdout
import hashlib
import io
import re
from threading import Event, Thread
import unittest

from frame_gate import FrameGate, Refused, FRESH_NS, APPROVAL_NS

# Exact function from public d3e96bd4264e99a34d9e429ea9caaa4d2a7d8b5e.
# tools/cloud-bootc-compose/plasma.py blob d31d4bdcfcf716a089dc110fb5b9de6878bd90a2.
def need(ok, reason):
    if not ok:
        raise ValueError(reason)

def frame_check(buf):
    header = re.match(rb"P6\n([1-9]\d{1,4}) ([1-9]\d{1,4})\n255\n", buf)
    need(header, "FRAME_FORMAT")
    w, h = [int(n) for n in header.groups()]
    pixels = buf[header.end():]
    need(800 <= w <= 4096 and 540 <= h <= 2560 and len(pixels) == w*h*3, "FRAME_SIZE")
    # Reject blank output, not a substitute for a human visual review.
    sample = [pixels[idx:idx+3] for idx in range(0, len(pixels), 3*53)]
    need(len(set(sample)) >= 64, "BLANK_FRAME")
    return w, h, hashlib.sha256(buf).hexdigest()


def synthetic(w=800,h=540):
    swatches=bytes(j for i in range(251) for j in (i,(i*3)%256,(i*7)%256))
    pixels=(swatches*((3*w*h+len(swatches)-1)//len(swatches)))[:3*w*h]
    return f'P6\n{w} {h}\n255\n'.encode()+pixels

FRAME=synthetic()
ALTERED=FRAME[:-1]+bytes((FRAME[-1]^1,))


class Clock:
    value=1234
    def __call__(self):
        return self.value


class Race(unittest.TestCase):
    def setUp(self):
        self.now=Clock()
        self.channel,self.lease,self.authority=object(),object(),object()
        self.init()

    def init(self, validator=frame_check):
        self.gate=FrameGate(validator,channel=self.channel,authority=self.authority,
                            width=800,height=540,clock=self.now)
        self.gate.fence(channel=self.channel,lease=self.lease,epoch=0)

    def issue(self):
        return self.gate.issue(channel=self.channel,lease=self.lease)

    def ack(self,r,source=FRAME,ack=None):
        if ack is None:
            ack={"id":r.ack_id,"return":{}}
        return self.gate.accept(r,ack,source,channel=self.channel,lease=self.lease)

    def allow(self,f,authority=None):
        return self.gate.approve(f,channel=self.channel,lease=self.lease,
                                 authority=self.authority if authority is None else authority)

    def send(self,a,f):
        return self.gate.claim_tab(a,f,channel=self.channel,lease=self.lease)

    def test_fixed_tab_first_and_second_independent_same_pixels(self):
        buf=io.StringIO()
        with redirect_stdout(buf),redirect_stderr(buf):
            one=self.issue()
            approved=self.allow(self.ack(one))
            two=self.issue()
            recent=self.ack(two)
            self.assertNotEqual(one.ack_id,two.ack_id)
            self.assertEqual(self.send(approved,recent),"tab")
        self.assertEqual(buf.getvalue(),"")
        self.assertIs(type(recent),object)
        with self.assertRaises(Refused):
            self.send(approved,recent)
        with self.assertRaises(Refused):
            self.issue()

    def test_cannot_approve_itself_and_forged_review_ref(self):
        first=self.ack(self.issue())
        with self.assertRaises(Refused):
            self.allow(first,authority=object())
        with self.assertRaises(Refused):
            self.allow(object())
        second=self.ack(self.issue())
        with self.assertRaises(Refused):
            self.send(first,second)

    def test_old_capture_cannot_be_final_evidence(self):
        frame=self.ack(self.issue())
        a=self.allow(frame)
        with self.assertRaises(Refused):
            self.send(a,frame)

    def test_stock_rejects_malformed_p6_blank_and_changed_viewport(self):
        for source in (FRAME[:-1],FRAME+b'x',b'P6\n800 540\n255\n'+bytes(800*540*3),
                       synthetic(801,540)):
            with self.subTest(len=len(source)):
                self.init()
                with self.assertRaisesRegex(Refused,"^BLOCKED SYNTHETIC_TAB_FRAME_GATE$"):
                    self.ack(self.issue(),source)

    def test_duplicate_unexpected_or_error_acks_fail_closed(self):
        for val in ({"id":"elsewhere","return":{}},{"error":{"class":"GenericError"}},
                    {"return":{"data":"unexpected"}},{"event":"SHUTDOWN","return":{}}):
            with self.subTest(ack=sorted(val)):
                self.init()
                r=self.issue()
                if "id" not in val:
                    val={"id":r.ack_id,**val}
                with self.assertRaises(Refused):
                    self.ack(r,ack=val)
        self.init()
        r=self.issue()
        self.ack(r)
        with self.assertRaises(Refused):
            self.ack(r)

    def test_body_change_in_single_pixel_requires_new_review(self):
        approved=self.allow(self.ack(self.issue()))
        with self.assertRaises(Refused):
            self.send(approved,self.ack(self.issue(),ALTERED))

    def test_ack_age_and_validation_age(self):
        r=self.issue()
        self.now.value+=FRESH_NS+1
        with self.assertRaises(Refused):
            self.ack(r)
        def slow(p6):
            self.now.value+=FRESH_NS+1
            return frame_check(p6)
        self.init(slow)
        with self.assertRaises(Refused):
            self.ack(self.issue())

    def test_dispatch_age_from_issue_not_last_ack(self):
        approval=self.allow(self.ack(self.issue()))
        r=self.issue()
        self.now.value+=FRESH_NS-1
        second=self.ack(r)
        self.now.value+=2
        with self.assertRaises(Refused):
            self.send(approval,second)

    def test_approval_age_not_extended_by_new_capture(self):
        approval=self.allow(self.ack(self.issue()))
        self.now.value+=APPROVAL_NS+1
        recheck=self.ack(self.issue())
        with self.assertRaises(Refused):
            self.send(approval,recheck)

    def test_fence_and_alien_channel(self):
        approval=self.allow(self.ack(self.issue()))
        r=self.issue()
        new_lease=object()
        self.gate.fence(channel=self.channel,lease=new_lease,epoch=3)
        with self.assertRaises(Refused):
            self.ack(r)
        with self.assertRaises(Refused):
            self.gate.issue(channel=object(),lease=new_lease)
        self.lease=new_lease
        newer=self.ack(self.issue())
        with self.assertRaises(Refused):
            self.send(approval,newer)

    def test_stop_wins_if_stock_validation_in_flight(self):
        started, release=Event(),Event()
        minted=[]
        def delayed(body):
            started.set()
            if not release.wait(5):
                raise RuntimeError("fixture delay")
            return frame_check(body)
        self.init(delayed)
        request=self.issue()
        def worker():
            try:
                minted.append(self.ack(request))
            except Refused:
                minted.append("blocked")
        t=Thread(target=worker)
        t.start()
        try:
            self.assertTrue(started.wait(2))
            self.gate.stop(channel=self.channel)
        finally:
            release.set()
            t.join(5)
        self.assertEqual(minted,["blocked"])
        with self.assertRaises(Refused):
            self.issue()

    def test_latest_confirmed_capture_replaces_previous_reference(self):
        approved=self.allow(self.ack(self.issue()))
        stale=self.ack(self.issue())
        self.ack(self.issue())
        with self.assertRaises(Refused):
            self.send(approved,stale)


if __name__=="__main__":
    unittest.main()


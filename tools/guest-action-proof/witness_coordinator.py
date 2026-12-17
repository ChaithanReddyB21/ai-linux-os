"""Pure coordinator for private PR #7 guest-action evidence.

No sockets, user input, window focus, host access, guest launch, filesystem
reads, UI API, frame output, or clock writes. A trusted same-guest QMP
controller is the only consumer; it must independently authenticate the
guest, retain raw QMP/boot checks, and call claim under the final write lock.
"""
from dataclasses import dataclass
import re
from secrets import token_hex
from threading import Lock
from time import monotonic_ns

from frame_gate import FrameGate
from guest_scanout import Reading, classify, transitioned
from tab_backend import FrameWitness, TabAck

NS=1_000_000_000
MAX_P6=1920*1080*3+32
TIMELIMIT_NS=2*NS
SERIAL_LIMIT=65536
TAB_ACK="dusk-tab-once"
HEADER=b"DUSK-AGENT-UI:"


class Refused(Exception):
    pass


def need(ok):
    if not ok:
        raise Refused("BLOCKED PRIVATE_TAB_WITNESS")


@dataclass(frozen=True,eq=False,repr=False)
class Ticket:
    ack_id: str


def fixture_state(raw,nonce,stage):
    # Require exact byte markers and one terminal LF. Ignore only unrelated
    # serial chatter. Do not let a serial label alone authorize any action.
    need(type(raw) is bytes and 0<len(raw)<SERIAL_LIMIT and raw.endswith(b"\n")
         and type(nonce) is str and re.fullmatch("[a-f0-9]{32}",nonce))
    root=HEADER+nonce.encode("ascii")+b":"
    got=[row.removesuffix(b"\r") for row in raw.split(b"\n") if row.startswith(HEADER)]
    expected=[root+b"READY"]
    if stage=="TABBED":
        expected.append(root+b"TABBED")
    need(stage in ("READY","TABBED") and got==expected)


def ack_valid(ack,name):
    return (type(ack) is dict and set(ack)=={"id","return"} and type(ack["id"]) is str
            and ack["id"]==name and type(ack["return"]) is dict and not ack["return"])


class WitnessCoordinator:
    def __init__(self, stock_frame_check, *, nonce, channel, authority, width, height, clock=monotonic_ns):
        need(type(nonce) is str and re.fullmatch("[a-f0-9]{32}",nonce) and type(channel) is object
             and type(authority) is object and channel is not authority
             and type(width) is int and type(height) is int and 800<=width<=1920 and 540<=height<=1080)
        self._fixed=(width,height)
        self._stock,self._clock=stock_frame_check,clock
        self._nonce,self._peer,self._owner=nonce,channel,authority
        self._framegate=FrameGate(stock_frame_check, channel=channel, authority=authority,
                                  width=width,height=height,clock=clock)
        self._state="new"
        self._epoch=-1
        self._seq=0
        self._lease=None
        self._ticket=self._inner=self._ref=self._approval=self._before=None
        self._at=self._commit=self._acked=self._action_until=0
        self._lock=Lock()
        self._private=token_hex(16)

    def _time(self):
        now=self._clock()
        need(type(now) is int and now>=0)
        return now

    def _current(self,peer):
        need(peer is self._peer and self._state!="closed")

    def _no_payload(self,peer,lease,epoch):
        self._current(peer)
        need(type(epoch) is int and epoch==self._epoch and lease is self._lease and lease is not None)

    def _abandon(self):
        # Only call while holding the lock. Every bad response is terminal;
        # a replacement requires a new harness/guest, not an implicit retry.
        self._ticket=self._inner=self._ref=self._approval=self._before=self._lease=None
        self._framegate.stop(channel=self._peer)
        self._state="closed"

    def abort(self,peer):
        with self._lock:
            need(peer is self._peer)
            self._abandon()

    def fence(self,peer,lease,epoch,ack):
        """Caller must already have a definitive guest backend fence ACK."""
        with self._lock:
            self._current(peer)
            try:
                need(ack is True and self._state in ("opened","fenced","shown","approved","armed")
                     and type(epoch) is int and self._epoch<epoch<2**63 and type(lease) is object
                     and lease is not self._peer and lease is not self._owner and lease is not self._lease)
                self._framegate.fence(channel=peer,lease=lease,epoch=epoch)
                self._lease,self._epoch=lease,epoch
                self._ticket=self._inner=self._ref=self._approval=self._before=None
                self._state="fenced"
            except Exception:
                self._abandon()
                raise Refused("BLOCKED PRIVATE_TAB_WITNESS") from None

    def issue(self,peer,lease=None,epoch=None):
        """One request per expected phase; store neither path nor capture bytes."""
        with self._lock:
            self._current(peer)
            try:
                need(self._ticket is None)
                if self._state=="new":
                    need(lease is None and epoch is None)
                    nonce=self._private
                    self._ticket=Ticket("dusk-ui-open-"+nonce)
                else:
                    self._no_payload(peer,lease,epoch)
                    if self._state=="acked":
                        need(self._time()<self._action_until)
                        self._ticket=Ticket("dusk-ui-after-"+self._private)
                    else:
                        need(self._state in ("fenced","approved"))
                        self._inner=self._framegate.issue(channel=peer,lease=lease)
                        self._ticket=Ticket(self._inner.ack_id)
                self._at=self._time()
                return self._ticket
            except Exception:
                self._abandon()
                raise Refused("BLOCKED PRIVATE_TAB_WITNESS") from None

    def accept(self,ticket,ack,p6,serial,peer,lease=None,epoch=None):
        """Seal a capture supplied by the trusted private monitor owner."""
        with self._lock:
            self._current(peer)
            try:
                need(type(ticket) is Ticket and ticket is self._ticket and ack_valid(ack,ticket.ack_id)
                     and type(p6) is bytes and 0<len(p6)<=MAX_P6 and 0<=self._time()-self._at<=TIMELIMIT_NS)
                old=self._state
                if old=="new":
                    need(lease is None and epoch is None)
                else:
                    self._no_payload(peer,lease,epoch)
                state="TABBED" if old=="acked" else "READY"
                fixture_state(serial,self._nonce,state)
                if old in ("fenced","approved"):
                    ref=self._framegate.accept(self._inner,ack,p6,channel=peer,lease=lease)
                else:
                    w,h,digest=self._stock(p6)
                    need(type(w) is int and type(h) is int and (w,h)==self._fixed
                         and type(digest) is str and re.fullmatch("[a-f0-9]{64}",digest))
                    ref=None
                reading=classify(p6)
                need(type(reading) is Reading and reading.state==state and
                     (reading.width,reading.height)==self._fixed and
                     0<=self._time()-self._at<=TIMELIMIT_NS)
                if old=="fenced":
                    self._before=reading
                elif old in ("approved","acked"):
                    need(self._before is not None)
                    if old=="approved":
                        need(reading==self._before)
                    else:
                        need(self._time()<self._action_until and self._at>=self._acked and self._acked>self._commit
                             and transitioned(self._before,reading))
                self._seq+=1
                self._state={"new":"opened","fenced":"shown","approved":"armed","acked":"verified"}[old]
                witness=FrameWitness(peer,self._seq,self._at/NS,*self._fixed,state)
                self._ticket,self._inner,self._ref=None,None,ref
                return witness
            except Exception:
                self._abandon()
                raise Refused("BLOCKED PRIVATE_TAB_WITNESS") from None

    def approve(self,peer,lease,epoch,authority):
        """Separate explicit owner approval. Never auto-call from frame admission."""
        with self._lock:
            self._no_payload(peer,lease,epoch)
            try:
                need(self._state=="shown" and authority is self._owner)
                self._approval=self._framegate.approve(self._ref,channel=peer,lease=lease,authority=authority)
                self._state="approved"
            except Exception:
                self._abandon()
                raise Refused("BLOCKED PRIVATE_TAB_WITNESS") from None

    def claim(self,peer,lease,epoch,frame_id,deadline_ns,cancelled):
        """Run only in the final nonblocking-write section; returns fixed 'tab'.

        A claim burns the single permit even if send failed. The caller's
        outer adapter gate must remain held across this method, its final
        cancellation/lease/epoch check, and the one nonblocking syscall.
        """
        with self._lock:
            self._no_payload(peer,lease,epoch)
            try:
                current=self._time()
                need(self._state=="armed" and type(frame_id) is int and frame_id==self._seq
                     and type(deadline_ns) is int and current<deadline_ns and not cancelled.is_set())
                fixed=self._framegate.claim_tab(self._approval,self._ref,channel=peer,lease=lease)
                need(fixed=="tab" and not cancelled.is_set() and self._time()<deadline_ns)
                self._commit=self._time()
                self._action_until=deadline_ns
                self._state="claimed"
                self._ref=self._approval=None
                return fixed
            except Exception:
                self._abandon()
                raise Refused("BLOCKED PRIVATE_TAB_WITNESS") from None

    def confirm_ack(self,ack,peer,lease,epoch,write_confirmed):
        """Only call after a full single nonblocking write; not guest UI proof."""
        with self._lock:
            self._no_payload(peer,lease,epoch)
            try:
                when=self._time()
                need(self._state=="claimed" and write_confirmed is True and
                     self._commit<when<self._action_until and when<=self._commit+10*NS
                     and ack_valid(ack,TAB_ACK))
                self._acked=when
                self._state="acked"
                return TabAck(peer,TAB_ACK,True)
            except Exception:
                self._abandon()
                raise Refused("BLOCKED PRIVATE_TAB_WITNESS") from None

    def verified(self,peer):
        """Guest fixture evidence only; no host isolation or verified shutdown."""
        with self._lock:
            self._current(peer)
            return self._state=="verified"


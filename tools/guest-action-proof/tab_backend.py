"""Private human-controlled one-Tab backend contract; not wired to a real VM.

Only a trusted local guest supervisor is to construct it. No networking,
dialer, raw QMP escape hatch, host-input API, guest discovery or fallback.
"""
from __future__ import annotations
from dataclasses import dataclass
from math import isfinite
from threading import Event, Lock
from time import monotonic
from typing import Callable, Protocol
import socket

from aios.agent_desk import GuestInput, Viewport

# QEMU must configure exactly this guest console and display head. A single
# request contains both edges; never queue retries or expose raw key events.
_TAB = (b'{"execute":"input-send-event","arguments":{"device":"dusk-screen","head":0,"events":['
        b'{"type":"key","data":{"down":true,"key":{"type":"qcode","data":"tab"}}},'
        b'{"type":"key","data":{"down":false,"key":{"type":"qcode","data":"tab"}}}]},"id":"dusk-tab-once"}\r\n')
_ID = "dusk-tab-once"
_MAX_IO = 10.0
_MAX_TTL = 120.0
_MAX_AGE = 2.0


@dataclass(frozen=True, slots=True)
class FrameWitness:
    # Minted only by the trusted frame producer, from an authenticated private
    # QEMU capture plus the synthetic fixture's same-peer focus-state evidence.
    peer: object
    frame_id: int
    captured_at: float
    width: int
    height: int
    state: str


@dataclass(frozen=True, slots=True)
class TabAck:
    peer: object
    request_id: str
    accepted: bool


class Cancel:
    def __init__(self, external: Event, internal: Event) -> None:
        self._external,self._internal=external,internal

    def is_set(self) -> bool:
        return self._external.is_set() or self._internal.is_set()


class TrustedTabPort(Protocol):
    """Local supervisor-side port, never instantiated from model or UI input.

    Each wait observes the absolute deadline and cancellation, never queues
    commands across epochs, and authenticates the private monitor/scanout of
    the same live guest. 'quiescent' is an actual drain/ownership barrier,
    not a sleep, and cannot race an unacknowledged earlier send. abort() must
    remain independent of a stuck capture, ACK, or coordinator thread.
    """
    def read_witness(self, deadline: float, cancelled: Cancel) -> FrameWitness: ...
    def quiescent(self, deadline: float, cancelled: Cancel) -> bool: ...
    def write_tab_now(self) -> int: ...  # exactly one MSG_DONTWAIT attempt, no waits
    def read_tab_ack(self, deadline: float, cancelled: Cancel) -> TabAck: ...
    def abort(self, deadline: float) -> bool: ...


class InheritedUnixTabWriter:
    """Narrow emitter for a supervisor-owned connected inherited Unix socket.

    No constructor/port is exposed to UI. The owning supervisor still has to
    establish socketpair provenance and QMP/guest identity before creating it.
    """
    def __init__(self, inherited: socket.socket):
        if (type(inherited) is not socket.socket or inherited.family != socket.AF_UNIX
            or inherited.type != socket.SOCK_STREAM or not hasattr(socket,"MSG_DONTWAIT")
            or not hasattr(socket,"MSG_NOSIGNAL")):
            raise ValueError("Private inherited guest monitor required.")
        inherited.getpeername()  # Reject an unconnected endpoint; never dial.
        self._socket=inherited

    def write_tab_now(self) -> int:
        # One syscall; never use sendall, wait for readiness, or retry a short
        # write. A non-full count poisons the action channel.
        return self._socket.send(_TAB,socket.MSG_DONTWAIT|socket.MSG_NOSIGNAL)


def _time(value) -> bool:
    return type(value) in (int,float) and isfinite(value)


class TabOnlyBackend:
    guest_only=True

    def __init__(self, port: TrustedTabPort, peer: object, *, now: Callable[[],float]=monotonic):
        if type(peer) is not object:
            raise ValueError("An opaque guest peer identity is required.")
        self._p,self._peer,self._now=port,peer,now
        self._gate=Lock()
        self._generation=Event()
        self._state="new"
        self._owner="none"
        self._epoch=0
        self._expiry=0.0
        self._frame=self._permit=None
        self._viewport=None
        self._high=0
        self._spent=False
        self._in_flight=False
        self._closing=False
        self._clean=False

    def _deadline(self, deadline):
        now=self._now()
        return deadline if _time(deadline) and now<deadline<=now+_MAX_IO else None

    def _invalidate(self, state):
        # Caller holds the gate. Do not let an epoch's witness cross a fence.
        self._generation.set()
        self._generation=Event()
        self._state=state
        self._owner="none"
        self._expiry=0.0
        self._frame=self._permit=None

    def _valid(self, frame, deadline, token):
        now=self._now()
        return (not token.is_set() and now<deadline and type(frame) is FrameWitness
                and frame.peer is self._peer and type(frame.frame_id) is int
                and self._high<frame.frame_id<2**63 and _time(frame.captured_at)
                and 0<=now-frame.captured_at<=_MAX_AGE
                and type(frame.width) is int and 800<=frame.width<=1920
                and type(frame.height) is int and 540<=frame.height<=1080
                and type(frame.state) is str and frame.state in ("READY","TABBED"))

    def open(self, deadline, cancelled):
        with self._gate:
            if self._state!="new" or self._deadline(deadline) is None or cancelled.is_set():
                raise ValueError("Guest open refused.")
            self._state="opening"
            nonce=self._generation
            token=Cancel(cancelled,nonce)
        try:
            first=self._p.read_witness(deadline,token)
        except Exception:
            first=None
        with self._gate:
            if (nonce is not self._generation or self._state!="opening"
                or not self._valid(first,deadline,token) or first.state!="READY"):
                if nonce is self._generation:
                    self._invalidate("fault")
                raise ValueError("Fresh guest fixture not confirmed.")
            self._high=first.frame_id
            self._viewport=Viewport(first.width,first.height)
            self._state="ready"
            # This first scanout proves readiness only; no frame_authorization.
            return self._viewport

    def fence(self, epoch, owner, expires_at, deadline, cancelled):
        with self._gate:
            now=self._now()
            if (self._state not in ("ready","controlled","fencing")
                or type(epoch) is not int or not self._epoch<epoch<2**63):
                return False
            self._epoch=epoch
            self._invalidate("fencing")
            nonce=self._generation
            token=Cancel(cancelled,nonce)
            if (self._in_flight or type(owner) is not str or owner not in ("none","human")
                or self._deadline(deadline) is None or cancelled.is_set()
                or not _time(expires_at) or not now<expires_at<=now+_MAX_TTL):
                self._invalidate("fault")
                return False
            cap=min(expires_at,deadline)
        try:
            ok=self._p.quiescent(cap,token)
        except Exception:
            ok=False
        with self._gate:
            if nonce is not self._generation:
                return False
            if ok is not True or token.is_set() or self._now()>=cap:
                self._invalidate("fault")
                return False
            self._owner=owner
            self._expiry=expires_at if owner=="human" else 0.0
            self._state="controlled" if owner=="human" else "ready"
            return True

    def observe(self, epoch, deadline, cancelled) -> GuestInput | None:
        """Return the exact local event to forward with the original human lease.

        This is a single-use identity, not a serializable frame number. The
        trusted port must still require separate approval before discharge.
        """
        with self._gate:
            if (self._state!="controlled" or self._owner!="human" or type(epoch) is not int
                or epoch!=self._epoch
                or self._spent or self._in_flight or cancelled.is_set()
                or self._deadline(deadline) is None or self._now()>=self._expiry):
                return None
            nonce=self._generation
            token=Cancel(cancelled,nonce)
            cap=min(deadline,self._expiry)
            self._frame=self._permit=None
        try:
            current=self._p.read_witness(cap,token)
        except Exception:
            current=None
        with self._gate:
            if nonce is not self._generation:
                return None
            if (not self._valid(current,cap,token)
                or (current.width,current.height)!=(self._viewport.width,self._viewport.height)
                or current.state!="READY"):
                self._invalidate("fault")
                return None
            self._frame=current
            self._high=current.frame_id
            # Frame numbers and epochs can repeat across replacement guests.
            self._permit=GuestInput(current.frame_id,"tab")
            return self._permit

    def send(self, epoch, event, deadline, cancelled):
        with self._gate:
            now=self._now()
            previous=self._frame
            if (self._state!="controlled" or self._owner!="human" or type(epoch) is not int
                or epoch!=self._epoch or self._spent or self._in_flight
                or event is not self._permit or type(event) is not GuestInput
                or type(event.kind) is not str
                or event.kind!="tab" or event.x is not None or event.y is not None
                or type(event.frame_id) is not int or previous is None
                or event.frame_id!=previous.frame_id or not 0<=now-previous.captured_at<=_MAX_AGE
                or self._deadline(deadline) is None or cancelled.is_set() or now>=self._expiry):
                return False
            nonce=self._generation
            token=Cancel(cancelled,nonce)
            cap=min(deadline,self._expiry)
            self._spent=self._in_flight=True
            self._frame=self._permit=None
            # Last authorization immediately before the one nonblocking write.
            # An action already committed before revoke cannot be undone.
            sent_at=self._now()
            try:
                if (token.is_set() or sent_at>=cap or sent_at-previous.captured_at>_MAX_AGE
                    or self._epoch!=epoch):
                    count=0
                else:
                    count=self._p.write_tab_now()
            except Exception:
                count=0
            if type(count) is not int or count!=len(_TAB) or token.is_set() or self._now()>=cap:
                self._in_flight=False
                self._invalidate("fault")
                return False
        ack=after=None
        acknowledged_at=float("inf")
        try:
            ack=self._p.read_tab_ack(cap,token)
            if (not token.is_set() and self._now()<cap and type(ack) is TabAck
                and ack.peer is self._peer and type(ack.request_id) is str
                and ack.request_id==_ID and ack.accepted is True):
                acknowledged_at=self._now()
                after=self._p.read_witness(cap,token)
        except Exception:
            after=None
        with self._gate:
            self._in_flight=False
            if nonce is not self._generation:
                return False
            if (not self._valid(after,cap,token) or after.captured_at<=sent_at or after.captured_at<acknowledged_at
                or after.state!="TABBED" or (after.width,after.height)!=(previous.width,previous.height)):
                self._invalidate("fault")
                return False
            self._high=after.frame_id
            return True

    def close(self, deadline):
        with self._gate:
            if self._clean:
                return True
            if self._closing:
                return False
            self._invalidate("closed")
            self._closing=True
        try:
            clean=self._deadline(deadline) is not None and self._p.abort(deadline) is True
        except Exception:
            clean=False
        with self._gate:
            self._clean=clean
            # Repeat close is not a second shutdown attempt, even if unclear.
            return clean


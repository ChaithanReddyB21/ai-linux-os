"""Private one-shot synthetic Tab frame guard. No I/O, paths, or screen output.

One trusted controller owns the gate. Pass an independently pinned *stock*
frame_check function. The caller authenticates the private QMP channel and
live offline fixture before admitting any capture. A PNG, glyph classifier,
or guest-supplied frame number is never authority to act.
"""
from dataclasses import dataclass
import re
from secrets import token_hex
from threading import Lock
from time import monotonic_ns
from typing import Callable

NS = 1_000_000_000
REVIEW_NS = 5 * NS
FRESH_NS = 2 * NS
APPROVAL_NS = 8 * NS
MAX_FRAME = 32 * 1024 * 1024


class Refused(RuntimeError):
    """Fixed local boundary error; never includes IDs, paths, or frame data."""


def require(value):
    if not value:
        raise Refused("BLOCKED SYNTHETIC_TAB_FRAME_GATE")


@dataclass(frozen=True, eq=False, repr=False)
class Capture:
    ack_id: str


@dataclass(frozen=True, eq=False, repr=False)
class _Evidence:
    ref: object
    serial: int
    issued: int
    acked: int
    digest: str


@dataclass(frozen=True, eq=False, repr=False)
class _Approval:
    ref: object
    original: _Evidence
    at: int


class FrameGate:
    """Controller-local, one press/release maximum, independent of pixel recognition.

    The lease, authority and channel capabilities use object identity. Calling
    claim_tab is bookkeeping, not the actual guest I/O barrier. The adapter
    must serialize that claim with the final write guard, recheck running fixture,
    lease epoch/cancel/expiry, and never retry an ambiguous acknowledgement.
    """

    def __init__(self, stock_frame_check: Callable, *, channel: object, authority: object,
                 width: int, height: int, clock=monotonic_ns):
        require(callable(stock_frame_check) and callable(clock)
                and type(width) is int and type(height) is int
                and 800 <= width <= 4096 and 540 <= height <= 2560
                and 3*width*height < MAX_FRAME
                and channel is not None and authority is not None and channel is not authority)
        self._stock, self._clock = stock_frame_check, clock
        self._channel, self._authority = channel, authority
        self._width, self._height = width, height
        self._run_id = token_hex(16)
        self._lock = Lock()
        self._epoch = -1
        self._lease = None
        self._serial = 0
        self._open = True
        self._used = False
        self._pending = None
        self._issued = 0
        self._frame = None
        self._approval = None

    def _clear(self):
        self._pending = self._frame = self._approval = None

    def _current(self, channel, lease):
        require(self._open and not self._used and channel is self._channel
                and lease is not None and lease is self._lease)

    def fence(self, *, channel: object, lease: object, epoch: int):
        """Advance only after the real adapter acknowledges its guest lease fence."""
        with self._lock:
            require(self._open and not self._used and channel is self._channel
                    and type(epoch) is int and self._epoch < epoch < 2**63
                    and lease is not None and lease is not self._lease
                    and lease is not self._channel and lease is not self._authority)
            self._clear()
            self._epoch, self._lease = epoch, lease

    def stop(self, *, channel: object):
        with self._lock:
            require(channel is self._channel)
            self._clear()
            self._open = False
            self._lease = None

    def issue(self, *, channel: object, lease: object) -> Capture:
        """Issue identity for one stock screendump on dusk-screen/head 0."""
        with self._lock:
            self._current(channel, lease)
            require(self._pending is None)
            self._serial += 1
            self._issued = self._clock()
            self._pending = Capture(f"dusk-fixture-{self._run_id}-{self._serial}")
            return self._pending

    def accept(self, request: Capture, ack: dict, p6: bytes, *, channel: object,
               lease: object) -> object:
        """Adopt one private live capture. Never store or return the P6 bytes."""
        with self._lock:
            self._current(channel, lease)
            require(type(request) is Capture and request is self._pending)
            issued, serial = self._issued, self._serial
            acked = self._clock()
            if not (0 <= acked-issued <= FRESH_NS and type(ack) is dict
                    and set(ack) == {"id", "return"} and type(ack["id"]) is str
                    and ack["id"] == request.ack_id and type(ack["return"]) is dict
                    and not ack["return"] and type(p6) is bytes and 0 < len(p6) < MAX_FRAME):
                self._clear()
                raise Refused("BLOCKED SYNTHETIC_TAB_FRAME_GATE")

        try:
            # This callback is a fixed, pinned structural checker, not a recognizer.
            # It returns exact P6 digest. No output, files, or code from guest bytes.
            w,h,digest = self._stock(p6)
            require(type(w) is int and type(h) is int and (w,h)==(self._width,self._height)
                    and type(digest) is str and re.fullmatch("[0-9a-f]{64}",digest))
        except Exception:
            with self._lock:
                if request is self._pending:
                    self._clear()
            raise Refused("BLOCKED SYNTHETIC_TAB_FRAME_GATE") from None

        with self._lock:
            self._current(channel, lease)
            require(request is self._pending)
            elapsed = self._clock()-issued
            if not 0 <= elapsed <= FRESH_NS:
                self._clear()
                raise Refused("BLOCKED SYNTHETIC_TAB_FRAME_GATE")
            self._pending = None
            result = _Evidence(object(),serial,issued,acked,digest)
            self._frame = result
            return result.ref

    def approve(self, frame: object, *, channel: object, lease: object,
                authority: object) -> object:
        """Local trusted decision for exactly one Tab on this validated fixture."""
        with self._lock:
            self._current(channel, lease)
            now = self._clock()
            require(authority is self._authority and self._pending is None
                    and self._approval is None and self._frame is not None
                    and frame is self._frame.ref and 0 <= now-self._frame.issued <= REVIEW_NS)
            self._approval = _Approval(object(),self._frame,now)
            return self._approval.ref

    def claim_tab(self, approval: object, recheck_frame: object, *, channel: object,
                  lease: object) -> str:
        """Consume once, for fixed synthetic Tab down/up; call only at final send."""
        with self._lock:
            self._current(channel, lease)
            now = self._clock()
            armed, latest = self._approval, self._frame
            if not (armed is not None and approval is armed.ref and latest is not None
                    and recheck_frame is latest.ref and self._pending is None
                    and latest.serial > armed.original.serial
                    and latest.issued >= armed.at and latest.digest == armed.original.digest
                    and 0 <= now-latest.issued <= FRESH_NS
                    and 0 <= now-armed.at <= APPROVAL_NS):
                self._clear()
                raise Refused("BLOCKED SYNTHETIC_TAB_FRAME_GATE")
            self._used = True
            self._clear()
            return "tab"


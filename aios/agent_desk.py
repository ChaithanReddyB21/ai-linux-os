"""Guest-only control broker. No host input, VM discovery, or default transport."""
from __future__ import annotations

import json
from dataclasses import dataclass
from math import isfinite
from threading import Event, Lock, Thread
from time import monotonic
from typing import Callable, Literal, Protocol


class DeskError(RuntimeError):
    """The operation was refused or could not be confirmed."""


@dataclass(frozen=True, slots=True, eq=False, repr=False)
class Lease:
    """Local capability: authorization uses identity, not deserialized fields."""

    epoch: int
    owner: Literal["agent", "human"]
    expires_at: float


@dataclass(frozen=True, slots=True)
class GuestInput:
    """One complete action against a fresh frame. No held keys or free-form text."""

    frame_id: int
    kind: Literal["click", "tab", "escape", "up", "down"]
    x: int | None = None
    y: int | None = None


@dataclass(frozen=True, slots=True)
class Viewport:
    width: int
    height: int


class GuestBackend(Protocol):
    """Trusted, single-use adapter; its isolation must be verified independently.

    All deadlines are absolute monotonic seconds. Check cancellation, current
    epoch and frame at the final guest write. Acknowledge only completed work.
    close() may race an operation and must prevent any later channel activation.
    """

    guest_only: Literal[True]

    def open(self, deadline: float, cancelled: Event) -> Viewport: ...

    def fence(self, epoch: int, owner: str, expires_at: float,
              deadline: float, cancelled: Event) -> bool: ...

    def send(self, epoch: int, event: GuestInput,
             deadline: float, cancelled: Event) -> bool: ...

    def close(self, deadline: float) -> bool: ...


def _duration(value: float, maximum: float) -> float:
    if type(value) not in (int, float) or not 0 < value <= maximum or not isfinite(value):
        raise DeskError(f"Expected a positive duration up to {maximum} seconds.")
    return float(value)


def _valid_dimension(value: int) -> bool:
    return type(value) is int and 1 <= value <= 16384


def _validate(event: GuestInput, view: Viewport, last: int) -> None:
    if (type(event) is not GuestInput or type(event.frame_id) is not int
            or not last < event.frame_id < 2**63 or type(event.kind) is not str):
        raise DeskError("Invalid input or stale frame.")
    if event.kind == "click":
        if (type(event.x) is not int or type(event.y) is not int
                or not 0 <= event.x < view.width or not 0 <= event.y < view.height):
            raise DeskError("Click is outside the guest display.")
    elif (event.kind not in ("tab", "escape", "up", "down")
          or event.x is not None or event.y is not None):
        raise DeskError("Unsupported guest input.")


def _bounded(call: Callable[[], object], deadline: float) -> object:
    """Bound the caller's wait. Python cannot forcibly terminate a hung driver."""
    done = Event()
    result = []

    def worker() -> None:
        try:
            if monotonic() < deadline:
                result.append(call())
        except Exception:
            # Never relay adapter errors (potential paths, addresses or credentials).
            pass
        finally:
            done.set()

    try:
        Thread(target=worker, daemon=True, name="guest-transport").start()
    except RuntimeError:
        raise DeskError("Guest transport could not start.") from None
    if not done.wait(max(0.0, deadline - monotonic())) or monotonic() >= deadline:
        raise DeskError("Guest operation timed out.")
    if not result:
        raise DeskError("Guest operation failed.")
    return result[0]


class AgentDesk:
    """One isolated guest session. Only a trusted controller may grant or transfer."""

    def __init__(self, backend: GuestBackend | None = None, *, timeout: float = 1.0):
        if backend is not None and getattr(backend, "guest_only", None) is not True:
            raise DeskError("Only an explicit guest-only backend is permitted.")
        self._backend = backend
        self._timeout = _duration(timeout, 10)
        self._lock = Lock()
        self._io = Lock()
        self._state = "unavailable" if backend is None else "idle"
        self._reason = "No verified guest desktop is configured on this host." if backend is None else ""
        self._view: Viewport | None = None
        self._epoch = 0
        self._cancel = Event()
        self._lease: Lease | None = None
        self._last_frame = 0
        self._sending: int | None = None
        # One process-local, payload-free receipt. Never remember coordinates,
        # frame IDs or keys, and never infer a completed guest action from Stop.
        self._input_result = "none"
        self._unconfirmed_inputs = 0
        self._channel = "not_configured" if backend is None else "never_opened"

    def _advance(self, state: str) -> int:
        # Caller holds _lock. Revoke locally BEFORE waiting for a guest reply.
        if self._sending is not None:
            if self._input_result == "awaiting_ack":
                self._input_result = "unconfirmed"
                self._unconfirmed_inputs += 1
            elif self._input_result == "admitted":
                self._input_result = "not_dispatched"
        self._cancel.set()
        self._cancel = Event()
        self._epoch += 1
        self._lease = None
        self._state = state
        return self._epoch

    def _expire(self) -> None:
        if self._lease is not None and monotonic() >= self._lease.expires_at:
            self._advance("ready")

    def _status(self) -> dict:
        self._expire()
        # A close request is not a guest close acknowledgement. None projects
        # as unknown in Workbench rather than a false "not connected".
        connected = (None if self._channel in ("opening", "closing", "close_unconfirmed")
                     else self._channel == "open_acknowledged")
        reason = self._reason
        if self._unconfirmed_inputs:
            reason = (reason + " " if reason else "") + (
                "Earlier input may already have reached the guest. Do not retry it automatically.")
        elif not reason and self._channel == "open_acknowledged":
            reason = "The channel acknowledged opening. This is not a live desktop check."
        return {
            "available": self._state in ("idle", "ready", "controlled"),
            "connected": connected,
            "state": self._state,
            "owner": self._lease.owner if self._lease is not None else "none",
            "epoch": self._epoch,
            "reason": reason,
            "channel_evidence": self._channel,
            "owner_scope": "local_control_lease",
            "guest_running": None,  # lifecycle/power status is not this broker's capability
            "last_input_outcome": self._input_result,
            "unconfirmed_input_count": self._unconfirmed_inputs,
            "guest_only": True,
        }

    def status(self) -> dict:
        with self._lock:
            return self._status()

    def _run(self, epoch: int, expires_at: float,
             operation: Callable[[GuestBackend, float, Event], object]) -> object:
        deadline = min(monotonic() + self._timeout, expires_at)
        with self._lock:
            if epoch != self._epoch or self._backend is None:
                raise DeskError("Guest operation revoked.")
            cancelled, backend = self._cancel, self._backend

        def dispatch() -> object:
            # Serialize the adapter even if a previous caller was interrupted.
            with self._io:
                if cancelled.is_set() or monotonic() >= deadline:
                    raise DeskError("Guest operation revoked.")
                return operation(backend, deadline, cancelled)

        try:
            result = _bounded(dispatch, deadline)
            if cancelled.is_set():
                raise DeskError("Guest operation revoked.")
            if result is not True:
                raise DeskError("Guest did not confirm the operation.")
            return result
        except DeskError as exc:
            self._finish(epoch, str(exc))
            raise

    def start(self) -> dict:
        with self._lock:
            if self._state != "idle":
                raise DeskError(self._reason or "A fresh guest session is required.")
            epoch = self._advance("starting")
            self._channel = "opening"

        def connect(backend: GuestBackend, deadline: float, cancel: Event) -> bool:
            view = backend.open(deadline, cancel)
            if (type(view) is not Viewport or not _valid_dimension(view.width)
                    or not _valid_dimension(view.height)):
                return False
            with self._lock:
                if epoch != self._epoch:
                    return False
                self._view = view
            return True

        self._run(epoch, float("inf"), connect)
        with self._lock:
            if epoch != self._epoch:
                raise DeskError("Guest start revoked.")
            self._state = "ready"
            self._channel = "open_acknowledged"
            return self._status()

    def _switch(self, owner: str, ttl_s: float) -> Lease | None:
        ttl = _duration(ttl_s, 120)
        with self._lock:
            self._expire()
            if self._state not in ("ready", "controlled"):
                raise DeskError("Guest is not ready.")
            if owner == "agent" and self._lease is not None:
                raise DeskError("Release the existing controller first.")
            epoch = self._advance("switching")
            expiry = monotonic() + ttl
        self._run(epoch, expiry, lambda b, d, c: b.fence(epoch, owner, expiry, d, c))
        with self._lock:
            if epoch != self._epoch:
                raise DeskError("Control transfer revoked.")
            self._state = "ready"
            if owner == "none":
                return None
            if monotonic() >= expiry:
                raise DeskError("Lease expired during transfer.")
            self._lease = Lease(epoch, owner, expiry)
            self._state = "controlled"
            return self._lease

    def grant_agent(self, ttl_s: float = 30) -> Lease:
        lease = self._switch("agent", ttl_s)
        assert lease is not None
        return lease

    def takeover(self, ttl_s: float = 60) -> Lease:
        lease = self._switch("human", ttl_s)
        assert lease is not None
        return lease

    def release(self) -> None:
        self._switch("none", 30)

    def send(self, lease: Lease, event: GuestInput) -> None:
        with self._lock:
            self._expire()
            if self._lease is None or lease is not self._lease or self._view is None:
                raise DeskError("Missing, expired or revoked control lease.")
            if self._sending is not None:
                raise DeskError("Guest input is busy; no input was queued.")
            _validate(event, self._view, self._last_frame)
            self._last_frame = event.frame_id
            self._sending = epoch = self._epoch
            self._input_result = "admitted"

        def dispatch(backend: GuestBackend, deadline: float, cancel: Event) -> bool:
            # _run serializes adapters. Distinguish merely waiting for that
            # slot from handing the action to a backend. Mark before releasing
            # _lock; conflate racing writes with uncertainty, never success.
            with self._lock:
                if (epoch != self._epoch or cancel.is_set()
                        or monotonic() >= min(deadline, lease.expires_at)):
                    return False
                self._input_result = "awaiting_ack"
            return backend.send(epoch, event, deadline, cancel)

        try:
            self._run(epoch, lease.expires_at, dispatch)
            with self._lock:
                self._expire()
                if epoch != self._epoch:
                    raise DeskError("Guest operation revoked.")
                self._input_result = "confirmed"
        finally:
            with self._lock:
                self._sending = None

    def _finish(self, expected: int | None, reason: str) -> dict:
        with self._lock:
            if (expected is not None and self._epoch != expected
                    or self._state in ("unavailable", "stopping", "stopped", "fault")):
                return self._status()
            opened = self._state != "idle"
            backend = self._backend
            self._advance("stopping")
            self._cancel.set()
            self._view = None
            self._reason = reason
            if opened:
                self._channel = "closing"
        channel_closed = False
        if opened and backend is not None:
            # Never queue Stop behind a hung write. The adapter must support abort.
            deadline = monotonic() + self._timeout
            try:
                if _bounded(lambda: backend.close(deadline), deadline) is not True:
                    raise DeskError("Missing close confirmation.")
                channel_closed = True
            except DeskError:
                reason = "Control revoked locally. Guest channel closure unconfirmed."
        with self._lock:
            if opened:
                self._channel = "close_acknowledged" if channel_closed else "close_unconfirmed"
            self._state = "fault" if reason else "stopped"
            self._reason = reason or (
                "Control channel closed. Guest shutdown was not checked." if opened
                else "No guest channel was opened.")
            return self._status()

    def stop(self) -> dict:
        return self._finish(None, "")


if __name__ == "__main__":
    print(json.dumps(AgentDesk().status(), sort_keys=True))

"""Synthetic host heartbeat/file integrity witness. No host focus/input claim."""
from collections import deque
from dataclasses import dataclass
from hashlib import sha256
import os
import re
from pathlib import Path
import stat
from threading import Event, Lock, Thread
from time import monotonic_ns


class Unproved(RuntimeError):
    pass


@dataclass(frozen=True)
class Witness:
    before_ns: int
    after_ns: int
    samples: int


class HostCanary:
    """Own a private fixture file, check it without reading any user files."""

    def __init__(self, fixture_dir: Path, cookie: bytes):
        self._root = Path(fixture_dir)
        s = self._root.lstat()
        if (self._root.resolve(strict=True) != self._root
                or not re.fullmatch(r"dusk-agent-host-proof\.[a-z0-9_]{8}", self._root.name)
                or not stat.S_ISDIR(s.st_mode)
                or s.st_uid != os.geteuid() or stat.S_IMODE(s.st_mode) != 0o700
                or type(cookie) is not bytes or not 32 <= len(cookie) <= 512
                or any(self._root.iterdir())):
            raise Unproved("unsafe host fixture")
        self._identity=(s.st_dev,s.st_ino)
        self._root_fd = os.open(self._root, os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY)
        original = os.fstat(self._root_fd)
        if (original.st_dev,original.st_ino) != self._identity:
            os.close(self._root_fd)
            raise Unproved("host fixture moved")
        try:
            fd=os.open("host-canary",os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW|os.O_WRONLY,0o600,
                       dir_fd=self._root_fd)
            with os.fdopen(fd,"wb") as f:
                f.write(cookie)
                f.flush()
                os.fsync(f.fileno())
            self._pin=self._snapshot()
        except BaseException:
            os.close(self._root_fd)
            raise
        self._stop=Event()
        self._ready=Event()
        self._invalid=False
        self._samples=deque(maxlen=240)
        self._gate=Lock()
        self._thread=Thread(target=self._walk,name="dusk-synthetic-host-witness",daemon=True)

    def _snapshot(self):
        s=self._root.lstat()
        if (s.st_dev,s.st_ino)!=self._identity or not stat.S_ISDIR(s.st_mode):
            raise Unproved("host fixture moved")
        fd=os.open("host-canary",os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=self._root_fd)
        with os.fdopen(fd,"rb") as f:
            a=os.fstat(f.fileno())
            if (not stat.S_ISREG(a.st_mode) or a.st_uid!=os.geteuid() or a.st_nlink!=1
                    or stat.S_IMODE(a.st_mode)!=0o600 or not 32<=a.st_size<=512):
                raise Unproved("host canary changed")
            blob=f.read(513)
            b=os.fstat(f.fileno())
        stamp=lambda z:(z.st_dev,z.st_ino,z.st_size,z.st_ctime_ns,z.st_mtime_ns)
        if len(blob)!=a.st_size or stamp(a)!=stamp(b):
            raise Unproved("host canary changed")
        return stamp(a),sha256(blob).digest()

    def _walk(self):
        while not self._stop.is_set():
            try:
                if self._snapshot()!=self._pin:
                    raise Unproved("host canary changed")
                t=monotonic_ns()
                with self._gate:
                    self._samples.append(t)
            except (OSError,Unproved):
                with self._gate:
                    self._invalid=True
                return
            finally:
                self._ready.set()
            self._stop.wait(.05)

    def __enter__(self):
        self._thread.start()
        if not self._ready.wait(1):
            self.__exit__(None,None,None)
            raise Unproved("host heartbeat did not start")
        return self

    def check(self, dispatch_ns: int, effect_ns: int) -> Witness:
        """Require independent host work evidence before, during, and after action."""
        if (type(dispatch_ns) is not int or type(effect_ns) is not int
                or not 0<dispatch_ns<effect_ns<=monotonic_ns()
                or effect_ns-dispatch_ns>10_000_000_000):
            raise Unproved("invalid guest action window")
        with self._gate:
            samples=tuple(self._samples)
            failed=self._invalid
        if failed or self._snapshot()!=self._pin:
            raise Unproved("host canary changed")
        before=[n for n in samples if n<=dispatch_ns]
        during=[n for n in samples if dispatch_ns<n<effect_ns]
        after=[n for n in samples if n>=effect_ns]
        if (not before or not during or not after
                or dispatch_ns-before[-1]>250_000_000 or after[0]-effect_ns>250_000_000
                or any(y-x>250_000_000 for x,y in zip([before[-1],*during],[*during,after[0]]))):
            raise Unproved("host progress not witnessed")
        return Witness(before[-1],after[0],len(during))

    def __exit__(self,*_):
        self._stop.set()
        self._thread.join(1)
        if self._thread.is_alive():
            # Leave the descriptor owned by the still-live witness, never reuse it.
            raise Unproved("host witness still running")
        os.close(self._root_fd)

"""One optional host-only UART0 QMP observation of a failed boot."""
import json
import socket
import time


BUDGET = 0.75
HANDSHAKE_LIMIT = 4096
CAPABILITY_ID = "dusk-uart0-capabilities"
CHANNEL = "dusk_boot_observer"


def _unique(items):
    result = {}
    for key, value in items:
        if key in result:
            raise ValueError("duplicate QMP member")
        result[key] = value
    return result


def _object(line):
    return json.loads(line.decode("ascii"), object_pairs_hook=_unique)


def _greeting(value):
    if type(value) is not dict or set(value) != {"QMP"}:
        return False
    info = value["QMP"]
    if type(info) is not dict or set(info) != {"version", "capabilities"}:
        return False
    version, caps = info["version"], info["capabilities"]
    if type(version) is not dict or set(version) != {"qemu", "package"}:
        return False
    qemu, package = version["qemu"], version["package"]
    return (type(qemu) is dict and set(qemu) == {"major", "minor", "micro"}
            and all(type(n) is int and 0 <= n < 65536 for n in qemu.values())
            and type(package) is str and len(package) <= 512
            and type(caps) is list and len(caps) <= 16
            and all(type(c) is str and len(c) <= 64 for c in caps))


class ConsoleMonitor:
    """Anonymous extra monitor; never read/write the stock monitor or guest disk.

    The caller is responsible for arming only an authorized private boot and
    passing the already pinned, trusted parser namespace. The caller MUST
    close the inherited end in the parent promptly after launching QEMU.
    """

    def __init__(self, *, parser):
        self._parser = parser
        self._parent = self._child = None
        self._armed = self._launched = self._used = False
        self._buffer = bytearray()

    def __enter__(self):
        if self._parent is not None or self._armed or self._launched or self._used:
            raise ValueError("observer cannot be reused")
        self._parent, self._child = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
        return self

    def __exit__(self, *_exc):
        self.close()

    def close(self):
        for stream in (self._parent, self._child):
            if stream is not None:
                try:
                    stream.close()
                except OSError:
                    pass
        self._parent = self._child = None
        self._buffer.clear()

    def augment_args(self, args):
        if self._child is None or self._armed:
            raise ValueError("observer is not ready")
        stock = list(args)
        if (stock.count("-qmp") != 1 or "-mon" in stock
                or stock[stock.index("-qmp") + 1:stock.index("-qmp") + 2] != ["stdio"]):
            raise ValueError("unexpected stock monitor layout")
        amended = self._parser.enabled_args(stock, enabled=True)
        fd = self._child.fileno()
        self._armed = True
        return amended + ["-chardev", f"socket,id={CHANNEL},fd={fd}",
                          "-mon", f"chardev={CHANNEL},mode=control"]

    @property
    def pass_fds(self):
        if self._child is None or not self._armed:
            raise ValueError("observer descriptor is not ready")
        return (self._child.fileno(),)

    def parent_after_launch(self):
        if self._child is None or not self._armed:
            raise ValueError("observer was not armed")
        self._child.close()
        self._child = None
        self._launched = True

    @staticmethod
    def _remaining(deadline):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("QMP observation expired")
        return remaining

    def _send(self, request, deadline):
        command = json.dumps(request, separators=(",", ":")).encode("ascii") + b"\n"
        self._parent.settimeout(self._remaining(deadline))
        self._parent.sendall(command)

    def _line(self, limit, deadline):
        while True:
            self._remaining(deadline)
            newline = self._buffer.find(b"\n")
            if newline != -1:
                if newline >= limit:
                    raise ValueError("oversized QMP line")
                line = bytes(self._buffer[:newline + 1])
                del self._buffer[:newline + 1]
                if b"\r" in line[:-1].removesuffix(b"\r"):
                    raise ValueError("invalid QMP framing")
                return line
            if len(self._buffer) >= limit:
                raise ValueError("oversized QMP line")
            self._parent.settimeout(self._remaining(deadline))
            part = self._parent.recv(min(4096, limit + 1 - len(self._buffer)))
            if not part:
                raise EOFError("incomplete QMP line")
            self._buffer.extend(part)

    def _quiet(self, deadline, *, allow_eof=False):
        # Reject already queued surplus without waiting for an unrelated event.
        self._remaining(deadline)
        if self._buffer:
            return False
        self._parent.setblocking(False)
        try:
            trailing = self._parent.recv(1)
        except BlockingIOError:
            return True
        return allow_eof and trailing == b""

    def read_failed_console(self, stage):
        if self._used or not self._launched or self._parent is None:
            return None
        request = self._parser.failure_request(stage, enabled=True)
        if request is None:
            return None
        self._used = True
        deadline = time.monotonic() + BUDGET
        try:
            if not _greeting(_object(self._line(HANDSHAKE_LIMIT, deadline))):
                return None
            if not self._quiet(deadline):
                return None
            self._send({"execute": "qmp_capabilities", "id": CAPABILITY_ID}, deadline)
            reply = _object(self._line(HANDSHAKE_LIMIT, deadline))
            if (reply != {"id": CAPABILITY_ID, "return": {}}
                    or not self._quiet(deadline)):
                return None
            self._send(request, deadline)
            row = self._line(self._parser.REPLY_LIMIT, deadline)
            if not self._quiet(deadline, allow_eof=True):
                return None
            milestone = self._parser.failure_milestone(stage, row, enabled=True)
            self._remaining(deadline)
            return milestone if milestone in self._parser.EVIDENCE else None
        except (OSError, EOFError, ValueError, RecursionError):
            return None
        finally:
            # QEMU still owns the other endpoint. Keep this one open until
            # the caller reaps it so a disconnect cannot alter stock evidence.
            self._buffer.clear()

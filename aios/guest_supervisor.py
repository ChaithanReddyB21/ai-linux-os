"""Disposable Linux/KVM guest lifecycle only. Never a desktop input provider."""
from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import shutil
import socket
import stat
import struct
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from threading import Event, Lock, Thread
from time import monotonic
from typing import Callable

_QEMU = Path("/usr/bin/qemu-system-x86_64")
_SCRATCH = Path("/var/tmp")
_MIB = 1024 * 1024
_KVM_GET_API_VERSION = 0xAE00  # Linux x86-64 UAPI: _IO(KVMIO, 0x00).
_KVM_API_VERSION = 12


class GuestError(RuntimeError):
    """No guest readiness was confirmed. Never retry against the owner's PC."""


@dataclass(frozen=True, slots=True)
class PinnedFile:
    path: Path
    sha256: str


@dataclass(frozen=True, slots=True)
class GuestConfig:
    disk: PinnedFile
    uefi_code: PinnedFile
    uefi_vars: PinnedFile


def _seconds(value: float, ceiling: int) -> float:
    if type(value) not in (int, float) or not 0 < value <= ceiling:
        raise GuestError("Invalid guest time budget.")
    return float(value)


def _require_qemu() -> None:
    try:
        binary = _QEMU.resolve(strict=True)
        mode = binary.stat().st_mode
        if (not stat.S_ISREG(mode) or mode & (stat.S_ISUID | stat.S_ISGID)
                or not os.access(binary, os.X_OK)):
            raise GuestError("Missing or privileged QEMU executable.")
        for entry in (binary, *binary.parents, *_QEMU.parents):
            info = entry.stat()
            if info.st_uid != 0 or info.st_mode & 0o022:
                raise GuestError("Untrusted QEMU installation.")
    except OSError:
        raise GuestError("A system QEMU installation is required.") from None


def host_checks() -> dict:
    """Read-only hints for the local Workbench. Never used to admit a guest."""
    supported = sys.platform == "linux" and platform.machine() == "x86_64"
    checks = {"linux_x64": supported, "qemu": None, "kvm_device": None}
    if not supported:
        return checks
    try:
        _require_qemu()
    except (GuestError, RuntimeError):  # Path.resolve can encounter a symlink loop.
        checks["qemu"] = False
    else:
        checks["qemu"] = True
    try:
        checks["kvm_device"] = stat.S_ISCHR(os.lstat("/dev/kvm").st_mode)
    except OSError:
        checks["kvm_device"] = False
    return checks


def _require_host() -> None:
    if sys.platform != "linux" or platform.machine() != "x86_64":
        raise GuestError("This guest requires x86-64 Linux and KVM.")
    if 0 in (os.getuid(), os.geteuid(), os.getgid(), os.getegid()):
        raise GuestError("Never run the guest supervisor as root.")
    _require_qemu()
    try:
        fd = os.open("/dev/kvm", os.O_RDWR | os.O_CLOEXEC | os.O_NOFOLLOW)
        try:
            if not stat.S_ISCHR(os.fstat(fd).st_mode):
                raise GuestError("Expected a KVM character device.")
            # Linux-only import: Workbench must still import on Windows.
            import fcntl
            try:
                version = fcntl.ioctl(fd, _KVM_GET_API_VERSION)
            except OSError:
                raise GuestError("Cannot query the KVM API version.") from None
            if version != _KVM_API_VERSION:
                raise GuestError("Unsupported KVM API version.")
        finally:
            os.close(fd)
    except OSError:
        raise GuestError("Unprivileged access to KVM is required.") from None
    tmp = _SCRATCH.lstat()
    if (not stat.S_ISDIR(tmp.st_mode) or tmp.st_uid != 0
            or not tmp.st_mode & stat.S_ISVTX):
        raise GuestError("Unsafe guest scratch directory.")


def _copy(source: PinnedFile, dest: Path, limit: int, check: Callable[[], None]) -> None:
    """Never hand QEMU a supplied path. Verify the actual private copy's bytes."""
    if (type(source) is not PinnedFile or not isinstance(source.path, Path)
            or not source.path.is_absolute() or source.path.resolve(strict=True) != source.path
            or type(source.sha256) is not str
            or not re.fullmatch("[0-9a-f]{64}", source.sha256)):
        raise GuestError("Expected a canonical local file and a trusted SHA-256.")
    initial = source.path.lstat()
    if not stat.S_ISREG(initial.st_mode) or not 0 < initial.st_size <= limit:
        raise GuestError("Invalid guest file type or size.")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    digest = hashlib.sha256()
    with os.fdopen(os.open(source.path, flags), "rb") as inp, dest.open("xb") as out:
        if not os.path.samestat(initial, os.fstat(inp.fileno())):
            raise GuestError("Guest file changed before copy.")
        remaining = initial.st_size
        while remaining:
            check()
            chunk = inp.read(min(remaining, _MIB))
            if not chunk:
                raise GuestError("Guest file changed during copy.")
            remaining -= len(chunk)
            digest.update(chunk)
            out.write(chunk)
        if inp.read(1) or digest.hexdigest() != source.sha256:
            raise GuestError("Guest file does not match the approved digest.")


def _check_disk(disk: Path) -> None:
    """Strict subset: unencrypted, standalone QCOW2 v3, no incompatible flags."""
    with disk.open("rb") as f:
        header = f.read(104)
    if len(header) != 104 or header[:8] != b"QFI\xfb\x00\x00\x00\x03":
        raise GuestError("Guest disk must be QCOW2 v3.")
    backing, name_len, cluster_bits, size, encryption = struct.unpack_from(">QIIQI", header, 8)
    incompatible = struct.unpack_from(">Q", header, 72)[0]
    if (backing or name_len or encryption or incompatible or not 9 <= cluster_bits <= 21
            or not 0 < size <= 256 * 1024 * _MIB):
        raise GuestError("Unsupported or dependent guest disk.")


def _spawn(folder: Path, monitor: socket.socket) -> subprocess.Popen:
    # QMP uses a private inherited Unix stream, not a pathname or listening port.
    # Hold CPUs paused until the monitor is confirmed and cancellation rechecked.
    argv = [
        str(_QEMU), "-no-user-config", "-nodefaults", "-no-reboot", "-S",
        "-machine", "q35,accel=kvm", "-cpu", "host", "-smp", "2", "-m", "4096",
        "-sandbox", "on,obsolete=deny,elevateprivileges=deny,spawn=deny,resourcecontrol=deny",
        "-nic", "none", "-display", "none", "-device", "virtio-vga",
        "-serial", "none", "-parallel", "none", "-monitor", "none", "-qmp", "stdio",
        "-drive", "if=pflash,format=raw,unit=0,readonly=on,file=code.fd",
        "-drive", "if=pflash,format=raw,unit=1,file=vars.fd",
        "-drive", "if=virtio,format=qcow2,file=disk.qcow2",
    ]
    return subprocess.Popen(
        argv, cwd=folder, env={"HOME": str(folder), "TMPDIR": str(folder), "LC_ALL": "C"},
        stdin=monitor, stdout=monitor, stderr=subprocess.DEVNULL, close_fds=True,
        shell=False, start_new_session=True, umask=0o077,
    )


def _negotiate(stream: socket.socket, check: Callable[[], None]) -> None:
    pending = bytearray()
    stream.settimeout(0.1)

    def receive() -> dict:
        while b"\n" not in pending:
            check()
            try:
                part = stream.recv(4096)
            except TimeoutError:
                continue
            if not part or len(pending) + len(part) > 65536:
                raise GuestError("Invalid guest monitor stream.")
            pending.extend(part)
        line, _, rest = pending.partition(b"\n")
        pending[:] = rest
        value = json.loads(line)
        if not isinstance(value, dict):
            raise GuestError("Invalid guest monitor message.")
        return value

    if not isinstance(receive().get("QMP"), dict):
        raise GuestError("Expected a QMP greeting.")
    for command in ("qmp_capabilities", "cont", "query-status"):
        check()
        stream.sendall(json.dumps({"execute": command, "id": command}).encode() + b"\r\n")
        while True:
            check()
            reply = receive()
            if "event" not in reply:
                break
        if (reply.get("id") != command or "error" in reply
                or not isinstance(reply.get("return"), dict)):
            raise GuestError("QEMU refused a lifecycle command.")
    state = reply["return"]
    if state.get("running") is not True or state.get("status") != "running":
        raise GuestError("Guest CPU startup was not confirmed.")


class GuestSupervisor:
    """One-shot supervisor. Successful start confirms running vCPUs only.

    An owner must call stop even if the session is abandoned. A False return
    means shutdown or scratch removal remains unconfirmed; do not start a
    replacement. The lifecycle worker alone owns the process and private files.
    """

    def __init__(self, config: GuestConfig):
        if type(config) is not GuestConfig:
            raise GuestError("Explicit guest configuration is required.")
        self._config = config
        self._lock = Lock()
        self._started = False
        self._cancel = Event()
        self._ready = Event()
        self._ended = Event()
        self._clean = False
        self._failure = ""

    def start(self, *, timeout_s: float = 180, cancelled: Event | None = None) -> None:
        deadline = monotonic() + _seconds(timeout_s, 600)
        external = cancelled if cancelled is not None else Event()
        with self._lock:
            if self._started or self._cancel.is_set() or external.is_set():
                raise GuestError("Guest launch cancelled or already attempted.")
            self._started = True
            worker = Thread(target=self._run, args=(deadline, external),
                            daemon=True, name="guest-lifecycle")
            try:
                worker.start()
            except RuntimeError:
                self._clean = True
                self._ended.set()
                raise GuestError("Cannot start guest lifecycle worker.") from None
        try:
            while not self._ready.wait(min(0.05, max(0.0, deadline - monotonic()))):
                if self._cancel.is_set() or external.is_set() or monotonic() >= deadline:
                    break
            if self._failure:
                raise GuestError(self._failure)
            if self._cancel.is_set() or external.is_set():
                raise GuestError("Guest launch cancelled.")
            if not self._ready.is_set() or monotonic() >= deadline:
                raise GuestError("Guest launch timed out.")
            if self._ended.is_set():
                raise GuestError("Guest exited during launch.")
        except BaseException:
            self._cancel.set()
            raise

    def stop(self, *, timeout_s: float = 3) -> bool:
        budget = _seconds(timeout_s, 10)
        self._cancel.set()
        with self._lock:
            if not self._started:
                return True
        return self._ended.wait(budget) and self._clean

    def _run(self, deadline: float, external: Event) -> None:
        folder = monitor = child = None

        def check() -> None:
            if self._cancel.is_set() or external.is_set():
                raise GuestError("Guest launch cancelled.")
            if monotonic() >= deadline:
                raise GuestError("Guest launch timed out.")
            if child is not None and child.poll() is not None:
                raise GuestError("QEMU exited before readiness.")

        try:
            check()
            _require_host()
            check()
            folder = Path(tempfile.mkdtemp(prefix="aios-", dir=_SCRATCH))
            _copy(self._config.disk, folder / "disk.qcow2", 64 * 1024 * _MIB, check)
            _check_disk(folder / "disk.qcow2")
            _copy(self._config.uefi_code, folder / "code.fd", 32 * _MIB, check)
            _copy(self._config.uefi_vars, folder / "vars.fd", 32 * _MIB, check)
            check()
            monitor, endpoint = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
            with endpoint:
                check()
                child = _spawn(folder, endpoint)
            check()
            _negotiate(monitor, check)
            check()
            self._ready.set()
            while not self._cancel.wait(0.25):
                if external.is_set() or child.poll() is not None:
                    break
        except GuestError as exc:
            self._failure = str(exc)
        except Exception:
            # Never expose subprocess details, host paths or monitor payloads.
            self._failure = "Guest preparation or monitor startup failed."
        finally:
            self._cancel.set()
            self._ready.set()
            try:
                # Retain scratch when the child could still be using it.
                if child is None or _reap(child):
                    if folder is not None:
                        shutil.rmtree(folder)
                    self._clean = True
            except OSError:
                self._clean = False
            finally:
                if monitor is not None:
                    monitor.close()
                self._ended.set()


def _reap(child: subprocess.Popen) -> bool:
    for action in (child.terminate, child.kill):
        if child.poll() is not None:
            return True
        try:
            action()
        except ProcessLookupError:
            pass
        try:
            child.wait(timeout=1.0)
            return True
        except subprocess.TimeoutExpired:
            continue
    return child.poll() is not None

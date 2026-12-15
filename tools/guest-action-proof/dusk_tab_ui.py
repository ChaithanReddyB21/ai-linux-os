#!/usr/bin/env python3
"""Read-only, synthetic Dusk Wayland Tab fixture. No native test has run yet.

Launched as the disposable logged-in user: python3 -I -B <file> --test-only <nonce>.
Only the fixture's own Wayland keyboard events and surface are involved.
No content files, desktop input injection, camera, screenshot or browser.
"""
import array
import mmap
import os
from pathlib import Path
import pwd
import re
import socket
import stat
import struct
import sys
import time

WIDTH, HEIGHT = 360, 128
READY_SECONDS, NEXT_SECONDS = 90, 30  # host separately allows 20s after dispatch
TAB = 15  # Linux input-event-codes KEY_TAB, as sent by wl_keyboard
COLORS = {"background": 0x142238, "frame": 0xF2F3FA, "inactive": 0x29374F,
          "focus": 0x56E3BA, "text": 0xCEDAEE, "mark": 0xFFBB61}
INTERFACES = {"wl_compositor", "wl_shm", "wl_seat", "xdg_wm_base"}


class Reject(Exception):
    pass


def check(ok):
    if not ok:
        raise Reject()


def ints(*values):
    return struct.pack("=" + "I" * len(values), *values)


def words(data, count):
    check(len(data) == count * 4)
    return struct.unpack("=" + "I" * count, data)


def wstring(text):
    b = text.encode("ascii") + b"\0"
    return ints(len(b)) + b + b"\0" * ((-len(b)) % 4)


def packet(obj, op, data):
    n = len(data) + 8
    check(n % 4 == 0 and 8 <= n <= 65532 and 0 <= op <= 65535)
    return ints(obj, (n << 16) | op) + data


def draw(focus):
    """Native 360x128 XRGB8888, top left (0,0); own synthetic pixels only."""
    check(focus in (0, 1))
    def rgb(name):
        return ints(0xFF000000 | COLORS[name])
    pixels = bytearray(rgb("background") * (WIDTH*HEIGHT))
    def rect(x, y, w, h, color):
        row = rgb(color) * w
        for yy in range(y, y+h):
            offset = (yy*WIDTH+x)*4
            pixels[offset:offset+len(row)] = row
    rect(0, 0, WIDTH, 4, "frame")
    rect(0, HEIGHT-4, WIDTH, 4, "frame")
    rect(0, 4, 4, HEIGHT-8, "frame")
    rect(WIDTH-4, 4, 4, HEIGHT-8, "frame")
    # The asymmetric fixed glyph and two border centers let a private host
    # witness test both focus indicators without guessing a dock/desktop control.
    rect(17, 15, 13, 6, "mark")
    rect(17, 15, 6, 16, "mark")
    rect(34, 17, 48, 4, "text")
    for i, x in enumerate((24, 203)):
        rect(x, 44, 133, 55, "focus" if focus == i else "text")
        rect(x+4, 48, 125, 47, "inactive")
        for j in range(i+1):
            rect(x+53+j*15, 66, 8, 10, "text")
    return bytes(pixels)


class Wire:
    def __init__(self, sock):
        self.sock, self.data = sock, bytearray()

    def send(self, obj, op, *values, data=b"", fd=None):
        p = packet(obj, op, ints(*values) + data)
        if fd is None:
            self.sock.sendall(p)
        else:
            n = self.sock.sendmsg([p], [(socket.SOL_SOCKET, socket.SCM_RIGHTS,
                                       array.array("i", [fd]))])
            check(0 < n <= len(p))
            if n < len(p):
                self.sock.sendall(p[n:])

    def read(self, limit):
        while True:
            if len(self.data) >= 8:
                obj, header = struct.unpack_from("=II", self.data)
                n, op = header >> 16, header & 65535
                check(n >= 8 and n % 4 == 0)
                if len(self.data) >= n:
                    body = bytes(self.data[8:n])
                    del self.data[:n]
                    return obj, op, body
            remaining = limit - time.monotonic()
            check(remaining > 0)
            self.sock.settimeout(min(remaining, 1))
            try:
                payload, fd_messages, flags, _ = self.sock.recvmsg(4096, socket.CMSG_SPACE(64),
                                                                 socket.MSG_CMSG_CLOEXEC)
            except TimeoutError:
                continue
            for level, kind, content in fd_messages:
                if level == socket.SOL_SOCKET and kind == socket.SCM_RIGHTS:
                    desc = array.array("i")
                    desc.frombytes(content[:len(content) - len(content) % desc.itemsize])
                    for fd in desc:
                        os.close(fd)  # Do not read the compositor's keymap.
            check(payload and not flags & (socket.MSG_CTRUNC | socket.MSG_TRUNC))
            self.data.extend(payload)
            check(len(self.data) <= 69632)


class UI:
    REG, SYNC, COMPOSITOR, SHM, SEAT, XDG = range(2, 8)
    SURFACE, XDG_SURFACE, TOP, KEYBOARD = range(8, 12)
    POOL, BUF0, BUF1, FIRST_FRAME, NEXT_FRAME = range(12, 17)
    IDS = dict(zip(("wl_compositor", "wl_shm", "wl_seat", "xdg_wm_base"), range(4, 8)))

    def __init__(self, wire, nonce, receipt=print, clock=time.monotonic):
        self.wire, self.nonce, self.receipt, self.clock = wire, nonce, receipt, clock
        self.names = {}
        self.keyboard = self.focus = self.modifiers = self.first = self.ready = False
        self.xrgb = self.configured = self.pressed = self.second = self.finished = False
        self.bound = False
        self.deadline = self.clock() + READY_SECONDS

    def report(self, state):
        self.receipt("DUSK-AGENT-UI:" + self.nonce + ":" + state, flush=True)

    def begin(self):
        self.wire.send(1, 1, self.REG)
        self.wire.send(1, 0, self.SYNC)

    def registry(self, op, body):
        if op == 1:
            name, = words(body, 1)
            check(name not in self.names.values())
            return
        check(op == 0 and len(body) >= 16)
        name, length = struct.unpack_from("=II", body)
        padded = (length+3)&~3
        check(2 <= length <= 96 and len(body)==12+padded
              and body[8+length-1]==0 and not any(body[8+length:8+padded]))
        interface = body[8:8+length-1].decode("ascii")
        version, = words(body[8+padded:], 1)
        if interface in INTERFACES:
            check(name and version >= 1 and interface not in self.names)
            self.names[interface] = name

    def build(self):
        check(not self.bound and self.names.keys() == INTERFACES)
        self.bound = True
        for name, obj in self.IDS.items():
            self.wire.send(self.REG, 0, self.names[name], data=wstring(name)+ints(1,obj))
        self.wire.send(self.COMPOSITOR, 0, self.SURFACE)
        self.wire.send(self.XDG, 2, self.XDG_SURFACE, self.SURFACE)
        self.wire.send(self.XDG_SURFACE, 1, self.TOP)
        self.wire.send(self.TOP, 2, data=wstring("Dusk synthetic Tab fixture"))
        self.wire.send(self.TOP, 3, data=wstring("org.dusk.TabFixture"))
        for op in (7,8):  # Fixed app content bounds, no maximization.
            self.wire.send(self.TOP, op, WIDTH, HEIGHT)
        self.wire.send(self.SURFACE, 6)  # Initial, unbuffered xdg-shell commit.

    def make_buffers(self):
        check(self.xrgb)
        size = WIDTH*HEIGHT*4
        fd = os.memfd_create("dusk-tab-synthetic", os.MFD_CLOEXEC)
        try:
            os.ftruncate(fd, 2*size)
            with mmap.mmap(fd, 2*size, access=mmap.ACCESS_WRITE) as mapped:
                mapped[:size], mapped[size:] = draw(0), draw(1)
            self.wire.send(self.SHM, 0, self.POOL, 2*size, fd=fd)
        finally:
            os.close(fd)
        for i, buf in enumerate((self.BUF0,self.BUF1)):
            self.wire.send(self.POOL, 0, buf, size*i, WIDTH, HEIGHT, WIDTH*4, 1)
        self.wire.send(self.POOL, 1)  # Buffers keep the compositor pool live.

    def paint(self, focus):
        self.wire.send(self.SURFACE, 1, self.BUF0 if focus==0 else self.BUF1, 0, 0)
        self.wire.send(self.SURFACE, 2, 0, 0, WIDTH, HEIGHT)
        self.wire.send(self.SURFACE, 3, self.FIRST_FRAME if focus==0 else self.NEXT_FRAME)
        self.wire.send(self.SURFACE, 6)

    def key_event(self, op, body):
        if op == 0:
            words(body, 2)  # keymap FD was discarded without reading.
        elif op == 1:
            check(len(body)==12)
            _, surface, keys_length = words(body,3)
            check(surface==self.SURFACE and keys_length==0 and not self.focus)
            # Discard modifier state received without keyboard focus.
            self.modifiers = False
            self.focus = True
        elif op == 2:
            _, surface = words(body,2)
            check(surface==self.SURFACE and not self.ready)
            self.focus = self.modifiers = False
        elif op == 3:
            _, _, key, action = words(body,4)
            # Before our readiness receipt any key is unexpected. After it,
            # reject everything except one press and release of focused Tab.
            check(self.ready and self.focus and self.modifiers and key==TAB and not self.second)
            if not self.pressed:
                check(action==1)
                self.pressed=True
            else:
                check(action==0)
                self.second=True
                self.paint(1)
        elif op == 4:
            _, down, latched, _, _ = words(body,5)
            self.modifiers = not(down or latched)
            check(not self.ready or self.modifiers)
        else:
            raise Reject()

    def event(self, obj, op, body):
        if obj == 1:
            check(op==1)   # protocol errors abort; do not relay server text.
            words(body,1)
        elif obj == self.REG:
            self.registry(op, body)
        elif obj == self.SYNC:
            check(op==0)
            words(body,1)
            self.build()
        elif obj == self.SHM:
            check(op==0)
            value, = words(body,1)
            self.xrgb |= value==1
        elif obj == self.XDG:
            check(op==0)
            self.wire.send(self.XDG,3,*words(body,1))
        elif obj == self.SEAT:
            check(op==0)  # v1 has no name event
            caps, = words(body,1)
            if caps&2 and not self.keyboard:
                self.keyboard=True
                self.wire.send(self.SEAT,1,self.KEYBOARD)
            check(not self.keyboard or caps&2)
        elif obj == self.KEYBOARD:
            check(self.keyboard)
            self.key_event(op,body)
        elif obj == self.TOP:
            # xdg-shell v1: geometric bounds and wm capabilities do not exist.
            check(op==0 and len(body)>=12)
            width, height, size = struct.unpack_from("=III", body)
            check(width in (0,WIDTH) and height in (0,HEIGHT)
                  and size%4==0 and len(body)==12+size and size<=64)
        elif obj == self.XDG_SURFACE:
            check(op==0)
            self.wire.send(self.XDG_SURFACE,4,*words(body,1))
            if not self.configured:
                self.make_buffers()
                self.configured=True
                self.paint(0)
        elif obj == self.SURFACE:
            check(op in (0,1))
            words(body,1)
        elif obj in (self.BUF0, self.BUF1):
            check(op==0 and not body)
        elif obj == self.FIRST_FRAME:
            check(op==0 and self.configured and not self.first)
            words(body,1)
            self.first=True
        elif obj == self.NEXT_FRAME:
            check(op==0 and self.ready and self.second and self.focus and self.modifiers)
            words(body,1)
            check(not self.finished)
            self.finished=True
            self.report("TABBED")
        else:
            raise Reject()
        if not self.ready and self.first and self.focus and self.modifiers:
            self.ready=True
            self.deadline=self.clock()+NEXT_SECONDS
            self.report("READY")


def connect():
    uid = os.getuid()
    check(uid > 0 and uid == os.geteuid() and sys.byteorder == "little")
    root = Path("/run/user") / str(uid)
    name = os.environ.get("WAYLAND_DISPLAY","")
    check(os.environ.get("XDG_RUNTIME_DIR")==str(root)
          and re.fullmatch(r"wayland-[0-9]{1,5}",name))
    info = root.lstat()
    check(stat.S_ISDIR(info.st_mode) and info.st_uid==uid and not info.st_mode&0o077)
    path = root/name
    info = path.lstat()
    check(stat.S_ISSOCK(info.st_mode) and info.st_uid==uid)
    sock = socket.socket(socket.AF_UNIX,socket.SOCK_STREAM|socket.SOCK_CLOEXEC)
    try:
        sock.settimeout(3)
        sock.connect(str(path))
        pid,peer,_=words(sock.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12),3)
        check(pid>1 and peer==uid and Path(f"/proc/{pid}/comm").read_bytes()==b"kwin_wayland\n")
    except BaseException:
        sock.close()
        raise
    return sock


def check_guest_ready(nonce):
    """Fail closed before creating a window outside the disposable fixture."""
    uid = os.geteuid()
    check(uid > 0 and os.getuid() == uid and pwd.getpwuid(uid).pw_name == "duskkiosk")
    check(Path("/sys/firmware/efi").is_dir() and Path("/run/ostree-booted").is_file()
          and Path("/sys/fs/selinux/enforce").read_text().strip() == "1")
    ready = Path("/run/dusk-agent-fixture")
    info = ready.lstat()
    check(ready.resolve(strict=True) == ready and stat.S_ISDIR(info.st_mode)
          and info.st_uid == 0 and not info.st_mode & 0o022)
    fd = os.open(ready / "guest-ready", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        check(stat.S_ISREG(info.st_mode) and info.st_uid == 0 and info.st_nlink == 1
              and not info.st_mode & 0o022 and 1 <= info.st_size <= 256)
        row = stream.read(257)
    boot = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    check(re.fullmatch(r"[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}", boot))
    check(row == f"DUSK_AGENT_GUEST_V1:{nonce}:{boot}:{uid}\n".encode("ascii"))


def main(args):
    check(len(args) == 2 and args[0] == "--test-only"
          and re.fullmatch(r"[a-f0-9]{32}", args[1])
          and sys.flags.isolated and sys.dont_write_bytecode)
    nonce = args[1]
    check_guest_ready(nonce)
    with connect() as sock:
        wire=Wire(sock)
        fixture=UI(wire,nonce)
        fixture.begin()
        # Keep the second scanout visible for the host witness; this client
        # does not request desktop privileges, arrange input, or power off.
        hold=None
        for _ in range(2048):
            try:
                fixture.event(*wire.read(hold if hold is not None else fixture.deadline))
            except Reject:
                if hold is not None and time.monotonic()>=hold:
                    return 0
                raise
            if fixture.finished and hold is None:
                hold=time.monotonic()+20
        raise Reject()


if __name__=="__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except (Reject,OSError,ValueError,struct.error):
        sys.exit("BLOCKED DUSK_AGENT_UI")


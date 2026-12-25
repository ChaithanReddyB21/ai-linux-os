#!/usr/bin/env python3
"""Private disposable guest-only KDE launch proof. Not a product launcher."""
import base64
from contextlib import redirect_stdout
import hashlib
import io
import os
from pathlib import Path
import re
import stat
import sys
from types import ModuleType
import zlib

HERE = Path(__file__).resolve().parent
PLASMA_PIN = "fb71821d6a24cbfb9a9c83ac73b444310fd6ecc99decd932418970a3a5e0580d"
GATES = ("GUEST","SESSION","ENTRY","FRESH","DISPATCH","LISTENER","BROWSER","DOCUMENT",
         "ACCESSIBILITY","HISTORY","AI","CHANGED","RECEIPT")
PHASES = ("OBS_HOME", "OBS_BRIDGE", "OBS_ISOLATION", "OBS_SESSION", "OBS_ENTRY", "OBS_FRESH",
          "OBS_ATSPI", "OBS_CLOCK", "OBS_DISPATCH", "OBS_RECHECK", "OBS_PROCS", "OBS_DOCUMENT",
          "OBS_HISTORY", "OBS_AI")
GATES += PHASES
# Used in both private guest readers. The publisher deliberately links an
# exclusive temporary file before unlinking its temporary name. A second
# link is never accepted: allow only that exact short publication window.
BRIDGE_READER = r'''
def bridge_bytes(path, uid, limit):
    import os, stat, time
    def need(ok):
        if not ok:
            raise ValueError("RECEIPT")
    try:
        first = path.lstat()
    except FileNotFoundError:
        return None
    def matches(s):
        return (s.st_dev == first.st_dev and s.st_ino == first.st_ino
                and stat.S_ISREG(s.st_mode) and stat.S_IMODE(s.st_mode) == 0o600
                and s.st_uid == uid and 0 < s.st_size <= limit)
    need(matches(first))
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        end = time.monotonic() + 1
        while True:
            seen = os.fstat(fd)
            need(matches(seen) and matches(path.lstat()))
            if seen.st_nlink == 1:
                break
            need(seen.st_nlink == 2 and time.monotonic() < end)
            try:
                pending = path.with_suffix(".pending").lstat()
            except FileNotFoundError:
                # The publisher may just have unlinked the temporary name.
                need(os.fstat(fd).st_nlink == 1)
                continue
            need(matches(pending))
            time.sleep(.01)
        data = os.read(fd, limit + 1)
        for s in (os.fstat(fd), path.lstat()):
            need(matches(s) and s.st_nlink == 1 and s.st_size == len(data)
                 and s.st_mtime_ns == seen.st_mtime_ns and s.st_ctime_ns == seen.st_ctime_ns)
        return data
    finally:
        os.close(fd)
'''
READBACK = BRIDGE_READER + r'''
bridge = P("/run/dusk-launch-bridge")
st = bridge.lstat()
check_bridge = (stat.S_ISDIR(st.st_mode) and not bridge.is_symlink()
                and st.st_uid == u.pw_uid and stat.S_IMODE(st.st_mode) == 0o700)
if not check_bridge:
    check(False, "LAUNCHER_RECEIPT")
go = bridge / ("go-" + nonce)
receipt = bridge / ("receipt-" + nonce)
os.umask(0o077)
pending = go.with_suffix(".pending")
with pending.open("x") as f:
    f.write(nonce)
os.link(pending, go)
pending.unlink()
stop = time.monotonic() + 160
while not os.path.lexists(receipt) and time.monotonic() < stop:
    time.sleep(1)
try:
    raw = bridge_bytes(receipt, u.pw_uid, 64)
    result = raw.decode("ascii") if raw is not None else "RECEIPT"
except (OSError, ValueError):
    result = "RECEIPT"
if result in __LAUNCHER_REASONS__:
    emit("REJECT_LAUNCHER_" + result)
    sys.exit(1)
ok = result == "REGISTERED_LAUNCH_ACTIVE_DOCUMENT_AI_OFF"
check(ok and ready() == current and secure(), "REGISTERED_LAUNCH_ACTIVE_DOCUMENT_AI_OFF")
'''.replace('__LAUNCHER_REASONS__', repr(GATES))
SETUP_CODE = '''
# In the fresh test user's profile only. Never edit the disk or /etc/xdg.
import base64, zlib
probe = P("/run/dusk-kde-launcher-observe.py")
with probe.open("xb") as f:
    f.write(zlib.decompress(base64.b85decode(__PACKED__)))
    os.fchmod(f.fileno(), 0o444)
target = P(u.pw_dir).resolve(strict=True) / ".config" / "autostart"
target.mkdir(mode=0o700)
os.chown(target, u.pw_uid, u.pw_gid)
entry = target / "dusk-kde-fixture.desktop"
with entry.open("xb") as f:
    f.write(b"[Desktop Entry]\\nType=Application\\nName=Dusk fixture observer\\nOnlyShowIn=KDE;\\nExec=/usr/bin/python3 -I -B /run/dusk-kde-launcher-observe.py\\nTerminal=false\\n")
    os.fchmod(f.fileno(), 0o600)
    os.fchown(f.fileno(), u.pw_uid, u.pw_gid)
read("/usr/sbin/restorecon", str(probe), str(target), str(entry))
'''
PASS = "PASS PRIVATE_REGISTERED_KDE_WORKBENCH ACTIVE_FIREFOX_DOCUMENT AI_OFF BASE_UNCHANGED"


def once(s, a, b):
    if s.count(a) != 1:
        raise ValueError("SOURCE_SHAPE")
    return s.replace(a, b)


def packed(s):
    return base64.b85encode(zlib.compress(s.encode(), 9)).decode()


def embed(s):
    # Source is repository-controlled guest test code. Bound firmware storage.
    return ("import base64,zlib\nexec(compile(zlib.decompress(base64.b85decode("
            + repr(packed(s)) + ")),'dusk_guest','exec'))\n")


def profile():
    path = HERE / "plasma.py"
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != PLASMA_PIN:
        raise ValueError("PLASMA_PIN")
    mod = ModuleType("private_dusk_kde_fixture")
    mod.__file__ = str(path)
    exec(compile(raw, str(path), "exec"), mod.__dict__)
    setup, observe, make = mod.SETUP, mod.OBSERVE, mod.make_unit
    source = (HERE / "launcher_observations.py").read_text() + "\n" + BRIDGE_READER + "\n" + (HERE / "launcher_session.py.in").read_text()
    observe = once(observe, 'emit("DONE")', READBACK + '\nemit("DONE")')
    mod.STAGES = (*mod.STAGES[:-1], "REGISTERED_LAUNCH_ACTIVE_DOCUMENT_AI_OFF", "DONE")
    inherited = mod.markers
    def markers(raw, nonce, final=False):
        if len(raw) < 65536:
            prefix = ("DUSKDESK:" + nonce + ":REJECT_LAUNCHER_").encode()
            tagged = [r for r in raw.splitlines() if r.startswith(("DUSKDESK:" + nonce + ":").encode())]
            previous = [("DUSKDESK:" + nonce + ":" + label).encode() for label in mod.STAGES[:-2]]
            for row in tagged[len(previous):len(previous)+1]:
                if tagged[:-1] == previous and row.startswith(prefix):
                    code = row[len(prefix):]
                    if code in [g.encode() for g in GATES]:
                        raise mod.Failure("LAUNCHER_" + code.decode())
        return inherited(raw, nonce, final)
    mod.markers = markers
    def unit(nonce, is_setup):
        if not re.fullmatch("[a-f0-9]{32}", nonce):
            raise ValueError("NONCE")
        body = setup if is_setup else observe
        if is_setup:
            extra = once(SETUP_CODE, "__PACKED__", repr(packed(once(source, "DUSK_LAUNCH_NONCE", nonce))))
            body = once(body, 'emit("FIXTURE_READY")', extra + '\nemit("FIXTURE_READY")')
        body = body.replace("HOST_NONCE", nonce)
        # Build stock unit unchanged first, then swap its stdin code only.
        original = make(nonce, is_setup)
        before = base64.b64encode((setup if is_setup else mod.OBSERVE).replace("HOST_NONCE", nonce).encode()).decode()
        value = once(original, "StandardInputData=" + before + "\n",
                     "StandardInputData=" + base64.b64encode(embed(body).encode()).decode() + "\n")
        if not is_setup:
            value = once(value, "[Service]\n", "[Service]\nRuntimeDirectory=dusk-launch-bridge\nRuntimeDirectoryMode=0700\n")
        return value
    mod.make_unit = unit
    return mod


def preflight(m):
    for acc in ("tcg", "kvm"):
        a = m.arguments(acc, "a" * 32)
        if a.count("-nic") != 1 or a[a.index("-nic") + 1] != "none" or any(x in a for x in (
                "-netdev", "-fsdev", "-virtfs", "-chardev", "-usb", "-vnc", "-spice")):
            raise ValueError("VM_INTERFACES")
    return "PASS STATIC_REGISTERED_LAUNCH_PROFILE NO_VM"


def verify(m, stage):
    st = stage.lstat()
    if (stage != stage.resolve(strict=True) or not re.fullmatch(r"dusk\.[A-Za-z0-9]{8}", stage.name)
            or not stat.S_ISDIR(st.st_mode) or st.st_uid != os.geteuid() or stat.S_IMODE(st.st_mode) != 0o700):
        raise ValueError("STAGE")
    disk = stage / "out/dusk/dusk.qcow2"
    st = disk.lstat()
    if disk != disk.resolve(strict=True) or not stat.S_ISREG(st.st_mode) or st.st_uid != os.geteuid():
        raise ValueError("DISK")
    out = io.StringIO()
    with redirect_stdout(out):
        m.verify(disk)
    exp = ["PASS GUEST_POWEROFF NO_QMP_STORAGE_FAULTS", "PASS OVERLAY_CHECK BASE_UNCHANGED",
           "PASS PLM_KIOSK_WAYLAND KWIN_SHELL ENFORCING SESSION_STABLE",
           "PASS PLASMASHELL_THEME_BREEZE_DARK", "PASS PLASMASHELL_DOCK_LAUNCHER_IDENTITY"]
    lines = out.getvalue().splitlines()
    if (len(lines) != 6 or lines[:-1] != exp
            or not re.fullmatch(r"PASS QMP_FRAME [0-9]{3,4}x[0-9]{3,4} SHA256 [0-9a-f]{64}", lines[-1])):
        raise ValueError("RECEIPT")


def main(argv):
    if os.geteuid() == 0 or not sys.flags.isolated or not sys.dont_write_bytecode:
        raise ValueError("HOST")
    os.umask(0o077)
    m = profile()
    if argv == ["--preflight"]:
        print(preflight(m))
    elif len(argv) == 2 and argv[0] == "--test-only":
        preflight(m)
        try:
            verify(m, Path(argv[1]))
        except m.Failure as e:
            issue = e.args[0] if len(e.args) == 1 else ""
            print("BLOCKED " + (issue if issue in ["LAUNCHER_" + x for x in GATES] else "LAUNCHER_HOST_OR_DESKTOP"))
            return 1
        print(PASS)
    else:
        raise ValueError("ARGS")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except Exception:
        print("BLOCKED LAUNCHER_HOST")
        sys.exit(1)

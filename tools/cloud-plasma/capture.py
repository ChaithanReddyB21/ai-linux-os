"""Gate one QEMU framebuffer capture on a live, verified Plasma session."""
import hashlib
import io
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import time

from PIL import Image


# A flattened root cannot prove bootc labels. Keep this diagnostic flag local to
# the ephemeral QEMU child, never in the host, build recipe or release image.
GUEST_CMDLINE = ("rdinit=/init console=tty0 console=ttyS1,115200n8 "
                 "systemd.show_status=yes systemd.log_target=console systemd.log_color=0 "
                 "systemd.unit=multi-user.target "
                 "aios.preview=1 enforcing=0 panic=1")


CHECKPOINTS = (
    "SWITCH_ROOT", "SESSION_EXEC", "UID_OK", "RUNTIME_OK", "FEDORA_OK", "CLI_START",
    "BUS_WAIT", "BUS_READY", "PLASMA_START", "SEAT_OK", "WAYLAND_OK", "SHELL_OWNER",
    "KWIN_OWNER", "SHELL_API", "SESSION_FAILED",
)
# Guest logs are private, untrusted bytes. Only these hard-coded flags may escape.
BOOT_HINTS = {
    "SWITCH_FAILED": rb"switch_root:|Failed to execute /usr/lib/systemd/systemd",
    "KERNEL_PANIC": rb"Kernel panic",
    "SYSTEMD": rb"systemd\[1\]:|systemd [0-9]+.*running in system mode",
    "POLICY_ERROR": rb"Failed to load SELinux policy|Failed to load policy",
    "LABEL_ERROR": rb"Failed to set SELinux security context",
    "MOUNT_ERROR": rb"Failed to mount API filesystems",
    "FROZEN": rb"Freezing execution",
    "EMERGENCY": rb"emergency mode|emergency\.target",
    "LOGIND": rb"Started systemd-logind\.service",
    "LOGINS_ENABLED": rb"Finished systemd-user-sessions\.service",
    "USER_MANAGER": rb"Started user@18042\.service",
    "USER_MANAGER_FAILED": rb"Failed to start user@18042\.service",
    "UNIT_START": rb"Starting aios-check\.service",
    "UNIT_STARTED": rb"Started aios-check\.service",
    "UNIT_FAILED": rb"Failed to start aios-check\.service|aios-check\.service: Failed",
    "UNIT_SKIPPED": rb"aios-check\.service.*skipped|skipped.*aios-check\.service",
    "UNIT_TIMEOUT": rb"aios-check\.service.*timed out",
    "UNIT_USER": rb"aios-check\.service.*(217/USER|step USER)",
    "UNIT_PAM": rb"aios-check\.service.*(224/PAM|step PAM)",
    "UNIT_CWD": rb"aios-check\.service.*(200/CHDIR|step CHDIR)",
    "UNIT_IO": rb"aios-check\.service.*(20[89]/STD|222/STD|step STD)",
    "UNIT_EXEC": rb"aios-check\.service.*(203/EXEC|step EXEC)",
    "OOM": rb"Out of memory: Killed process|oom-kill:",
}


def failure_flags(serial, boot):
    seen = set(serial[:1024 * 1024].splitlines())
    stages = [name for name in CHECKPOINTS if b"CI_STAGE " + name.encode() in seen]
    text = re.sub(rb"\x1b\[[0-9;:]*[mK]", b"", boot[:2 * 1024 * 1024])
    units = [name for name, pattern in BOOT_HINTS.items() if re.search(pattern, text)]
    return "Stages: " + (",".join(stages) or "none") + "; boot hints: " + (",".join(units) or "none")


def private_sample(name):
    try:
        with open(name, "rb") as stream:
            return stream.read(2 * 1024 * 1024)
    except OSError:
        return b""


class Failure(Exception):
    pass


def require(test, message):
    if not test:
        raise Failure(message)


def proof(serial, payload):
    """Return a monotonic sample after at least two consecutive user-space probes."""
    require(len(serial) <= 1024 * 1024, "guest serial output too large")
    lines = serial.rpartition(b"\n")[0].decode("ascii", "replace").splitlines()
    stage, samples = 0, []
    for line in lines:
        require(line != "CI_STAGE SESSION_FAILED", "guest session preflight failed")
        if not line.startswith("AIOS_"):
            continue
        if stage == 0 and line == "AIOS_ROOT_MOUNTED":
            stage = 1
            continue
        if stage == 1 and line == "AIOS_APP_READY " + payload:
            stage = 2
            continue
        match = re.fullmatch(
            r"AIOS_PLASMA_ACTIVE ([a-f0-9]{64}) ([1-9]\d{0,7}) ([1-9]\d{0,7}) ([1-9]\d{0,2})", line
        )
        require(stage == 2 and match and match[1] == payload, "missing or invalid guest evidence")
        item = tuple(map(int, match.groups()[1:]))
        require(item[0] != item[1] and 5 <= item[2] <= 240, "invalid desktop sample")
        if samples:
            old = samples[-1]
            require(item[:2] == old[:2] and item[2] == old[2] + 1, "desktop lost or restarted")
        samples.append(item)
    return stage, samples[-1] if len(samples) >= 2 else None


def execute(stream, name, **args):
    request = {"execute": name, "arguments": args, "id": name}
    stream.write(json.dumps(request).encode() + b"\n")
    stream.flush()
    for _ in range(64):
        data = json.loads(stream.readline(65536))
        if data.get("id") == name:
            require("return" in data, "QEMU rejected " + name)
            return
    raise Failure("no response to " + name)


def screenshot():
    with socket.socket(socket.AF_UNIX) as sock:
        sock.settimeout(12)
        sock.connect("qmp.sock")
        with sock.makefile("rwb") as stream:
            require("QMP" in json.loads(stream.readline(65536)), "QMP handshake failed")
            execute(stream, "qmp_capabilities")
            execute(stream, "screendump", filename=str(Path("plasma.ppm").resolve()))


def validate_pixels(frame):
    require(frame.format == "PPM" and frame.mode == "RGB", "unexpected framebuffer format")
    w, h = frame.size
    require(800 <= w <= 2560 and 540 <= h <= 1600, "unexpected framebuffer dimensions")
    # Only analyze a sample. The saved proof itself is never cropped or modified.
    sample = frame.resize((128, 80))
    require(sample.getcolors(96) is None, "low-color screen; withholding proof")
    require(max(sample.convert("L").histogram()) < 0.9 * 128 * 80, "nearly blank frame")
    out = io.BytesIO()
    frame.save(out, format="PNG")
    require(out.tell() <= 4 * 1024 * 1024, "PNG exceeds test size bound")
    return out.getvalue()


def await_desktop(proc, payload):
    serial = Path("serial.log")
    started = time.monotonic()
    captured = None
    last_stage = 0
    while time.monotonic() - started < 550:
        require(proc.poll() is None, "QEMU exited before session proof")
        if serial.exists():
            require(serial.stat().st_size <= 1024 * 1024, "serial limit exceeded")
            stage, item = proof(serial.read_bytes(), payload)
            if stage > last_stage:
                last_stage = stage
                print(("Booting", "Guest root mounted", "Guest CLI verified")[stage], flush=True)
            if captured is not None:
                before, stamp = captured
                require(time.monotonic() - stamp < 45, "desktop probe did not continue")
                if item and item[2] > before[2]:
                    require(item[:2] == before[:2], "session changed after capture")
                    with Image.open("plasma.ppm") as im:
                        return validate_pixels(im), im.size, item
            elif item:
                # QMP is local only. No capture of the installer or login screen.
                screenshot()
                # A sample already written during screendump does not count.
                _, current = proof(serial.read_bytes(), payload)
                require(current and current[:2] == item[:2], "session changed during capture")
                captured = current, time.monotonic()
        time.sleep(0.5)
    raise Failure("timed out before real Plasma session verified")


def main(payload):
    require(os.geteuid() != 0, "QEMU must be unprivileged")
    require(re.fullmatch("[0-9a-f]{64}", payload), "bad build identity")
    for name in ("serial.log", "boot.log", "qmp.sock", "plasma.ppm", "plasma.png"):
        require(not os.path.lexists(name), "dirty working directory")
    args = [
        "/usr/bin/qemu-system-x86_64", "-nodefaults", "-no-user-config", "-no-reboot",
        "-machine", "q35,accel=tcg", "-cpu", "max", "-smp", "3", "-m", "5120",
        "-nic", "none", "-display", "none", "-monitor", "none", "-serial", "file:serial.log",
        "-serial", "file:boot.log",
        "-qmp", "unix:qmp.sock,server=on,wait=off", "-device", "virtio-vga,xres=1280,yres=800",
        "-device", "qemu-xhci", "-device", "usb-kbd", "-device", "usb-tablet",
        "-drive", "if=none,id=live,format=raw,file=root.sqfs,readonly=on",
        "-device", "virtio-blk-pci,drive=live", "-kernel", "kernel", "-initrd", "initrd",
        "-append", GUEST_CMDLINE,
        "-sandbox", "on,obsolete=deny,elevateprivileges=deny,spawn=deny,resourcecontrol=deny",
    ]
    print("Diagnostic guest only: requested permissive SELinux; no policy or release verification.", flush=True)
    proc = subprocess.Popen(args, stdin=subprocess.DEVNULL, env={"PATH": "/usr/bin:/bin", "HOME": os.getcwd()})
    try:
        png, (width, height), item = await_desktop(proc, payload)
    except Exception as exc:
        print(failure_flags(private_sample("serial.log"), private_sample("boot.log")), flush=True)
        if isinstance(exc, Failure):
            raise
        raise Failure("guest verification error; private details withheld") from None
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(8)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
    with open("plasma.png", "xb") as f:
        f.write(png)
    print(f"Fedora direct kernel, payload={payload}, plasma={item[0]}, kwin={item[1]}, probes={item[2]}")
    print(f"Framebuffer: {width}x{height}; SHA256 {hashlib.sha256(png).hexdigest()}")
    print("Diagnostic only. No SELinux label, bootc, UEFI, install, persistence or visual design certification.")


if __name__ == "__main__":
    try:
        main(sys.argv[1])
    except Failure as exc:
        raise SystemExit(str(exc)) from None

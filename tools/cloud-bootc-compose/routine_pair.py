#!/usr/bin/env python3
"""Opt-in, private regression only. No change to installed or graphical acceptance.

Run with Python -I -B. --preflight does not start any virtual machine.
--test-only STAGE SHA256 requires the existing trusted, disposable compose stage.
"""
import base64
import contextlib
import hashlib
import io
import os
from pathlib import Path
import re
import shutil
import stat
import sys
import types


HERE = Path(__file__).resolve().parent
BOOT_SHA = "1d60f280b833d70b8355e843d0da7364e4066a7003017ee58a90d0565bfe8c72"
GUEST_SHA = "e96cb1cf05c2d6e1f9a163ef26485231ea098349470f462d0595aa56bf371be1"
UNIT = "systemd.extra-unit.dusk-check.service"
ANCHOR = 'emit("BOOT:" + boot)\n'
LABEL = "DUSK-ROUTINE:"
LIMIT = 65535 - 8192  # Leave room for non-OEM SMBIOS tables. Not a firmware guarantee.
DIAGNOSTIC_STAGES = frozenset((
    "HOST", "PREFLIGHT", "SETUP", "FIRST_BOOT", "FIRST_DEADLINE", "FIRST_RECEIPT",
    "BETWEEN_BOOTS", "SECOND_BOOT", "SECOND_DEADLINE", "SECOND_RECEIPT", "CLEANUP",
))

FIRST_PRESTART = frozenset((
    "MONITOR_LIMIT", "MONITOR_UNKNOWN", "DISK_EVENT", "GUEST_EVENT", "MONITOR_ERROR",
    "HOST_DIAGNOSTIC", "NO_RESUME", "STOPPED", "RESUMED_SERIAL_EMPTY", "RESUMED_SERIAL_DATA",
))
DIAGNOSTIC_STAGES |= frozenset("FIRST_DEADLINE_" + label for label in FIRST_PRESTART)
DIAGNOSTIC_STAGES |= frozenset(("FIRST_DEADLINE_EARLY_UNIT_EXEC",
                                "FIRST_DEADLINE_EARLY_PYTHON_ENTRY"))
EARLY = "DUSK-EARLY"
CONSOLE_PARSER_SHA = "526398094e32a84861f9653531b6166ca2a313a727fccb0527c304b03d3ddff9"
CONSOLE_TRANSPORT_SHA = "bbb2820366ffbb2c9db905227a3e9f7696eac9451839e2d8bf0dfdcee4ea15e8"
CONSOLE_STAGES = frozenset(("FIRST_DEADLINE_RESUMED_SERIAL_EMPTY",
                            "FIRST_DEADLINE_RESUMED_SERIAL_DATA"))
CONSOLE_LABELS = frozenset(("KERNEL_CONSOLE", "INITRD_CONSOLE", "SWITCH_ROOT_REQUESTED",
                            "PROBE_UNIT_FAILURE_REPORTED"))


def public_failure(progress):
    stage = progress.get("stage")
    return "BLOCKED ROUTINE_" + (stage if type(stage) is str and stage in DIAGNOSTIC_STAGES else "HOST")


def require(ok):
    if not ok:
        raise ValueError("routine regression rejected")


def pinned(path, expected):
    require(path.is_file() and not path.is_symlink())
    data = path.read_bytes()
    require(hashlib.sha256(data).hexdigest() == expected)
    return data


def private_console_factory():
    def checked_module(filename, expected):
        path = HERE / filename
        source = pinned(path, expected)
        module = types.ModuleType("_" + path.stem)
        module.__file__ = str(path)
        exec(compile(source, str(path), "exec"), vars(module))
        return module

    parser = checked_module("dusk_boot_console.py", CONSOLE_PARSER_SHA)
    transport = checked_module("dusk_boot_console_transport.py", CONSOLE_TRANSPORT_SHA)
    return lambda: transport.ConsoleMonitor(parser=parser)


def wants_console(args):
    return len(args) == 4 and args[:2] == ["--test-only", "--diagnose-uart0"]


def failure_lines(progress, *, enabled=False):
    stage, label = progress.get("stage"), progress.get("uart0")
    primary = (public_failure(progress),)
    if (enabled is True and progress.get("uart0_setup_unavailable") is True
            and stage in ("SETUP", "FIRST_BOOT")):
        return primary + ("OBSERVED ROUTINE_UART0_UNAVAILABLE",)
    if (enabled is True and type(stage) is str and stage in CONSOLE_STAGES
            and type(label) is str and label in CONSOLE_LABELS):
        return primary + ("OBSERVED ROUTINE_UART0_" + label,)
    return primary


def private_boot():
    # A private namespace avoids modifying the stock boot or Plasma modules.
    # Use exactly the checked bytes; do not import side files or a cached .pyc.
    path = HERE / "boot.py"
    source = pinned(path, BOOT_SHA)
    module = types.ModuleType("_dusk_routine_boot")
    module.__file__ = str(path)
    exec(compile(source, str(path), "exec"), vars(module))
    return module


def early_lines(nonce):
    require(type(nonce) is str and re.fullmatch("[a-f0-9]{32}", nonce))
    prefix = f"{EARLY}:{nonce}:1:"
    return prefix + "UNIT_EXEC", prefix + "PYTHON_ENTRY"


def early_checkpoint(serial, nonce):
    # A fixed, complete phase-one witness only; do not infer from silence.
    if (type(serial) is not str or len(serial) >= 65536 or not serial.endswith("\n")
            or type(nonce) is not str or not re.fullmatch("[a-f0-9]{32}", nonce)):
        return None
    unit, python = early_lines(nonce)
    rows = [line.removesuffix("\r") for line in serial.split("\n")[:-1] if EARLY in line]
    if rows == [unit]:
        return "FIRST_DEADLINE_EARLY_UNIT_EXEC"
    if rows == [unit, python]:
        return "FIRST_DEADLINE_EARLY_PYTHON_ENTRY"
    return None


def candidate_args(boot, guest, args, nonce, phase):
    """Override only the private test unit; keep original boot and VM constraints."""
    unit = boot.probe_unit(nonce, phase)
    encoded, = re.findall(r"^StandardInputData=(\S+)$", unit, re.M)
    script = base64.b64decode(encoded, validate=True).decode("ascii")
    require(script.count(ANCHOR) == 1 and unit.count(encoded) == 1)
    candidate = script.replace(ANCHOR, ANCHOR + guest)
    if phase == 1:
        unit_marker, python_marker = early_lines(nonce)
        # The optional line precedes all imports and cannot replace stock START.
        py_line = repr("\n" + python_marker)
        candidate = ("try:\n    print(" + py_line + ", flush=True)\n"
                     "except OSError:\n    pass\n") + candidate
    compile(candidate, "<routine-guest>", "exec")
    packed = unit.replace(encoded, base64.b64encode(candidate.encode("ascii")).decode("ascii"))
    if phase == 1:
        cmd = "ExecStart=/usr/bin/python3 -I -B -\n"
        require(packed.count(cmd) == 1)
        # Fixed native stdout only; systemd ignores command exit failure.
        native = rf'ExecStartPre=-/usr/bin/printf "\n{unit_marker}\n"' + "\n"
        packed = packed.replace(cmd, native + cmd)
    out = list(args)
    indexes = [i + 1 for i, arg in enumerate(args) if arg == "-smbios"]
    require(len(indexes) == 2 and args[indexes[0]] == boot.credential(UNIT, unit)[-1])
    out[indexes[0]] = boot.credential(UNIT, packed)[-1]
    fields = [out[i] for i in indexes]
    prefix = "type=11,value="
    require(all(s.startswith(prefix) and s.isascii() and "," not in s[len(prefix):]
                for s in fields))
    size = 6 + sum(len(s) - len(prefix) + 1 for s in fields)
    require(size <= LIMIT)
    return out, size


def read_receipt(serial, nonce, phase, boot_id):
    # Called only AFTER pinned start() has checked original markers + QMP poweroff.
    tag = f"DUSK:{nonce}:{phase}:"
    lines = [s for s in serial.splitlines() if s.startswith(("DUSK:", LABEL))]
    require(all(s.startswith((tag, LABEL)) for s in lines))
    i, = [i for i, s in enumerate(lines) if s.startswith(LABEL)]
    require(0 < i < len(lines)-1 and lines[i-1] == tag + "BOOT:" + boot_id)
    require(lines[i+1] in (tag + "DISPLAY_MANAGER_ACTIVE", tag + "DISPLAY_MANAGER_UNCONFIRMED"))
    stage = "ROUTINE_SEEDED" if phase == 1 else "ROUTINE_DUE_ONCE"
    prefix = f"{LABEL}{nonce}:{phase}:{stage}:{boot_id}:"
    seal = lines[i].removeprefix(prefix)
    require(lines[i].startswith(prefix) and re.fullmatch("[a-f0-9]{64}", seal))
    return seal


def prepare():
    boot = private_boot()
    guest = pinned(HERE / "routine_guest.py.in", GUEST_SHA).decode("ascii")
    sizes = []
    for phase in (1, 2):
        nonce = "a" * 32
        args = boot.vm_args("tcg", nonce, phase)
        sizes.append(candidate_args(boot, guest, args, nonce, phase)[1])
    return boot, guest, sizes


def run_pair(boot, guest, disk, progress=None, *, diagnostic_factory=None):
    if progress is None:
        progress = {}
    progress.pop("uart0", None)
    progress.pop("uart0_setup_unavailable", None)
    progress["stage"] = "SETUP"
    # The private module's stock verify() still owns its ephemeral overlay,
    # nonce, bounds, cold launches, QMP, shutdown, qemu-img and base integrity.
    original_args, original_start = boot.vm_args, boot.start
    original_expired = boot.expired_boot
    original_prestart = boot.prestart_diagnostic
    seed = None
    completed = False
    first_nonce = None
    active_console = None

    def expired_boot(work, serial, nonce, phase, prior):
        nonlocal first_nonce
        if progress.get("stage") == "FIRST_BOOT":
            progress["stage"] = "FIRST_DEADLINE"
            if phase == 1:
                first_nonce = nonce
        elif progress.get("stage") == "SECOND_BOOT":
            progress["stage"] = "SECOND_DEADLINE"
        return original_expired(work, serial, nonce, phase, prior)

    def prestart_diagnostic(work, serial):
        # Use only the serial already read by the pinned missing-START classifier.
        label = original_prestart(work, serial)
        if (progress.get("stage") == "FIRST_DEADLINE" and
                type(label) is str and label in FIRST_PRESTART):
            progress["stage"] = "FIRST_DEADLINE_" + label
            if label == "RESUMED_SERIAL_DATA":
                checkpoint = early_checkpoint(serial, first_nonce)
                if checkpoint is not None:
                    progress["stage"] = checkpoint
        stage = progress.get("stage")
        if active_console is not None and type(stage) is str and stage in CONSOLE_STAGES:
            try:
                detail = active_console.read_failed_console(stage)
            except Exception:
                detail = None  # Never mask the original verifier failure.
            if type(detail) is str and detail in CONSOLE_LABELS:
                progress["uart0"] = detail
        return label

    def vm_args(accel, nonce, phase):
        args = original_args(accel, nonce, phase)
        return candidate_args(boot, guest, args, nonce, phase)[0]

    def start(work, accel, nonce, phase, prior):
        nonlocal seed, completed, active_console
        require(not completed and re.fullmatch("[0-9a-f]{32}", nonce))
        if phase == 1:
            require(seed is None and prior == "")
        else:
            require(phase == 2 and seed is not None and seed[:2] == (nonce, prior))
        progress["stage"] = "FIRST_BOOT" if phase == 1 else "SECOND_BOOT"
        if phase == 1 and diagnostic_factory is not None:
            with contextlib.ExitStack() as stack:
                try:
                    observer = stack.enter_context(diagnostic_factory())
                except Exception:
                    progress["uart0_setup_unavailable"] = True
                    raise
                active_console = observer
                try:
                    boot_id = original_start(work, accel, nonce, phase, prior, diagnostic=observer)
                finally:
                    active_console = None
        else:
            boot_id = original_start(work, accel, nonce, phase, prior)
        progress["stage"] = "FIRST_RECEIPT" if phase == 1 else "SECOND_RECEIPT"
        path = work / "serial"
        require(path.stat().st_size < 65536)
        serial = path.read_text(encoding="ascii", errors="replace")
        seal = read_receipt(serial, nonce, phase, boot_id)
        if phase == 1:
            seed = (nonce, boot_id, seal)
            progress['stage'] = 'BETWEEN_BOOTS'
        else:
            require(boot_id != prior and seal == seed[2])
            completed = True
            progress["stage"] = "CLEANUP"
        return boot_id

    boot.vm_args, boot.start, boot.expired_boot = vm_args, start, expired_boot
    boot.prestart_diagnostic = prestart_diagnostic
    try:
        # Do not report a stock success when an extra receipt is missing.
        with contextlib.redirect_stdout(io.StringIO()):
            boot.verify(disk)
        require(completed)
    finally:
        boot.vm_args, boot.start, boot.expired_boot = original_args, original_start, original_expired
        boot.prestart_diagnostic = original_prestart


def stage_disk(root, checksum):
    require(re.fullmatch("[0-9a-f]{64}", checksum))
    require(root.is_absolute() and re.fullmatch(r"dusk\.[A-Za-z0-9]{8}", root.name))
    require(root.resolve(strict=True) == root and root.is_dir())
    st = root.stat()
    require(st.st_uid == os.geteuid() and stat.S_IMODE(st.st_mode) == 0o700)
    disk = root / "out/dusk/dusk.qcow2"
    require(disk.resolve(strict=True) == disk and disk.is_file())
    st = disk.stat()
    require(st.st_uid == os.geteuid() and st.st_nlink == 1)
    return disk


def main(args, progress=None):
    if progress is None:
        progress = {}
    progress["stage"] = "PREFLIGHT"
    require(sys.flags.isolated and sys.dont_write_bytecode)
    boot, guest, sizes = prepare()
    if args == ["--preflight"]:
        print("PASS STATIC_ROUTINE_PAYLOAD", *sizes, "NO_VM")
        return
    progress["stage"] = "SETUP"
    with_console = wants_console(args)
    if with_console:
        args = [args[0], *args[2:]]
    require(len(args) == 3 and args[0] == "--test-only")
    require(os.geteuid() != 0 and sys.platform == "linux" and os.uname().machine == "x86_64")
    require(shutil.disk_usage("/tmp").free >= 8 * 1024**3)
    disk = stage_disk(Path(args[1]), args[2])
    boot.check_header(disk)
    require(boot.digest(disk) == args[2])
    os.umask(0o077)
    if with_console:
        try:
            factory = private_console_factory()
        except Exception:
            progress["uart0_setup_unavailable"] = True
            raise
        run_pair(boot, guest, disk, progress, diagnostic_factory=factory)
    else:
        run_pair(boot, guest, disk, progress)
    progress["stage"] = "CLEANUP"
    require(boot.digest(disk) == args[2])
    print("PASS PRIVATE_ROUTINE_TWO_COLD_BOOTS DUE_ONCE GUEST_POWEROFF BASE_UNCHANGED")


if __name__ == "__main__":
    progress = {}
    try:
        main(sys.argv[1:], progress)
    except Exception:
        for line in failure_lines(progress, enabled=wants_console(sys.argv[1:])):
            print(line, flush=True)
        sys.exit(1)

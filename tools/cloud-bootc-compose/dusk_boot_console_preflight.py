#!/usr/bin/env python3
"""Explicit hosted QEMU transport smoke. No machine, firmware, disks or guest."""
import hashlib
import json
import os
from pathlib import Path
import select
import subprocess
import sys
import time
import types


ROUTINE_SHA = "36c1e2ea74089867fd219c34d99657ca41add115ea320a6e68aedfb3df00614c"
QEMU = "/usr/bin/qemu-system-x86_64"
COMMANDS = ("-no-user-config", "-nodefaults", "-machine", "none", "-accel", "tcg",
            "-display", "none", "-nic", "none", "-S", "-qmp", "stdio",
            "-serial", "null", "-serial", "file:serial")
STAGE = "FIRST_DEADLINE_RESUMED_SERIAL_DATA"
DEVICE = "dusk_boot_console"
MARKER = "Linux version 1.0 (synthetic@preflight) #1 synthetic\n"
DEADLINE = 8.0
LIMIT = 4096


def require(value):
    if not value:
        raise ValueError("preflight rejected")


def unique(items):
    result = {}
    for key, value in items:
        require(key not in result)
        result[key] = value
    return result


def factory(root):
    path = root / "routine_pair.py"
    require(path.is_file() and not path.is_symlink())
    source = path.read_bytes()
    require(hashlib.sha256(source).hexdigest() == ROUTINE_SHA)
    module = types.ModuleType("_dusk_preflight_routine")
    module.__file__ = str(path)
    exec(compile(source, str(path), "exec"), vars(module))
    return module.private_console_factory()


def smoke(make_monitor, root, *, executable=QEMU, env=None):
    # No guest runs. Real adapter arguments and inherited descriptor are used.
    with make_monitor() as monitor:
        argv = monitor.augment_args([executable, *COMMANDS])
        # Never create the ordinary UART1 output file in this synthetic smoke.
        argv[argv.index("file:serial")] = "null"
        deadline = time.monotonic() + DEADLINE
        process = subprocess.Popen(argv, cwd=root, env=env, stdin=subprocess.PIPE,
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                   bufsize=0, pass_fds=monitor.pass_fds)
        try:
            monitor.parent_after_launch()
            for pipe in (process.stdin, process.stdout, process.stderr):
                os.set_blocking(pipe.fileno(), False)
            buffer = bytearray()

            def left():
                seconds = deadline - time.monotonic()
                require(seconds > 0)
                return seconds

            def command(name, token, args=None):
                request = {"execute": name, "id": token}
                if args is not None:
                    request["arguments"] = args
                data = json.dumps(request, separators=(",", ":")).encode("ascii") + b"\n"
                left()
                require(len(data) <= 512 and os.write(process.stdin.fileno(), data) == len(data))

            def receive():
                while True:
                    left()
                    pos = buffer.find(b"\n")
                    if pos >= 0:
                        require(pos < LIMIT)
                        data = bytes(buffer[:pos + 1])
                        del buffer[:pos + 1]
                        response = json.loads(data.decode("ascii"), object_pairs_hook=unique)
                        require(type(response) is dict)
                        return response
                    require(len(buffer) < LIMIT)
                    ready = select.select([process.stdout], [], [], left())[0]
                    require(bool(ready))
                    data = os.read(process.stdout.fileno(), LIMIT - len(buffer))
                    require(bool(data))
                    buffer.extend(data)

            hello = receive()
            require(set(hello) == {"QMP"} and type(hello["QMP"]) is dict)
            command("qmp_capabilities", "preflight-cap")
            require(receive() == {"return": {}, "id": "preflight-cap"})
            command("ringbuf-write", "preflight-seed", {"device": DEVICE, "data": MARKER})
            require(receive() == {"return": {}, "id": "preflight-seed"})
            require(monitor.read_failed_console(STAGE) == "KERNEL_CONSOLE")
            require(monitor.read_failed_console(STAGE) is None)

            # Check the stock channel after the side request. No side reply may
            # masquerade as the exact reply to one of these original commands.
            command("query-status", "preflight-status")
            status = receive()
            require(set(status) == {"return", "id"} and status["id"] == "preflight-status"
                    and type(status["return"]) is dict and status["return"].get("running") is False)
            command("quit", "preflight-quit")
            final = (receive(), receive())
            ack = {"return": {}, "id": "preflight-quit"}
            require(final.count(ack) == 1)
            event, = [row for row in final if row != ack]
            require(event.get("event") == "SHUTDOWN" and type(event.get("data")) is dict
                    and event["data"].get("guest") is False
                    and event["data"].get("reason") == "host-qmp-quit")
            require(process.wait(timeout=left()) == 0 and not buffer
                    and os.read(process.stdout.fileno(), 1) == b""
                    and os.read(process.stderr.fileno(), 1) == b"")
        finally:
            try:
                if process.poll() is None:
                    process.kill()
                    process.wait(timeout=2)
            finally:
                for pipe in (process.stdin, process.stdout, process.stderr):
                    pipe.close()


def main(argv):
    require(sys.flags.isolated and sys.dont_write_bytecode and os.geteuid() != 0
            and sys.platform == "linux" and os.uname().machine == "x86_64"
            and len(argv) == 1)
    root = Path(argv[0])
    require(root.is_absolute() and root == Path(__file__).resolve().parent
            and root.resolve(strict=True) == root and root.is_dir())
    smoke(factory(root), root)


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except Exception:
        # The outer workflow owns the fixed label; no host/monitor data leaves.
        sys.exit(1)

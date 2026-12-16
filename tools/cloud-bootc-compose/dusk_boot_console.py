#!/usr/bin/env python3
"""Offline prototype: diagnose, never accept, a known failed cold boot.

No callers in the stock harness. This module does not launch a VM, read a path,
send QMP or print. The caller must own both the disposable runner and monitor.
"""
import base64
import binascii
import json
import re


DEVICE = "dusk_boot_console"
SIZE = 65536
REPLY_LIMIT = 4 * ((SIZE + 2) // 3) + 512
REQUEST = "dusk-uart0"
# Do not consult the supplemental console if the original report located a
# QMP/disk/host fault or observed a stronger nonce-bound witness.
RESUMED_FAILURES = frozenset(("FIRST_DEADLINE_RESUMED_SERIAL_EMPTY",
                              "FIRST_DEADLINE_RESUMED_SERIAL_DATA"))
EVIDENCE = ("KERNEL_CONSOLE", "INITRD_CONSOLE", "SWITCH_ROOT_REQUESTED",
            "PROBE_UNIT_FAILURE_REPORTED")


def enabled_args(args, *, enabled=False):
    """Replace the transport backing existing UART0, never add guest hardware."""
    out = list(args)
    if enabled is not True:
        return out
    serial = [i for i, arg in enumerate(out) if arg == "-serial"]
    if (not serial or len(serial) != 2 or serial[-1] + 1 >= len(out)
        or out[serial[0] + 1] != "null" or out[serial[1] + 1] != "file:serial"
        or "-chardev" in out):
        raise ValueError("unexpected console layout")
    i = serial[0]
    out[i + 1] = "chardev:" + DEVICE
    out[i:i] = ["-chardev", f"ringbuf,id={DEVICE},size={SIZE}"]
    return out


def failure_request(stage, *, enabled=False):
    """One optional post-classification command; not part of normal verification."""
    if enabled is not True or type(stage) is not str or stage not in RESUMED_FAILURES:
        return None
    return {"execute": "ringbuf-read", "arguments": {"device": DEVICE,
            "size": SIZE, "format": "base64"}, "id": REQUEST}


def _unique(pairs):
    row = {}
    for key, value in pairs:
        if key in row:
            raise ValueError("repeated key")
        row[key] = value
    return row


def _decode_reply(row):
    # One complete QMP reply, not a transcript or an arbitrary event. Bound
    # bytes before JSON decoding; reject noncanonical base64.
    if (type(row) is not bytes or len(row) > REPLY_LIMIT or not row.endswith(b"\n")
        or b"\n" in row[:-1] or b"\r" in row.removesuffix(b"\n").removesuffix(b"\r")):
        return None
    try:
        obj = json.loads(row.decode("ascii"), object_pairs_hook=_unique)
        if (type(obj) is not dict or set(obj) != {"id", "return"} or obj["id"] != REQUEST
            or type(obj["return"]) is not str or (len(obj["return"]) >
                                                    4 * ((SIZE + 2) // 3))):
            return None
        data = base64.b64decode(obj["return"], validate=True)
        if len(data) > SIZE or base64.b64encode(data).decode("ascii") != obj["return"]:
            return None
        return data
    except (ValueError, UnicodeError, binascii.Error, RecursionError):
        return None


# Default kernels normally prefix these records with one printk timestamp.
# Match complete rows. No ANSI stripping or CR normalization is allowed:
# rewriting a damaged row must never manufacture a stronger observation.
STAMP = rb"(?:\[[ ]{0,8}[0-9]{1,8}\.[0-9]{6}\][ ]{1,2})?"
KERNEL = re.compile(STAMP + rb"Linux version [0-9][a-zA-Z0-9_.+~-]{1,95} "
                    rb"\([ -~]{1,384}\)[ -~]{1,640}")
INITRD = re.compile(STAMP + rb"systemd\[1\]: Running in initrd\.")
SWITCH = re.compile(STAMP + rb"systemd\[1\]: Switching root\.")
PROBE = re.compile(STAMP + rb"systemd\[1\]: dusk-check\.service: Failed with result "
                   rb"'(?:exit-code|signal|core-dump|timeout|resources|protocol|oom-kill)'\.")


def _milestone(data):
    # A full ring can begin partway through a line. The final part can be torn
    # at any length. Neither edge is evidence. Do not cross a second kernel
    # banner: this classifier expects one fresh cold attempt.
    rows = data.split(b"\n")
    if len(data) == SIZE:
        rows = rows[1:]
    state = -1
    for line in rows[:-1]:
        if len(line) > 1200:
            continue
        line = line.removesuffix(b"\r")
        if KERNEL.fullmatch(line):
            if state != -1:
                return None
            state = 0
        elif INITRD.fullmatch(line):
            if state >= 1:
                return None
            if state == 0:
                state = 1
        elif SWITCH.fullmatch(line):
            if state >= 2:
                return None
            if state == 1:
                state = 2
        elif PROBE.fullmatch(line) and state == 2:
            state = 3
    return EVIDENCE[state] if state >= 0 else None


def failure_milestone(stage, reply, *, enabled=False):
    """Return a fixed observation or None; never alter the underlying verdict."""
    if failure_request(stage, enabled=enabled) is None:
        return None
    data = _decode_reply(reply)
    return _milestone(data) if data else None

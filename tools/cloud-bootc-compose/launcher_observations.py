"""Read-only observations for an optional installed KDE launcher proof.

Not a runnable test and not a success emitter. The private owner fixture must
use the pinned boot verifier, start a fresh locked graphical user with no NIC,
match the authenticated seat, dispatch KDE once, and pass these gates. Do not
use this against a real user's Firefox history, or on the host.
"""
from contextlib import closing
import hashlib
from http.client import HTTPConnection, HTTPException
import json
import os
from pathlib import Path
import re
import sqlite3
import stat

DESKTOP_ID = "ai-linux-os"
KDE_DISPATCH = ("/usr/bin/kstart", "--application", DESKTOP_ID)
TITLE = "Today · Workbench"
PACKAGE = Path("/usr/lib/ai-linux-os")
INSTALLED_ENTRY = Path("/usr/share/applications/ai-linux-os.desktop")
INSTALLED_EXEC = Path("/usr/bin/ai-linux-os")
# Verify exact normalized image-builder bytes. No symlink aliases or wrapper.
PINS = {
    INSTALLED_ENTRY: "6d18bf696b069ca0ddbbf899bfcc71520271e0e679b899383ed27f7773717be7",
    INSTALLED_EXEC: "5794efbe9f7ab93d5e1884ca51a4180dfce3c07c173af02182153a23137792e9",
}
WORKBENCH_ARGS = b"python3\0-B\0-Es\0-m\0aios\0--open\0"
ZERO = (
    "reserved_calls", "unknown_calls", "settled_calls", "cancelled_calls",
    "reported_calls", "input_tokens", "output_tokens", "spent_tokens",
    "held_tokens", "spent_micros", "held_micros", "budget_micros", "token_limit",
)


def registered_entry(home):
    """Fail closed for modified package bytes or normal per-user/local overrides."""
    for path, pin in PINS.items():
        try:
            info = path.lstat()
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022
                    or not 0 < info.st_size < 2048 or path.resolve(strict=True) != path
                    or hashlib.sha256(path.read_bytes()).hexdigest() != pin):
                return False
        except OSError:
            return False
    places = (home / ".local/share", home / ".local/share/flatpak/exports/share",
              Path("/usr/local/share"), Path("/var/lib/flatpak/exports/share"))
    return all(not os.path.lexists(p / "applications" / INSTALLED_ENTRY.name) for p in places)


def pid_start(raw):
    # /proc stat is allowed to contain spaces and parentheses in the %comm field.
    return int(raw.rsplit(b") ", 1)[1].split()[19])


def package_listener(proc, uid, after_tick):
    """Require a new package Workbench process with one IPv4 loopback listener."""
    def bounded(path, limit):
        with path.open("rb") as fd:
            raw = fd.read(limit + 1)
        if len(raw) > limit:
            raise ValueError("observation too large")
        return raw

    def match(row_bytes):
        fields = row_bytes.split()
        if len(fields) >= 10 and fields[3] == b"0A" and int(fields[9]) in inodes:
            listeners.append(fields[1])

    try:
        start = pid_start(bounded(proc / "stat", 4096))
        if start <= after_tick or uid <= 0 or proc.stat().st_uid != uid:
            return None
        if ((proc / "cwd").resolve(strict=True) != PACKAGE or
                (proc / "exe").resolve(strict=True) != Path("/usr/bin/python3").resolve(strict=True) or
                bounded(proc / "cmdline", 1024) != WORKBENCH_ARGS or
                not re.search(rb"(?m)^CapEff:\s+0+$", bounded(proc / "status", 16384))):
            return None
        inodes = set()
        for i, fd in enumerate((proc / "fd").iterdir()):
            if i >= 256:
                return None
            try:
                m = re.fullmatch(r"socket:\[([0-9]+)\]", os.readlink(fd))
                if m:
                    inodes.add(int(m[1]))
            except FileNotFoundError:
                continue
        listeners = []
        for name in ("tcp", "tcp6"):
            for line in bounded(proc / "net" / name, 131072).splitlines()[1:]:
                match(line)
        if (len(listeners) != 1 or pid_start(bounded(proc / "stat", 4096)) != start or
                not re.fullmatch(rb"0100007F:[0-9A-F]{4}", listeners[0])):
            return None
        port = int(listeners[0].split(b":")[1], 16)
        return (start, port) if 1024 <= port <= 65535 else None
    except (OSError, ValueError, IndexError):
        return None


def api_off(value):
    """An unavailable ledger, boolean False as a count, or usage hold cannot pass."""
    if not isinstance(value, dict):
        return False
    usage = value.get("usage")
    if not isinstance(usage, dict):
        return False
    return (usage.get("available") is True and usage.get("api_enabled") is False and
            all(type(usage.get(k)) is int and usage[k] == 0 for k in ZERO))


def loopback_ready(port):
    """Check two fixed read-only endpoints, with no proxy, redirect or raw output."""
    if type(port) is not int or not 1024 <= port <= 65535:
        return False
    def get(path, kind):
        with closing(HTTPConnection("127.0.0.1", port, timeout=3)) as conn:
            conn.request("GET", path)
            msg = conn.getresponse()
            payload = msg.read(16385)
            if (msg.status != 200 or msg.getheader("Cache-Control") != "no-store"
                    or msg.getheader("Content-Type") != kind or
                    msg.getheader("Content-Length") != str(len(payload)) or len(payload) > 16384):
                raise ValueError("wrong endpoint response")
            return payload
    try:
        home = get("/", "text/html; charset=utf-8")
        if b"<title>Today \xc2\xb7 Workbench</title>" not in home:
            return False
        return api_off(json.loads(get("/api/status", "application/json")))
    except (ValueError, OSError, EOFError, RecursionError, HTTPException):
        return False


def firefox_visit(db, uid, port, started_us, now_us):
    """Observe only a matching URL+title+time in a fresh test profile.

    Accepts normal SQLite/WAL, with safe regular files; never checkpoints or
    queries unrelated history. An old, untitled or external page cannot pass.
    This is browser navigation evidence, not a visibility/rendering assertion.
    """
    if (uid <= 0 or type(port) is not int or not 1024 <= port <= 65535
            or not 0 < started_us <= now_us or now_us - started_us > 240_000_000):
        return False
    try:
        if db.name != "places.sqlite" or db.resolve(strict=True) != db:
            return False
        parent = db.parent.lstat()
        if (not stat.S_ISDIR(parent.st_mode) or parent.st_uid != uid or parent.st_mode & 0o022):
            return False
        for path in (db, db.with_name("places.sqlite-wal"), db.with_name("places.sqlite-shm")):
            if path != db and not os.path.lexists(path):
                continue
            info = path.lstat()
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != uid or info.st_mode & 0o022
                    or info.st_nlink != 1 or info.st_size > 64 * 1024**2):
                return False
        with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True, timeout=1.5)) as con:
            con.execute("PRAGMA query_only=ON")
            con.execute("PRAGMA trusted_schema=OFF")
            return con.execute(
                """SELECT 1 FROM moz_places AS p JOIN moz_historyvisits AS v ON v.place_id=p.id
                   WHERE p.url=? AND p.title=? AND v.visit_date BETWEEN ? AND ?
                   LIMIT 1""",
                (f"http://127.0.0.1:{port}/", TITLE, started_us, now_us),
            ).fetchone() == (1,)
    except (OSError, sqlite3.Error, ValueError):
        return False

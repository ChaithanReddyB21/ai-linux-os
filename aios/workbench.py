"""A loopback-only Workbench host with scoped Today and routine commands."""
from __future__ import annotations

import argparse
import json
import mimetypes
import os
import re
import secrets
import sqlite3
import stat
import subprocess
import sys
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from time import monotonic
from typing import TYPE_CHECKING, Callable
from urllib.parse import urlsplit

from . import __version__

if TYPE_CHECKING:
    from .service import LocalService

Status = Callable[[], dict]
Command = Callable[[dict], dict]


def default_state_dir() -> Path:
    if os.name == "nt":
        return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "AI-Linux-OS"
    return Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state") / "ai-linux-os"


def default_status() -> dict:
    return {
        "version": __version__,
        "agent": {
            "available": False,
            "state": "unavailable",
            "reason": "No verified guest desktop is configured on this host.",
        },
        "routines": [],
        "today": [],
        "routines_available": False,
        "usage": {"available": False, "reason": "Usage source is not connected."},
    }


def make_server(
    ui: Path,
    status: Status = default_status,
    port: int = 0,
    *, command: Command | None = None,
) -> ThreadingHTTPServer:
    root = ui.resolve()
    command_token = secrets.token_urlsafe(32)
    # Avoid exposing project files, state stores, or user content.
    media = {".html", ".css", ".js", ".svg", ".png", ".webp", ".ico", ".json"}

    class Handler(BaseHTTPRequestHandler):
        def setup(self) -> None:
            self.request.settimeout(5)
            super().setup()

        def host(self) -> str | None:
            allowed = {f"127.0.0.1:{self.server.server_port}", f"localhost:{self.server.server_port}"}
            values = self.headers.get_all("Host", [])
            return values[0] if len(values) == 1 and values[0] in allowed else None

        def error_json(self, status_code: int, message: str) -> None:
            self._reply(status_code, "application/json", json.dumps({"error": message}).encode("utf-8"))

        def do_POST(self) -> None:
            sizes = self.headers.get_all("Content-Length", [])
            if self.headers.get_all("Transfer-Encoding") or len(sizes) != 1 or not re.fullmatch(r"[1-9][0-9]{0,3}", sizes[0]):
                self.error_json(400, "Invalid request length")
                return
            length = int(sizes[0])
            if length > 4096:
                self.error_json(413, "Request too large")
                return
            # Read the bounded body so early rejections deliver a response on
            # Windows instead of resetting a socket with unread bytes.
            try:
                body = self.rfile.read(length)
            except (OSError, TimeoutError):
                self.error_json(400, "Incomplete request")
                return
            if len(body) != length:
                self.error_json(400, "Incomplete request")
                return
            host = self.host()
            if host is None or self.headers.get_all("Origin", []) != [f"http://{host}"]:
                self.error_json(403, "Same-origin Workbench required")
                return
            if self.path != "/api/command" or command is None:
                self.error_json(404, "Command endpoint unavailable")
                return
            values = self.headers.get_all("X-AIOS-CSRF", [])
            if len(values) != 1 or not values[0].isascii() or not secrets.compare_digest(values[0], command_token):
                self.error_json(403, "Reload Workbench before submitting another command")
                return
            types = self.headers.get_all("Content-Type", [])
            if len(types) != 1 or self.headers.get_content_type() != "application/json":
                self.error_json(415, "JSON required")
                return
            try:
                data = json.loads(body)
                if type(data) is not dict:
                    raise ValueError
            except (ValueError, UnicodeError, RecursionError):
                self.error_json(400, "Invalid JSON command")
                return
            try:
                result = command(data)
                response = json.dumps({"ok": True, "result": result}, allow_nan=False).encode("utf-8")
            except ValueError as exc:
                message = str(exc)
                self.error_json(409 if message == "Schedule changed; refresh before skipping" else 400, message)
            except (OSError, RuntimeError, sqlite3.Error):
                self.error_json(503, "Local routine store unavailable")
            else:
                self._reply(200, "application/json", response)
        def _reply(self, code: int, kind: str, payload: bytes) -> None:
            self.send_response(code)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy",
                             "default-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'")
            self.end_headers()
            self.wfile.write(payload)

        def do_GET(self) -> None:
            if self.host() is None:
                self._reply(403, "text/plain", b"Loopback access only")
                return
            try:
                path = urlsplit(self.path).path
            except ValueError:
                self._reply(400, "text/plain", b"Invalid request")
                return
            if path == "/api/status":
                try:
                    data = dict(status())
                    if command is not None:
                        data["command_token"] = command_token
                    body = json.dumps(data, allow_nan=False).encode("utf-8")
                except (ValueError, TypeError, OSError, sqlite3.Error):
                    self._reply(503, "application/json", b'{"error":"Status unavailable"}')
                else:
                    self._reply(200, "application/json", body)
                return

            relative = "index.html" if path == "/" else path.lstrip("/")
            if any(p.startswith(".") or not p or ":" in p or "\\" in p for p in relative.split("/")):
                self._reply(404, "text/plain", b"Not found")
                return
            try:
                file = (root / relative).resolve()
                if not file.is_relative_to(root) or file.suffix not in media or not file.is_file():
                    raise FileNotFoundError
                payload = file.read_bytes()
            except (OSError, RuntimeError):
                self._reply(404, "text/plain", b"Not found")
                return
            kind = mimetypes.guess_type(file.name)[0] or "application/octet-stream"
            if file.suffix in {".html", ".css", ".js", ".json"}:
                kind += "; charset=utf-8"
            self._reply(200, kind, payload)

        def log_message(self, *args: object) -> None:
            pass

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


def _routine_state_path_matches(state: Path, resolved: Path) -> bool:
    if state == resolved:
        return True
    # Fedora Atomic Desktops use this root-owned compatibility symlink.
    # Reject any additional redirection, including links inside the home.
    home, target = Path("/home"), Path("/var/home")
    if not state.is_relative_to(home) or resolved != target / state.relative_to(home):
        return False
    info = home.lstat()
    return (stat.S_ISLNK(info.st_mode) and info.st_uid == 0
            and home.resolve(strict=True) == target)


def _quiet_routine_tick(state_dir: Path) -> int:
    """An offline tick of the existing private store, with no user data in logs."""
    if os.name != "posix":
        print("BLOCKED ROUTINE_QUIET_UNAVAILABLE", file=sys.stderr)
        return 1

    state = state_dir.absolute()
    try:
        try:
            directory = state.lstat()
        except FileNotFoundError:
            return 0
        resolved = state.resolve(strict=True)
        if (not stat.S_ISDIR(directory.st_mode) or directory.st_uid != os.geteuid()
                or stat.S_IMODE(directory.st_mode) & 0o077
                or not _routine_state_path_matches(state, resolved)):
            print("BLOCKED ROUTINE_STATE_PATH", file=sys.stderr)
            return 1
        db = resolved / "routines.sqlite3"
        try:
            info = db.lstat()
        except FileNotFoundError:
            return 0
        # A private directory also protects existing owner-created 0644 databases.
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) & 0o022):
            print("BLOCKED ROUTINE_STATE_PATH", file=sys.stderr)
            return 1

        # An interrupted transaction may leave journal/WAL files. Never let
        # the unattended path open a redirected or shared SQLite sidecar.
        for suffix in ("-journal", "-wal", "-shm"):
            try:
                sidecar = db.with_name(db.name + suffix).lstat()
            except FileNotFoundError:
                continue
            if (not stat.S_ISREG(sidecar.st_mode) or sidecar.st_uid != os.geteuid()
                    or sidecar.st_nlink != 1 or stat.S_IMODE(sidecar.st_mode) & 0o022):
                print("BLOCKED ROUTINE_STATE_PATH", file=sys.stderr)
                return 1

        from .routines import RoutineStore
        store = RoutineStore(db, create=False)
        if store.has_due():
            store.tick()
    except sqlite3.Error as exc:
        # Extended SQLite result codes retain the primary code in the low byte.
        code = (getattr(exc, "sqlite_errorcode", None) or 0) & 0xff
        if code in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
            print("BLOCKED ROUTINE_BUSY", file=sys.stderr)
            return 75
        print("BLOCKED ROUTINE_STORE", file=sys.stderr)
        return 1
    except (ImportError, OSError, ValueError, RuntimeError):
        print("BLOCKED ROUTINE_STORE", file=sys.stderr)
        return 1
    return 0


_COMPACT_IDLE_SECONDS = 15 * 60


def _private_compact_state(path: Path) -> bool:
    """Only open this user's private stores; never follow redirected DB files."""
    state = path.absolute()
    if not _routine_state_path_matches(state, state.resolve()):
        return False
    state.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = state.lstat()
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid()
            or stat.S_IMODE(info.st_mode) & 0o077):
        return False
    for name in ("routines.sqlite3", "usage.sqlite3"):
        for suffix in ("", "-journal", "-wal", "-shm"):
            try:
                item = (state / (name + suffix)).lstat()
            except FileNotFoundError:
                continue
            if (not stat.S_ISREG(item.st_mode) or item.st_uid != os.geteuid()
                    or item.st_nlink != 1 or stat.S_IMODE(item.st_mode) & 0o022):
                return False
    return True


def _open_compact_browser(url: str) -> subprocess.Popen:
    # Use the packaged browser directly. No shell, BROWSER templates or profile changes.
    return subprocess.Popen(
        ["/usr/bin/firefox", "--width", "980", "--height", "680", "--new-window", url],
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        start_new_session=True,
    )


def _serve_compact(ui: Path, service: LocalService) -> int:
    """A short-lived Workbench view, not a second background routine runner."""
    # Order the expiry decision after an in-flight operation. In particular, a
    # successful completion spanning the old deadline must still allow refresh.
    activity = threading.Lock()
    last_use = None

    def status() -> dict:
        nonlocal last_use
        with activity:
            result = service.project_status()
            last_use = monotonic()
            return result

    def command(data: dict) -> dict:
        nonlocal last_use
        with activity:
            result = service.command(data)
            last_use = monotonic()
            return result

    with make_server(ui, status, command=command if service.routines is not None else None) as server:
        # Finish accepted requests (especially writes) before releasing the process.
        server.daemon_threads = False
        started = monotonic()
        try:
            browser = _open_compact_browser(f"http://127.0.0.1:{server.server_port}/#compact")
        except OSError:
            print("Could not launch Firefox for Dusk Command Center.", file=sys.stderr)
            return 1
        # Firefox may hand off to an existing window and exit successfully. Only
        # a successful local status read or command extends the listener lifetime.
        while True:
            code = browser.poll()
            with activity:
                if last_use is None and code not in (None, 0):
                    print("Firefox could not open Dusk Command Center.", file=sys.stderr)
                    return 1
                since = started if last_use is None else last_use
                remaining = _COMPACT_IDLE_SECONDS - (monotonic() - since)
                if remaining <= 0:
                    if last_use is None:
                        print("Dusk Command Center did not connect.", file=sys.stderr)
                        return 1
                    return 0
                server.timeout = min(remaining, 1 if last_use is None else 30)
            server.handle_request()


def main() -> int:
    parser = argparse.ArgumentParser(description="AI Linux OS local Workbench", allow_abbrev=False)
    parser.add_argument("--state-dir", type=Path, default=default_state_dir())
    parser.add_argument("--port", type=int, default=0)
    launch = parser.add_mutually_exclusive_group()
    launch.add_argument("--open", action="store_true", help="Open Workbench in your local browser")
    launch.add_argument("--open-agent-desk", action="store_true",
                        help="Open the read-only Agent Desk view in your local browser")
    launch.add_argument("--open-command-center", action="store_true",
                        help="Open the compact Dusk task view in Firefox (Linux; 15 min idle timeout)")
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("status")
    run_due = sub.add_parser("run-due")
    run_due.add_argument("--quiet", action="store_true",
                         help="Tick only the existing private routine database; omit task details")
    sub.add_parser("list-routines")
    add = sub.add_parser("add-routine")
    add.add_argument("title")
    add.add_argument("at", help="Local time HH:MM, 24-hour clock")
    add.add_argument("--tz", default="Asia/Kolkata")
    add.add_argument("--missed", choices=("latest", "skip"), default="latest")
    today = sub.add_parser("add-today")
    today.add_argument("title")
    for command in ("pause-routine", "resume-routine", "skip-routine", "complete-today"):
        sub.add_parser(command).add_argument("id", type=int)
    args = parser.parse_args()
    if args.open_command_center:
        if sys.platform != "linux" or args.command or args.port:
            parser.error("--open-command-center requires Linux, no command and an automatic port")
        try:
            args.state_dir = args.state_dir.absolute()
            if not _private_compact_state(args.state_dir):
                raise ValueError
        except (OSError, RuntimeError, ValueError):
            parser.exit(1, "Command Center requires a private local state directory.\n")
    if args.command == "run-due" and args.quiet:
        return _quiet_routine_tick(args.state_dir)

    from .service import LocalService, STORE_ERRORS
    try:
        service = LocalService(args.state_dir)
        if args.command == "status":
            print(json.dumps(service.project_status(), ensure_ascii=True, indent=2))
            return 0
        if args.command:
            routines = service.routines
            if routines is None:
                parser.error("The routine component is not available")
            match args.command:
                case "run-due":
                    result = routines.tick()
                case "list-routines":
                    result = routines.list()
                case "add-routine":
                    result = routines.add(args.title, args.at, tz=args.tz, missed=args.missed)
                case "add-today":
                    result = routines.add_today(args.title)
                case "complete-today":
                    result = routines.complete(args.id)
                case "pause-routine":
                    result = routines.pause(args.id)
                case "resume-routine":
                    result = routines.resume(args.id)
                case "skip-routine":
                    result = routines.skip(args.id)
                case _:
                    parser.error("Unknown command")
            print(json.dumps(result, ensure_ascii=True, indent=2))
            return 0
    except STORE_ERRORS as exc:
        if args.open_command_center:
            parser.exit(1, "Command Center could not open its local state.\n")
        parser.exit(1, f"Workbench could not open its local state: {exc}\n")

    ui = Path(__file__).resolve().parent.parent / "ui"
    if args.open_command_center:
        try:
            return _serve_compact(ui, service)
        except OSError:
            parser.exit(1, "Command Center could not start its local view.\n")
        except KeyboardInterrupt:
            return 0

    stop = threading.Event()

    def tick_loop() -> None:
        while not stop.is_set():
            try:
                service.tick()
            except STORE_ERRORS:
                # Keep the desktop view available; a later poll can recover.
                pass
            stop.wait(30)

    with make_server(ui, service.project_status, args.port, command=service.command if service.routines is not None else None) as server:
        thread = threading.Thread(target=tick_loop, name="routine-poll", daemon=True)
        thread.start()
        url = f"http://127.0.0.1:{server.server_port}/"
        if args.open_agent_desk:
            url += "#agent-desk"
        print(url, flush=True)
        try:
            if args.open or args.open_agent_desk:
                webbrowser.open(url, new=1)
            server.serve_forever()
        except KeyboardInterrupt:
            return 0
        finally:
            stop.set()
            thread.join(timeout=2)
    return 0

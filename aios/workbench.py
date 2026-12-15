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
import sys
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Callable
from urllib.parse import urlsplit

from . import __version__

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
    background_status: Status | None = None,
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
                    # An unavailable optional subsystem must not break Today.
                    try:
                        report = background_status() if background_status is not None else None
                    except Exception:
                        report = None
                    state = report.get("state") if type(report) is dict else None
                    data["background_routines"] = {
                        "state": state if type(state) is str and state in ("off", "on") else "unavailable",
                    }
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


def main() -> int:
    parser = argparse.ArgumentParser(description="AI Linux OS local Workbench")
    parser.add_argument("--state-dir", type=Path, default=default_state_dir())
    parser.add_argument("--port", type=int, default=0)
    launch = parser.add_mutually_exclusive_group()
    launch.add_argument("--open", action="store_true", help="Open Workbench in your local browser")
    launch.add_argument("--open-agent-desk", action="store_true",
                        help="Open the read-only Agent Desk view in your local browser")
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
        parser.exit(1, f"Workbench could not open its local state: {exc}\n")

    stop = threading.Event()

    def tick_loop() -> None:
        while not stop.is_set():
            try:
                service.tick()
            except STORE_ERRORS:
                # Keep the desktop view available; a later poll can recover.
                pass
            stop.wait(30)

    ui = Path(__file__).resolve().parent.parent / "ui"
    with make_server(ui, service.project_status, args.port,
                     command=service.command if service.routines is not None else None,
                     background_status=service.background_routines_status) as server:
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

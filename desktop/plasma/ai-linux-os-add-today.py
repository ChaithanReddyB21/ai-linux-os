"""One keyboard-searchable KDE action. No shell, browser, provider or daemon."""
from __future__ import annotations

import os
import sqlite3
import subprocess
import sys

APP = "Dusk Today"
DIALOG = "/usr/bin/kdialog"
PROMPT = "What needs doing today? Enter a task (1–240 characters)."
FORMAT_ERROR = "Use 1–240 printable characters on one line. No task was added."
STORE_ERROR = "Could not save this task. Open Workbench to check your local task store."


def dialog(kind: str, message: str) -> tuple[int, bytes]:
    # Personal task text only travels on the input dialog's stdout, never argv.
    cmd = [DIALOG, "--title", APP, kind, message]
    pipe = subprocess.PIPE if kind == "--inputbox" else subprocess.DEVNULL
    result = subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=pipe,
                            stderr=subprocess.DEVNULL, check=False)
    return result.returncode, result.stdout or b""


def title_from(raw: bytes) -> str:
    # KDialog appends one LF to its result; do not discard embedded controls.
    if raw.endswith(b"\n"):
        raw = raw[:-1]
    if len(raw) > 4 * 240:
        raise ValueError
    title = raw.decode("utf-8")
    if not title.isprintable() or len(title) > 240 or not title.strip():
        raise ValueError
    return title.strip()


def save(title: str) -> None:
    # Reuse the routine store and state path of Workbench, without creating
    # a usage database, opening a listener or polling background routines.
    from aios.routines import RoutineStore
    from aios.workbench import default_state_dir
    state = default_state_dir()
    if not state.is_absolute():
        raise ValueError("Local state path must be absolute")
    RoutineStore(state / "routines.sqlite3").add_today(title)


def run(ask=dialog, add=save) -> int:
    try:
        code, raw = ask("--inputbox", PROMPT)
    except OSError:
        return 1
    if code == 1:  # Escape or Cancel.
        return 0
    if code != 0:
        return 1
    try:
        title = title_from(raw)
    except ValueError:
        result, kind, message = 1, "--error", FORMAT_ERROR
    else:
        try:
            add(title)
        except (ImportError, OSError, ValueError, sqlite3.Error):
            result, kind, message = 1, "--error", STORE_ERROR
        else:
            result, kind, message = 0, "--msgbox", "Task added to Today."
    # A missed confirmation must never repeat a successfully committed write.
    try:
        ask(kind, message)
    except OSError:
        pass
    return result


if __name__ == "__main__":
    if len(sys.argv) != 1 or os.geteuid() == 0 or not sys.flags.isolated:
        sys.exit(1)
    os.umask(0o077)
    sys.path.insert(0, "/usr/lib/ai-linux-os")
    sys.exit(run())

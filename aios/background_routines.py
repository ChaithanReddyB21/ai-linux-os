"""Read-only status for the installed, opt-in Dusk user routine timer."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import time

_MARKER = "background-routines.enabled"
_TIMER = "dusk-routine.timer"
_PROBE_BUDGET_SECONDS = 0.25
_UNIT_PROPERTIES = ("LoadState", "FragmentPath", "DropInPaths", "Unit", "UnitFileState",
                    "ActiveState", "SubState")
_TIMER_QUERY = (
    "/usr/bin/systemctl", "--user", "--no-pager", "--no-ask-password", "show", "--all",
    *("--property=" + key for key in _UNIT_PROPERTIES), _TIMER,
)
_CONDITION_QUERY = (
    "/usr/bin/busctl", "--user", "--no-pager", "--json=short", "get-property",
    "org.freedesktop.systemd1", "/org/freedesktop/systemd1/unit/dusk_2droutine_2etimer",
    "org.freedesktop.systemd1.Unit", "Conditions",
)

_SERVICE_FIELDS = ("LoadState", "FragmentPath", "DropInPaths", "Type", "Restart",
                   "TriggeredBy", "Result", "ActiveState")
_SERVICE_QUERY = (
    "/usr/bin/systemctl", "--user", "--no-pager", "--no-ask-password", "show", "--all",
    *("--property=" + key for key in _SERVICE_FIELDS), "dusk-routine.service",
)
_SERVICE_FILE = Path("/usr/lib/systemd/user/dusk-routine.service")
_SERVICE_SHA256 = "be312174712470cc3c3fc26ff150333656f9c73a72d8c733e455db9bcd48e39e"
_FEDORA_STOP_DROPIN = _SERVICE_FILE.parent / "service.d/10-timeout-abort.conf"
_FEDORA_STOP_DROPIN_SHA256 = "65ada61f9dc2af8c0cf87c3c71fe0eea50a664c07d451cb478238aed64f1cf41"
_SESSION_FIELDS = ("User", "Class", "Remote", "Active")


def _canonical(path: Path) -> Path:
    """Reject private aliases; allow Fedora Atomic's system-owned /home alias."""
    real = path.resolve()
    if real == path:
        return real
    home = Path("/home")
    target = Path("/var/home")
    if path.is_relative_to(home) and real == target / path.relative_to(home):
        entry = home.lstat()
        if stat.S_ISLNK(entry.st_mode) and entry.st_uid == 0 and home.resolve(strict=True) == target:
            return real
    raise ValueError("state path is not canonical")


def _consent(state: Path, uid: int) -> bool:
    try:
        directory = state.lstat()
    except FileNotFoundError:
        return False
    if (not stat.S_ISDIR(directory.st_mode) or directory.st_uid != uid
            or stat.S_IMODE(directory.st_mode) & 0o077):
        raise ValueError("state directory is not private")
    try:
        consent = (state / _MARKER).lstat()
    except FileNotFoundError:
        return False
    if (not stat.S_ISREG(consent.st_mode) or consent.st_uid != uid
            or consent.st_nlink != 1 or stat.S_IMODE(consent.st_mode) & 0o022):
        raise ValueError("invalid consent file")
    return True


def _bus_environment(uid: int) -> dict[str, str]:
    path = Path("/run/user") / str(uid)
    runtime, bus = path.lstat(), (path / "bus").lstat()
    if (not stat.S_ISDIR(runtime.st_mode) or runtime.st_uid != uid
            or runtime.st_mode & 0o077 or not stat.S_ISSOCK(bus.st_mode)
            or bus.st_uid != uid):
        raise ValueError("no private user bus")
    # Do not inherit addresses to remote buses or per-process credentials.
    return {"PATH": "/usr/bin:/bin", "LC_ALL": "C", "XDG_RUNTIME_DIR": str(path),
            "DBUS_SESSION_BUS_ADDRESS": "unix:path=" + str(path / "bus")}


def _query(argv: tuple[str, ...], env: dict[str, str], deadline: float) -> str:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError("background status budget exhausted")
    result = subprocess.run(argv, env=env, timeout=remaining, check=True, stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    if time.monotonic() > deadline:
        raise TimeoutError("background status budget exhausted")
    if len(result.stdout) > 4096:
        raise ValueError("unexpected status size")
    return result.stdout.decode("utf-8")


def _fields(raw: str, keys: tuple[str, ...]) -> dict[str, str]:
    rows = [line.split("=", 1) for line in raw.splitlines()]
    if len(rows) != len(keys) or any(len(row) != 2 for row in rows):
        raise ValueError("unexpected timer response")
    fields = dict(rows)
    if set(fields) != set(keys):
        raise ValueError("unexpected timer properties")
    return fields


def _timer_fields(raw: str) -> dict[str, str]:
    fields = _fields(raw, _UNIT_PROPERTIES)
    if (fields["LoadState"] != "loaded" or fields["FragmentPath"] != "/usr/lib/systemd/user/" + _TIMER
            or fields["DropInPaths"] or fields["Unit"] != "dusk-routine.service"):
        raise ValueError("unexpected installed timer")
    return fields


def _pinned_root_unit_file(path: Path, digest: str) -> bool:
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        entry = os.fstat(stream.fileno())
        return (stat.S_ISREG(entry.st_mode) and entry.st_uid == 0 and entry.st_nlink == 1
                and not entry.st_mode & 0o022 and 0 < entry.st_size <= 1024
                and hashlib.sha256(stream.read(1025)).hexdigest() == digest)


def _pinned_service_file() -> bool:
    return _pinned_root_unit_file(_SERVICE_FILE, _SERVICE_SHA256)


def _service_loaded(env: dict[str, str], deadline: float) -> bool:
    fields = _fields(_query(_SERVICE_QUERY, env, deadline), _SERVICE_FIELDS)
    dropin = fields.pop("DropInPaths")
    # A healthy oneshot is inactive between ticks and activating during a tick.
    if fields.pop("ActiveState") not in ("inactive", "activating"):
        return False
    if fields != {"LoadState": "loaded", "FragmentPath": str(_SERVICE_FILE),
                  "Type": "oneshot", "Restart": "no", "TriggeredBy": _TIMER,
                  "Result": "success"}:
        return False
    # Fedora's stock override only sets TimeoutStopFailureMode=abort. Never
    # read a path reported by the manager other than this exact package file.
    return (not dropin or
            (dropin == str(_FEDORA_STOP_DROPIN)
             and _FEDORA_STOP_DROPIN.resolve(strict=True) == _FEDORA_STOP_DROPIN
             and _pinned_root_unit_file(_FEDORA_STOP_DROPIN, _FEDORA_STOP_DROPIN_SHA256)))


def _active_local_session(session_id: str, uid: int, env: dict[str, str], deadline: float) -> bool:
    argv = ("/usr/bin/loginctl", "--no-pager", "--all", "show-session", session_id,
            *("--property=" + key for key in _SESSION_FIELDS))
    return _fields(_query(argv, env, deadline), _SESSION_FIELDS) == {
        "User": str(uid), "Class": "user", "Remote": "no", "Active": "yes",
    }


def _timer_matches_state(raw: str, state: Path) -> bool:
    # busctl JSON for D-Bus Unit.Conditions is one typed array of structs.
    def unique(pairs):
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError("duplicate condition property")
        return result

    payload = json.loads(raw, object_pairs_hook=unique)
    if type(payload) is not dict or set(payload) != {"type", "data"} or payload["type"] != "a(sbbsi)":
        return False
    rows = payload["data"]
    if type(rows) is not list or len(rows) != 2:
        return False
    for row in rows:
        if (type(row) is not list or len(row) != 5 or type(row[0]) is not str
                or type(row[1]) is not bool or type(row[2]) is not bool
                or type(row[3]) is not str or type(row[4]) is not int):
            return False
    conditions = {name: (trigger, negate, parameter) for name, trigger, negate, parameter, _ in rows}
    if set(conditions) != {"ConditionUser", "ConditionPathExists"} or conditions["ConditionUser"] != (False, True, "root"):
        return False
    trigger, negate, parameter = conditions["ConditionPathExists"]
    path = Path(parameter)
    return (not trigger and not negate and path.is_absolute() and path.name == _MARKER
            and _canonical(path.parent) == state)


def background_routines_status(state_dir: Path, *, expected_state_dir: Path | None = None) -> dict[str, str]:
    """Return only an enum. Does not write state or invoke any unit action."""
    status = "unavailable"
    if sys.platform != "linux" or (uid := os.geteuid()) == 0:
        return {"state": status}
    try:
        deadline = time.monotonic() + _PROBE_BUDGET_SECONDS
        state = _canonical(state_dir.absolute())
        if expected_state_dir is not None and _canonical(expected_state_dir.absolute()) != state:
            return {"state": status}
        consent = _consent(state, uid)
        # A running manager (e.g. linger) is not proof of an active login.
        session_id = os.environ.get("XDG_SESSION_ID", "")
        if consent and not re.fullmatch("[A-Za-z0-9]{1,24}", session_id):
            return {"state": status}
        env = _bus_environment(uid)
        unit = _timer_fields(_query(_TIMER_QUERY, env, deadline))
        current = unit["UnitFileState"], unit["ActiveState"]
        if not consent and current == ("disabled", "inactive") and unit["SubState"] == "dead":
            status = "off"
        # systemd also calls an elapsed timer "active". Match the installed
        # timer probe: only a waiting or running timer can qualify as On.
        elif (consent and current == ("enabled", "active")
              and unit["SubState"] in ("waiting", "running") and _pinned_service_file()
              and _service_loaded(env, deadline)
              and _timer_matches_state(_query(_CONDITION_QUERY, env, deadline), state)
              and _active_local_session(session_id, uid, env, deadline)
              and _consent(state, uid)):
            status = "on"
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
        pass
    return {"state": status}

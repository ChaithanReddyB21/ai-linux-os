"""Workbench projection and scoped local routine commands."""
from __future__ import annotations

import importlib.util
import sqlite3
from contextlib import closing
from datetime import UTC, datetime, time, timedelta
from pathlib import Path


def _available(name: str) -> bool:
    return importlib.util.find_spec(f"aios.{name}") is not None


def project_week(path: Path, *, now: datetime | None = None) -> dict:
    """Project upcoming wall-time reminders, without ticking or moving any cursor."""
    from .routines import DEFAULT_TZ, _find, _id, _stamp, _title, _utc, _zone
    instant, zone = _utc(now), _zone(DEFAULT_TZ)
    first = instant.astimezone(zone).date()
    days = [(first + timedelta(days=i)).isoformat() for i in range(7)]
    end = datetime.combine(first + timedelta(days=7), time.min, zone).astimezone(UTC)
    # Expanding recurrence rules is intentionally on demand, never part of
    # idle polling. A partial view is explicitly marked and cannot be exported.
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=2)) as db:
        db.row_factory = sqlite3.Row
        rows = db.execute("SELECT * FROM routine_schedule WHERE paused=0 ORDER BY id LIMIT 1025").fetchall()
    events, pending, unknown = [], 0, 0
    for row in rows[:1024]:
        try:
            cursor = _utc(datetime.fromisoformat(row["next_at"]))
            weekdays = [int(d) for d in row["days"]]
            routine_id, title = _id(row["id"]), _title(row["title"])
            pending += int(cursor < instant)
            anchor = max(instant, cursor)
            # Never enumerate before a skipped/advanced cursor. Importantly,
            # do not infer dates by adding 24h to a UTC occurrence.
            if anchor >= end:
                continue
            at = _find(row["at"], row["tz"], weekdays, anchor, inclusive=True)
            projected = []
            while at < end:
                local = at.astimezone(zone)
                projected.append({"id": routine_id, "title": title, "utc": _stamp(at),
                                  "day": local.date().isoformat(), "clock": local.strftime("%H:%M"),
                                  "source_zone": row["tz"], "source_clock": row["at"]})
                at = _find(row["at"], row["tz"], weekdays, at)
            events.extend(projected)
        except (TypeError, ValueError, OverflowError):
            unknown += 1
    events.sort(key=lambda event: (event["utc"], event["id"]))
    return {"zone": DEFAULT_TZ, "days": days, "as_of": _stamp(instant),
            "events": events[:512], "omitted": max(0, len(events) - 512),
            "more_schedules": len(rows) > 1024, "unknown": unknown, "pending": pending}

class LocalService:
    def __init__(self, state_dir: Path) -> None:
        state_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.state_dir = state_dir
        self.desk = None
        self.routines = None
        self.usage = None
        if _available("agent_desk"):
            from .agent_desk import AgentDesk
            self.desk = AgentDesk()
        if _available("routines"):
            from .routines import RoutineStore
            self.routines = RoutineStore(state_dir / "routines.sqlite3")
        if _available("usage"):
            from .usage import UsageLedger
            self.usage = UsageLedger(state_dir / "usage.sqlite3")

    def project_status(self) -> dict:
        from .workbench import default_status
        result = default_status()
        if self.desk is not None:
            result["agent"] = self.desk.status()
        if self.routines is not None:
            result["routines"] = self.routines.list()
            result["today"] = self.routines.today()
            result["routines_available"] = True
        if self.usage is not None:
            result["usage"] = {"available": True, **self.usage.summary()}
        return result

    def week(self) -> dict:
        if self.routines is None:
            raise ValueError("Routine store unavailable")
        return project_week(self.routines.path)

    def command(self, data: dict) -> dict:
        if self.routines is None:
            raise RuntimeError("Routine store unavailable")
        command = data.get("command")
        if type(command) is not str:
            raise ValueError("A local command is required")
        schema = {
            "add-today": ({"title"}, set()),
            "add-routine": ({"title", "at"}, {"tz", "days", "missed"}),
            "pause-routine": ({"id"}, set()),
            "resume-routine": ({"id"}, set()),
            "skip-routine": ({"id", "expected_next_at"}, set()),
            "complete-today": ({"id"}, {"done"}),
        }
        if command not in schema:
            raise ValueError("Unknown local command")
        required, optional = schema[command]
        supplied = set(data) - {"command"}
        if not required <= supplied <= required | optional:
            raise ValueError("Unexpected or missing command fields")
        for key in ("title", "at", "tz", "missed", "expected_next_at"):
            if key in data and (type(data[key]) is not str or len(data[key]) > 240):
                raise ValueError(f"Invalid {key}")
        if "id" in data and (type(data["id"]) is not int or not 1 <= data["id"] < 2**63):
            raise ValueError("Invalid item ID")
        if "days" in data:
            days = data["days"]
            if type(days) is not list or not 1 <= len(days) <= 7 or any(
                type(day) is not int or day not in range(7) for day in days
            ):
                raise ValueError("Invalid weekdays")
        if "done" in data and type(data["done"]) is not bool:
            raise ValueError("Invalid completion state")
        match command:
            case "add-today":
                return self.routines.add_today(data["title"])
            case "add-routine":
                fields = {k: data[k] for k in optional if k in data}
                return self.routines.add(data["title"], data["at"], **fields)
            case "pause-routine":
                return self.routines.pause(data["id"])
            case "resume-routine":
                return self.routines.resume(data["id"])
            case "skip-routine":
                return self.routines.skip(data["id"], expected_next_at=data["expected_next_at"])
            case "complete-today":
                return self.routines.complete(data["id"], done=data.get("done", True))
        raise AssertionError("Command schema and dispatch disagree")

    def tick(self) -> None:
        if self.routines is not None:
            self.routines.tick()


STORE_ERRORS = (ValueError, OSError, sqlite3.Error)

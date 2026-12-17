"""Workbench projection and scoped local routine commands."""
from __future__ import annotations

import importlib.util
import sqlite3
from pathlib import Path


def _available(name: str) -> bool:
    return importlib.util.find_spec(f"aios.{name}") is not None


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

    def background_routines_status(self) -> dict[str, str]:
        """Optional status for the local Workbench GET; never changes scheduling."""
        from .background_routines import background_routines_status
        from .workbench import default_state_dir
        return background_routines_status(self.state_dir, expected_state_dir=default_state_dir())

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

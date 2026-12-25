"""Local token and USD budget ledger. No credentials or network transport."""
from __future__ import annotations

import re
import sqlite3
from contextlib import closing, contextmanager
from dataclasses import KW_ONLY, dataclass
from pathlib import Path
from typing import Iterator

_MAX_INT = 2**63 - 1
_MILLION = 1_000_000

_SCHEMA = """
CREATE TABLE IF NOT EXISTS usage_calls (
    call_id TEXT PRIMARY KEY,
    state TEXT NOT NULL CHECK (state IN ('reserved','unknown','settled','cancelled')),
    provider TEXT, model TEXT, task_id TEXT, run_id TEXT,
    input_bound INTEGER NOT NULL CHECK (input_bound >= 0),
    output_bound INTEGER NOT NULL CHECK (output_bound > 0),
    input_rate INTEGER NOT NULL CHECK (input_rate > 0),
    output_rate INTEGER NOT NULL CHECK (output_rate > 0),
    cache_rate INTEGER CHECK (cache_rate BETWEEN 0 AND input_rate),
    max_tool_micros INTEGER NOT NULL CHECK (max_tool_micros >= 0),
    reserved_micros INTEGER NOT NULL CHECK (reserved_micros > 0),
    input_tokens INTEGER CHECK (input_tokens >= 0),
    output_tokens INTEGER CHECK (output_tokens >= 0),
    cached_input_tokens INTEGER CHECK (cached_input_tokens BETWEEN 0 AND input_tokens),
    latency_ms INTEGER CHECK (latency_ms >= 0),
    tool_micros INTEGER CHECK (tool_micros >= 0),
    computed_micros INTEGER CHECK (computed_micros >= 0),
    reported_micros INTEGER CHECK (reported_micros >= 0),
    spent_micros INTEGER CHECK (spent_micros >= 0),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CHECK (
        (state = 'settled' AND input_tokens IS NOT NULL
         AND output_tokens IS NOT NULL AND spent_micros IS NOT NULL)
        OR (state <> 'settled' AND input_tokens IS NULL
            AND output_tokens IS NULL AND spent_micros IS NULL)
    )
) STRICT
"""
_TOTALS = """
SELECT SUM(input_tokens) AS input_tokens, SUM(output_tokens) AS output_tokens,
       SUM(spent_micros) AS spent_micros,
       COUNT(reported_micros) FILTER (WHERE state = 'settled') AS reported_calls,
       SUM(reported_micros) FILTER (WHERE state = 'settled') AS reported_subtotal_micros,
       SUM(input_bound + output_bound)
           FILTER (WHERE state IN ('reserved', 'unknown')) AS held_tokens,
       SUM(reserved_micros)
           FILTER (WHERE state IN ('reserved', 'unknown')) AS held_micros,
       COUNT(*) FILTER (WHERE state = 'reserved') AS reserved_calls,
       COUNT(*) FILTER (WHERE state = 'unknown') AS unknown_calls,
       COUNT(*) FILTER (WHERE state = 'settled') AS settled_calls,
       COUNT(*) FILTER (WHERE state = 'cancelled') AS cancelled_calls
FROM usage_calls
"""


class BudgetError(ValueError):
    """The caller must not dispatch or retry a call after a ledger error."""


def _integer(name: str, value: int, minimum: int = 0) -> int:
    if type(value) is not int or not minimum <= value <= _MAX_INT:
        raise BudgetError(f"{name} must be an integer in [{minimum}, {_MAX_INT}]")
    return value


def _check_id(call_id: str) -> None:
    if not isinstance(call_id, str) or not re.fullmatch(r"[A-Za-z0-9._:/-]{1,128}", call_id):
        raise BudgetError("Expected an opaque ID or public model label")


def _cost(inputs: int, outputs: int, input_rate: int, output_rate: int, *,
          cached: int = 0, cache_rate: int | None = None, tools: int = 0) -> int:
    _integer("input tokens", inputs)
    _integer("output tokens", outputs)
    _integer("total tokens", inputs + outputs)
    if not 0 <= cached <= inputs:
        raise BudgetError("Cached tokens are a subset of input tokens")
    # Round up once per call, not per token or fraction of a dollar.
    numerator = inputs * input_rate + outputs * output_rate
    if cache_rate is not None:
        numerator -= cached * (input_rate - cache_rate)
    return _integer("cost", tools + (numerator + _MILLION - 1) // _MILLION)


@dataclass(frozen=True)
class UsageLedger:
    """One cumulative spending envelope per local file. All writes serialize."""

    db_path: Path | str
    _: KW_ONLY
    api_enabled: bool = False
    token_limit: int = 0
    budget_micros: int = 0
    request_limit: int = 100

    def __post_init__(self) -> None:
        if not self.db_path or str(self.db_path) == ":memory:":
            raise BudgetError("Use a persistent ledger file")
        object.__setattr__(self, "db_path", Path(self.db_path).absolute())
        if type(self.api_enabled) is not bool:
            raise BudgetError("api_enabled must be boolean")
        _integer("token limit", self.token_limit)
        _integer("budget", self.budget_micros)
        _integer("request limit", self.request_limit)

    @contextmanager
    def _db(self, *, write: bool = False, create: bool = False) -> Iterator[sqlite3.Connection]:
        path = Path(self.db_path)
        if write and not create and not path.exists():
            raise BudgetError("No such reservation")
        if create:
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        mode = "rwc" if create else ("rw" if write else "ro")
        with closing(sqlite3.connect(path.as_uri() + "?mode=" + mode, uri=True,
                                     isolation_level=None, timeout=5)) as db:
            db.row_factory = sqlite3.Row
            if write:
                db.execute("PRAGMA synchronous=FULL")
                if create:
                    # Keep the schema even if the very first request is denied.
                    db.execute(_SCHEMA)
                db.execute("BEGIN IMMEDIATE")
            yield db
            if write:
                db.execute("COMMIT")
            # Closing on an exception rolls back any uncommitted transaction.

    def _summary(self, db: sqlite3.Connection | None) -> dict[str, int | bool | str | None]:
        if db is None:
            values = dict.fromkeys((
                "input_tokens", "output_tokens", "spent_micros", "held_tokens",
                "held_micros", "reserved_calls", "unknown_calls", "settled_calls",
                "cancelled_calls", "reported_calls", "reported_subtotal_micros",
            ), 0)
        else:
            row = db.execute(_TOTALS).fetchone()
            values = {key: row[key] or 0 for key in row.keys()}
        spent = values["input_tokens"] + values["output_tokens"]
        tokens = self.token_limit - spent - values["held_tokens"]
        money = self.budget_micros - values["spent_micros"] - values["held_micros"]
        calls = self.request_limit - sum(values[k] for k in (
            "reserved_calls", "unknown_calls", "settled_calls"
        ))
        # Only reconciled calls contribute. A reported all-in charge replaces
        # (never augments) the local estimate for the same call. Missing
        # evidence is distinct from a confirmed zero-cost settlement.
        reported = values["reported_calls"]
        estimated = values["settled_calls"] - reported
        reported_subtotal = values.pop("reported_subtotal_micros")
        basis = ("mixed" if reported and estimated else "reported" if reported
                 else "estimated" if estimated else "unknown")
        return {
            "settled_cost_basis": basis,
            "reported_subtotal_micros": reported_subtotal if reported else None,
            "estimated_subtotal_micros": (
                values["spent_micros"] - reported_subtotal if estimated else None
            ),
            "request_limit": self.request_limit, "remaining_requests": max(0, calls),
            "overage_requests": max(0, -calls),
            **values, "api_enabled": self.api_enabled, "token_limit": self.token_limit,
            "budget_micros": self.budget_micros, "spent_tokens": spent,
            "remaining_tokens": max(0, tokens), "remaining_micros": max(0, money),
            "overage_tokens": max(0, -tokens), "overage_micros": max(0, -money),
        }

    def summary(self) -> dict[str, int | bool | str | None]:
        """One local snapshot; no file creation on first launch.

        The cost basis describes settled ledger calls only, not the account's
        invoice. An unresolved dispatch remains in held_micros/unknown_calls.
        """
        if not Path(self.db_path).exists():
            return self._summary(None)
        with self._db() as db:
            return self._summary(db)

    def pending(self) -> list[dict]:
        """Outstanding holds, including calls interrupted by a process crash."""
        if not Path(self.db_path).exists():
            return []
        with self._db() as db:
            rows = db.execute("""
                SELECT call_id, state, created_at, reserved_micros AS held_micros,
                       input_bound + output_bound AS held_tokens
                FROM usage_calls WHERE state IN ('reserved', 'unknown')
                ORDER BY created_at, call_id
            """)
            return [dict(row) for row in rows]

    def _require_enabled(self) -> None:
        if not self.api_enabled:
            raise BudgetError("API access is off")

    def reserve(self, call_id: str, *, input_tokens: int, max_output_tokens: int,
                input_micros_per_million: int, output_micros_per_million: int,
                cache_micros_per_million: int | None = None, max_tool_micros: int = 0,
                provider: str | None = None, model: str | None = None,
                task_id: str | None = None, run_id: str | None = None) -> int:
        """Reserve an upper bound before dispatch. IDs can never be reused."""
        self._require_enabled()
        _check_id(call_id)
        _integer("max output tokens", max_output_tokens, 1)
        ir = _integer("input price", input_micros_per_million, 1)
        out = _integer("output price", output_micros_per_million, 1)
        for label in (provider, model, task_id, run_id):
            if label is not None:
                _check_id(label)
        if cache_micros_per_million is not None:
            if _integer("cache price", cache_micros_per_million) > ir:
                raise BudgetError("Input price must cover the worst-case cache rate")
        _integer("tool budget", max_tool_micros)
        hold = _cost(input_tokens, max_output_tokens, ir, out, tools=max_tool_micros)
        with self._db(write=True, create=True) as db:
            totals = self._summary(db)
            if not totals["remaining_requests"]:
                raise BudgetError("Request limit exceeded")
            if input_tokens + max_output_tokens > totals["remaining_tokens"]:
                raise BudgetError("Token limit exceeded")
            if hold > totals["remaining_micros"]:
                raise BudgetError("Cost limit exceeded")
            if db.execute("SELECT 1 FROM usage_calls WHERE call_id=?", (call_id,)).fetchone():
                raise BudgetError("Call ID already used")
            db.execute("""
                INSERT INTO usage_calls
                    (call_id,state,input_bound,output_bound,input_rate,output_rate,reserved_micros,
                     cache_rate,max_tool_micros,provider,model,task_id,run_id)
                VALUES (?, 'reserved', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (call_id, input_tokens, max_output_tokens, ir, out, hold,
                  cache_micros_per_million, max_tool_micros, provider, model, task_id, run_id))
        return hold

    @staticmethod
    def _call(db: sqlite3.Connection, call_id: str) -> sqlite3.Row:
        row = db.execute("SELECT * FROM usage_calls WHERE call_id=?", (call_id,)).fetchone()
        if row is None:
            raise BudgetError("No such reservation")
        return row

    def receipt(self, call_id: str) -> dict:
        """Get one call's bounds, pricing snapshot, status and optional metering."""
        _check_id(call_id)
        if not Path(self.db_path).exists():
            raise BudgetError("No such reservation")
        with self._db() as db:
            return dict(self._call(db, call_id))

    def _transition(self, call_id: str, state: str, *, dispatch: bool = False) -> None:
        _check_id(call_id)
        with self._db(write=True) as db:
            current = self._call(db, call_id)["state"]
            if current == state and not dispatch:
                return
            if current != "reserved":
                raise BudgetError("Call is not awaiting dispatch")
            if dispatch:
                totals = self._summary(db)
                if any(totals[key] for key in (
                    "overage_tokens", "overage_micros", "overage_requests"
                )):
                    raise BudgetError("Holds and charges exceed the current limits")
            db.execute("UPDATE usage_calls SET state=? WHERE call_id=?", (state, call_id))

    def begin_dispatch(self, call_id: str) -> None:
        """Claim once BEFORE I/O. A crash or timeout must leave the hold intact."""
        self._require_enabled()
        self._transition(call_id, "unknown", dispatch=True)

    def mark_unknown(self, call_id: str) -> None:
        """Record uncertainty, never permission for another attempt."""
        self._transition(call_id, "unknown")

    def cancel(self, call_id: str) -> None:
        """Release a reservation only when dispatch has not begun."""
        self._transition(call_id, "cancelled")

    def reconcile(self, call_id: str, *, input_tokens: int, output_tokens: int,
                  cached_input_tokens: int | None = None, tool_micros: int | None = None,
                  reported_micros: int | None = None, latency_ms: int | None = None) -> int:
        """Apply confirmed totals once. A reported charge includes all tools/discounts."""
        _check_id(call_id)
        details = {
            "input_tokens": input_tokens, "output_tokens": output_tokens,
            "cached_input_tokens": cached_input_tokens, "tool_micros": tool_micros,
            "reported_micros": reported_micros, "latency_ms": latency_ms,
        }
        for key, value in details.items():
            if value is not None:
                _integer(key, value)
        with self._db(write=True) as db:
            row = self._call(db, call_id)
            if row["state"] == "cancelled":
                raise BudgetError("Cannot settle a cancelled reservation")
            if row["max_tool_micros"] and tool_micros is None and reported_micros is None:
                raise BudgetError("Unresolved tool charges; retain the hold")
            computed = _cost(
                input_tokens, output_tokens, row["input_rate"], row["output_rate"],
                cached=cached_input_tokens or 0, cache_rate=row["cache_rate"],
                tools=tool_micros or 0,
            )
            if row["max_tool_micros"] and tool_micros is None:
                computed = None  # No comparable all-in local estimate.
            spent = computed if reported_micros is None else reported_micros
            if row["state"] == "settled":
                if all(row[key] == value for key, value in details.items()):
                    return row["spent_micros"]
                raise BudgetError("Conflicting settlement")
            db.execute("""
                UPDATE usage_calls SET state='settled', input_tokens=:input_tokens,
                    output_tokens=:output_tokens, cached_input_tokens=:cached_input_tokens,
                    tool_micros=:tool_micros, reported_micros=:reported_micros,
                    latency_ms=:latency_ms, computed_micros=:computed, spent_micros=:spent
                WHERE call_id=:call_id
            """, {**details, "computed": computed, "spent": spent, "call_id": call_id})
        return spent

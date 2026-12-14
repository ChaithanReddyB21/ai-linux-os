# Local routines and Today

The Workbench stores schedules, run history and Today entries in `routines.sqlite3` inside its state directory. A routine posts one local task. A title is text, never an instruction to an agent, shell, browser or external service. No AI provider, calendar, mail account or internet connection is required.

## Workbench commands

Run from the project root. The following examples share one state directory. Use the IDs printed by each command; routine IDs and Today entry IDs are separate.

```text
python -m aios add-routine "Check submissions" 09:15 --tz Asia/Kolkata --missed latest
python -m aios list-routines
python -m aios run-due
python -m aios add-today "Review the design document"
python -m aios status
python -m aios complete-today 1
python -m aios pause-routine 1
python -m aios resume-routine 1
python -m aios skip-routine 1
```

Pass `--state-dir PATH` **before** the subcommand to use a different local database. The running Workbench checks due schedules on startup and approximately every 30 seconds. The CLI's `run-due` checks once. `status` does not post tasks. There is no installed timer service, background process surviving Workbench exit, system wake or power-off execution. After a gap, start the Workbench or run `run-due` to catch up.

## Schedule contract

- The CLI creates daily routines. Python callers can pass `days=[0, 1, 2, 3, 4]` for weekdays, with Monday = 0 and Sunday = 6. Times are local 24-hour `HH:MM`. Creating a routine exactly at its scheduled instant includes that instant; creating it later schedules the next eligible day.
- The default timezone is Asia/Kolkata, not the machine's guessed offset. UTC and fixed offsets such as `+05:30` always work. Other named zones require the Python runtime to have access to IANA timezone data. Without this data, Asia/Kolkata uses the modern fixed UTC+05:30 offset. An unavailable zone fails validation instead of silently changing the time. Use an up-to-date system timezone database on Linux.
- A nonexistent spring-forward time is skipped. A repeated fall-back time runs on its first occurrence only. Changing the displayed timezone does not change an existing routine's timezone. Stored timestamps are UTC ISO 8601 strings.
- `latest` collapses overdue occurrences into one Today entry for the most recent eligible time. `skip` does the same only if that time is at most five minutes late; otherwise it records an expired window without posting. This grace period tolerates normal polling jitter.
- Paused schedules never post. Resume discards the backlog through the resume instant. Skip advances one future occurrence or discards the current overdue window. Callers can supply `expected_next_at` to reject a stale or duplicate Skip action.
- Today includes entries posted or completed on the selected local date, plus unfinished older entries by default. Completing an entry twice preserves the first completion time. Reopening it clears that time.
- A poll uses a SQLite write transaction for the unique claim `(routine_id, scheduled_at)`, cursor advancement and local entry insert. Concurrent pollers cannot post the same occurrence twice. Failure before commit rolls the transaction back. A run ledger row spans `window_start` through `scheduled_at`; older occurrences in the same window are coalesced. These guarantees apply to this database, not to external operations or restoring an older backup.

## Python API

```python
from pathlib import Path
from aios.routines import RoutineStore, next_occurrence

store = RoutineStore(Path("local-state") / "routines.sqlite3")
item = store.add("Check submissions", "09:15", days=[0, 1, 2, 3, 4])
print(store.list())
new_entries = store.tick()
print(store.today(tz="Asia/Kolkata"), store.history(limit=20))
```

`store.add_today(title)`, `store.complete(entry_id, done=True)`, `store.pause(routine_id)`, `store.resume(routine_id)` and `store.skip(routine_id, expected_next_at=...)` return the updated record. IDs are positive integers. `store.today(include_overdue=False)` hides older unfinished entries. `next_occurrence(at, after=aware_datetime, tz=..., days=...)` returns the first UTC instant strictly after the supplied instant. Time-sensitive methods accept an aware datetime as keyword `now` for repeatable testing.

The database is local plaintext, not encrypted by this module. Protect it using a private state directory and OS disk security. Keep it on a local filesystem with working SQLite locks. Do not include secrets in titles. There is no external notification delivery, cross-device sync or account access.

## Verification

```text
python -B -m unittest discover -s tests -p test_routines.py -v
```

Tests use disposable databases and an in-memory timezone fixture. They cover concurrent pollers, rollback, restart, long gaps, clock reversal, skip/pause/resume, weekday scheduling, DST and local-day boundaries. They do not verify a booted Linux image or hardware wake.

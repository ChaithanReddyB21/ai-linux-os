"""Read-only *receipt consistency* check for a future private Dusk opt-out probe.

No process, files, clock, VM, DB, or systemd access. No receipt is trusted by
virtue of parsing. The caller must bind expectations independently (including
a held-open overlay dev/inode and distinct boot challenges) and authenticate
both host and guest observations. Do not use stdout from a guest as both.

Each state digest is SHA-256 of ALL canonical routine_schedule, routine_run
and routine_entry rows/columns (including IDs and timestamps), not of a
summary projection. The producer must verify the two known unpaused routines,
one scheduled for each declared time, and derive counts for their exact due
keys using read-only, consistent SQLite transactions. db is [fs UUID, inode].
Per-boot evidence must establish the manager stayed active and Workbench
closed throughout the measured interval, with continuous, lossless monitoring
of service invocations/jobs. The second monitor must start at manager startup.
All times are integer milliseconds. A valid result is not installed-OS proof.
"""
from __future__ import annotations

import json
import re


class Rejected(ValueError):
    """The code is a fixed public stage, never receipt contents."""


def require(test, code):
    if not test:
        raise Rejected(code)


def shape(item, names):
    require(type(item) is dict and set(item) == set(names.split()), "SHAPE")
    return item


def integer(v, lo=0):
    return type(v) is int and lo <= v < 2**63


def hexid(v, size):
    return type(v) is str and len(v) == size and bool(re.fullmatch("[0-9a-f]+", v)) and v != "0"*size


def distinct(a, b, size):
    return hexid(a, size) and hexid(b, size) and a != b


def same_pair(v, predicate):
    return type(v) is list and len(v) == 2 and all(predicate(n) for n in v)


def load_receipt(raw):
    require(type(raw) is bytes and len(raw) <= 65536, "SHAPE")
    def fields(pairs):
        d = dict(pairs)
        require(len(d) == len(pairs), "SHAPE")
        return d
    try:
        obj = json.loads(raw.decode("ascii"), object_pairs_hook=fields,
                         parse_constant=lambda _: require(False, "SHAPE"))
        require(type(obj) is dict, "SHAPE")
        return obj
    except (UnicodeError, ValueError, RecursionError):
        raise Rejected("SHAPE") from None


def anchors(a):
    shape(a, "base overlay nonces subject_due sentinel_due uid")
    require(hexid(a["base"], 64) and same_pair(a["overlay"], lambda n: integer(n, 1)), "BINDING")
    require(same_pair(a["nonces"], lambda n: hexid(n, 32)) and distinct(*a["nonces"], 32), "BINDING")
    x, y = a["subject_due"], a["sentinel_due"]
    require(all(integer(n, 60000) and n % 60000 == 0 for n in (x, y)) and x < y
            and integer(a["uid"], 1000) and a["uid"] < 60000, "BINDING")


def snapshot(s, a, posted):
    shape(s, "db digest utc mono schedules posted_rows posted_entries sentinel_rows sentinel_entries sentinel_due sentinel_paused")
    require(type(s["db"]) is list and len(s["db"]) == 2 and hexid(s["db"][0], 32)
            and integer(s["db"][1], 1) and hexid(s["digest"], 64), "DATABASE")
    require(integer(s["utc"], 1) and integer(s["mono"], 1), "CLOCK")
    for k, expected in (("schedules", 2), ("posted_rows", posted), ("posted_entries", posted),
                        ("sentinel_rows", 0), ("sentinel_entries", 0), ("sentinel_due", a["sentinel_due"])):
        require(integer(s[k]) and s[k] == expected, "HISTORY")
    require(s["sentinel_paused"] is False, "HISTORY")


def coherent(x, y):
    dr, dm = y["utc"] - x["utc"], y["mono"] - x["mono"]
    require(dr > 0 and dm > 0 and abs(dr - dm) <= 1500, "CLOCK")


def epoch(e, nonce, a):
    shape(e, "nonce boot overlay base uid poweroff manager_active workbench_closed lossless")
    require(e["nonce"] == nonce and hexid(e["boot"], 32) and e["base"] == a["base"]
            and same_pair(e["overlay"], lambda n: integer(n, 1)) and e["overlay"] == a["overlay"]
            and integer(e["uid"]) and e["uid"] == a["uid"], "BINDING")
    for k in ("poweroff", "manager_active", "workbench_closed", "lossless"):
        require(e[k] is True, "COVERAGE")


def off_window(w, a, ref, reboot):
    shape(w, "first last timer_disabled timer_inactive service_inactive consent_absent queued_jobs triggers activations origin")
    require(w["origin"] == ("manager-start" if reboot else "after-drain"), "COVERAGE")
    for k in ("timer_disabled", "timer_inactive", "service_inactive", "consent_absent"):
        require(w[k] is True, "OPTOUT")
    for k in ("queued_jobs", "triggers", "activations"):
        require(integer(w[k]) and w[k] == 0, "OPTOUT")
    for s in (w["first"], w["last"]):
        snapshot(s, a, 1)
        require(s["db"] == ref["db"] and s["digest"] == ref["digest"], "HISTORY")
    start, stop = w["first"], w["last"]
    coherent(start, stop)
    # Wait a FULL eligible minutely boundary plus the shipped AccuracySec=10s.
    # Second boot starts with the same already-overdue sentinel.
    due = a["sentinel_due"]
    if reboot:
        require(start["utc"] >= due, "DUE_WINDOW")
    else:
        require(start["utc"] < due, "DUE_WINDOW")
    boundary = max(due, (start["utc"] // 60000 + 1) * 60000)
    require(stop["utc"] > boundary + 10000, "DUE_WINDOW")


def audit(a, r):
    """Return a scoped verdict or raise Rejected(stage). No mutation/IO."""
    anchors(a)
    shape(r, "version first_boot second_boot before positive control optout first_window second_window base_after")
    require(r["version"] == "dusk.optout.consistency.v1" and r["base_after"] == a["base"], "BINDING")
    first, second = r["first_boot"], r["second_boot"]
    epoch(first, a["nonces"][0], a)
    epoch(second, a["nonces"][1], a)
    require(distinct(first["boot"], second["boot"], 32), "REBOOT")
    before, positive, control = r["before"], r["positive"], r["control"]
    snapshot(before, a, 0)
    snapshot(positive, a, 1)
    shape(control, "subject_due trigger_mono start_mono exit_mono normal_success timer_owned")
    require(integer(control["subject_due"]) and control["subject_due"] == a["subject_due"]
            and control["normal_success"] is True and control["timer_owned"] is True, "POSITIVE")
    require(before["db"] == positive["db"] and before["digest"] != positive["digest"]
            and before["utc"] < a["subject_due"] <= positive["utc"] < a["sentinel_due"], "POSITIVE")
    coherent(before, positive)
    times = [control[k] for k in ("trigger_mono", "start_mono", "exit_mono")]
    require(all(integer(n, 1) for n in times) and before["utc"] + times[0] - before["mono"] + 1500 >= a["subject_due"]
            and before["mono"] < times[0]
            <= times[1] < times[2] <= positive["mono"], "POSITIVE")
    # In particular do not accept fixture cleanup, stopping service, deleting
    # history, repeating disable on reboot, or a guessed user path.
    op = shape(r["optout"], "actions success drained reconfigure_after_second_boot")
    require(op["actions"] == ["unlink-consent-marker", "user-disable-now-timer"] and
            op["success"] is True and op["drained"] is True and
            op["reconfigure_after_second_boot"] is False, "OPTOUT")
    w1, w2 = r["first_window"], r["second_window"]
    off_window(w1, a, positive, False)
    off_window(w2, a, positive, True)
    coherent(positive, w1["first"])
    require(w1["last"]["utc"] < w2["first"]["utc"] - w2["first"]["mono"] + 1500, "REBOOT")
    return "CONSISTENT OPTOUT_TWO_BOOTS_RECEIPT_ONLY"

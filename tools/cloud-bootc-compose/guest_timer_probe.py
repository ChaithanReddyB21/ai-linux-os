#!/usr/bin/env python3
"""Private synthetic guest proof. Never import this as an installed app unit.

A separate VM harness must supply a fresh, root-owned login-ready marker and
three independently reviewed package hashes. No Workbench, timer setup or VM
launch occurs merely by importing the module or omitting --test-only.
"""
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from hashlib import sha256
import os
from pathlib import Path
import pwd
import re
import shlex
import sqlite3
import stat
import subprocess
import sys
import time
from uuid import UUID

ACCOUNT = "duskkiosk"
TIMER = "dusk-routine.timer"
SERVICE = "dusk-routine.service"
UNITS = Path("/usr/lib/systemd/user")
APP = Path("/usr/lib/ai-linux-os")
READY = Path("/run/dusk-routine-fixture/login-ready")
CONSENT = "background-routines.enabled"
DB = "routines.sqlite3"
TITLE = "Synthetic Dusk timer verification"
MAX_WAIT = 155
DIAG_PHASES = frozenset((
    "LOGIN USER_MANAGER NETWORK PINNED_UNITS MANAGER_BIND "
    "TIMER_ADMISSION SEED CONSENT ENABLE FIRST_EPOCH "
    "FIRST_AUDIT SECOND_EPOCH SECOND_AUDIT CLEANUP FINAL_IDENTITY "
).split())
DIAG_REASONS = frozenset((
    "UNSAFE_INPUT CHANGED_INPUT COMMAND_OUTPUT SYSTEMD_PROPERTIES DISPOSABLE_USER "
    "VM_ENFORCING NONADMIN BOOT_ID LOGIN_MARKER EXISTING_LOCAL_LOGIN "
    "EXISTING_USER_MANAGER USER_BUS LOOPBACK_ONLY DISPOSABLE_HOME PINNED_USER_UNIT "
    "REQUIRED_CONSENT EXPECTED_SCHEDULER QUIET_UNIT_ENTRY TYPED_SYSTEMD_PROPERTIES MANAGER_STATE_ENV "
    "FRESH_TIMER_STAMP INSTALLED_UNIT_SHAPE TIMER_OWNS_SERVICE CLEAN_TIMER CLEAN_SERVICE "
    "CLEAN_TIMER_STAMP WORKBENCH_ACTIVE TIMED_UNIT_FAILED NOT_MINUTELY FRESH_PRIVATE_STATE "
    "SQLITE_INTEGRITY OFF_BY_DEFAULT REALTIME_STEPPED SEED_UNIQUE SEED_STATE "
    "FIRST_TIMER_POST SECOND_TIMER_DUPLICATE CLEAN_SQLITE_STATE CLEAN_PRIVATE_STATE PINNED_ROUTINE_STORE "
    "INSTALLED_ROUTINE_STORE PRIVATE_HOME SAME_MANAGER_ENFORCING TIMER_EDGE_MISSING SERVICE_EXIT_MISSING "
    "QUERY_TIMEOUT QUERY_FAILED INPUT_UNAVAILABLE INTERRUPTED UNCLASSIFIED "
).split())


def quiet_reason(exc):
    if isinstance(exc, Blocked) and len(exc.args)==1 and type(exc.args[0]) is str:
        return exc.args[0] if exc.args[0] in DIAG_REASONS else "UNCLASSIFIED"
    if isinstance(exc, subprocess.TimeoutExpired):
        return "QUERY_TIMEOUT"
    if isinstance(exc, subprocess.CalledProcessError):
        return "QUERY_FAILED"
    if isinstance(exc, (OSError, KeyError, UnicodeError)):
        return "INPUT_UNAVAILABLE"
    if isinstance(exc, KeyboardInterrupt):
        return "INTERRUPTED"
    return "UNCLASSIFIED"


def emit_diagnostic(nonce, phase, exc):
    if phase in DIAG_PHASES and re.fullmatch("[a-f0-9]{32}", nonce):
        print(f"DUSK-TIMER-DIAG:{nonce}:{phase}:{quiet_reason(exc)}", flush=True)


class Blocked(Exception):
    pass


def need(ok, reason):
    if not ok:
        raise Blocked(reason)


def read(path, *, owner, bound=400000):
    s = path.lstat()
    need(stat.S_ISREG(s.st_mode) and s.st_uid == owner and s.st_nlink == 1
         and s.st_mode & 0o022 == 0 and 0 < s.st_size <= bound, "UNSAFE_INPUT")
    with path.open("rb") as f:
        body = f.read(bound+1)
    need(len(body) == s.st_size, "CHANGED_INPUT")
    return body


def cmd(arguments, env=None):
    result = subprocess.run(arguments, timeout=10, check=True,
                            env=env or {"PATH":"/usr/bin:/bin","LANG":"C"},
                            stdout=subprocess.PIPE,stderr=subprocess.DEVNULL)
    need(len(result.stdout) < 32768, "COMMAND_OUTPUT")
    return result.stdout.decode("utf-8", errors="strict").strip()


def pairs(raw, keys):
    rows = [line.split("=",1) for line in raw.splitlines()]
    need(len(rows)==len(keys) and all(len(row)==2 for row in rows), "SYSTEMD_PROPERTIES")
    result = dict(rows)
    need(set(result)==set(keys) and len(result)==len(rows), "SYSTEMD_PROPERTIES")
    return result


def query(args, keys, env=None):
    return pairs(cmd([*args, *("--property="+k for k in keys)],env),keys)


def loopback_only(raw):
    # Read the manager's network namespace too: the observer's private
    # network alone would not establish that the timer runs offline.
    names = [line.partition(":")[0].strip() for line in raw.splitlines()[2:]
             if ":" in line]
    return names == ["lo"]


def exact_login(nonce, diagnostic=lambda phase: None):
    diagnostic("LOGIN")
    entry = pwd.getpwnam(ACCOUNT)
    uid = entry.pw_uid
    need(os.geteuid()==uid and 1000<=uid<60000 and entry.pw_dir in
         ("/home/duskkiosk","/var/home/duskkiosk"), "DISPOSABLE_USER")
    need(cmd(["/usr/bin/systemd-detect-virt","--vm"]) in ("kvm","qemu")
         and Path("/run/ostree-booted").is_file()
         and Path("/sys/fs/selinux/enforce").read_text().strip()=="1", "VM_ENFORCING")
    cap = [x.split()[-1] for x in Path("/proc/self/status").read_text().splitlines()
           if x.startswith("CapEff:")]
    need(len(cap)==1 and int(cap[0],16)==0, "NONADMIN")
    boot = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    parsed = UUID(boot)
    need(parsed.version==4 and str(parsed)==boot, "BOOT_ID")
    marker_dir = READY.parent.lstat()
    need(stat.S_ISDIR(marker_dir.st_mode) and marker_dir.st_uid==0
         and marker_dir.st_mode & 0o022 == 0 and READY.resolve(strict=True)==READY,
         "LOGIN_MARKER")
    marker = read(READY,owner=0,bound=256).decode("ascii")
    pattern = f"DUSK_ROUTINE_LOGIN_V1:{nonce}:{boot}:{uid}:([a-zA-Z0-9]{{1,24}})\\n"
    match = re.fullmatch(pattern,marker)
    need(match is not None, "LOGIN_MARKER")
    seat = match[1]
    keys = ("Name","User","Active","Remote","Type","Class","Seat","Service")
    need(query(["/usr/bin/loginctl","show-session",seat],keys)==
         dict(zip(keys,(ACCOUNT,str(uid),"yes","no","wayland","user","seat0","plasmalogin-autologin"))),
         "EXISTING_LOCAL_LOGIN")
    diagnostic("USER_MANAGER")
    p = query(["/usr/bin/loginctl","show-user",str(uid)],("Linger","RuntimePath","Service"))
    runtime = Path("/run/user")/str(uid)
    need(p=={"Linger":"no","RuntimePath":str(runtime),"Service":f"user@{uid}.service"},
         "EXISTING_USER_MANAGER")
    s = runtime.lstat()
    socket = (runtime/"bus").lstat()
    need(stat.S_ISDIR(s.st_mode) and s.st_uid==uid and s.st_mode&0o077==0
         and stat.S_ISSOCK(socket.st_mode) and socket.st_uid==uid, "USER_BUS")
    p = query(["/usr/bin/systemctl","show",f"user@{uid}.service"],("MainPID","ActiveState"))
    need(p["ActiveState"]=="active" and p["MainPID"].isdigit() and int(p["MainPID"])>1,
         "EXISTING_USER_MANAGER")
    diagnostic("NETWORK")
    manager_proc = Path("/proc")/p["MainPID"]
    need(manager_proc.stat().st_uid==uid
         and loopback_only(Path("/proc/self/net/dev").read_text())
         and loopback_only((manager_proc/"net/dev").read_text()), "LOOPBACK_ONLY")
    home = Path(entry.pw_dir).resolve(strict=True)
    need(home in (Path("/home/duskkiosk"),Path("/var/home/duskkiosk"))
         and home.lstat().st_uid==uid, "DISPOSABLE_HOME")
    return uid, boot, seat, p["MainPID"], runtime, home


def check_units(service_pin,timer_pin):
    contents = {}
    for name,pin in ((SERVICE,service_pin),(TIMER,timer_pin)):
        raw = read(UNITS/name,owner=0)
        need(sha256(raw).hexdigest()==pin, "PINNED_USER_UNIT")
        text = raw.decode("utf-8")
        need(text.splitlines().count("ConditionPathExists=%S/ai-linux-os/"+CONSENT)==1,
             "REQUIRED_CONSENT")
        contents[name]=text.splitlines()
    need("OnCalendar=minutely" in contents[TIMER] and "Type=oneshot" in contents[SERVICE],
         "EXPECTED_SCHEDULER")
    entries = [row.split("=",1)[1] for row in contents[SERVICE] if row.startswith("ExecStart=")]
    # Only the reviewed scrubbed-environment invocation, not other wrappers.
    command = ["/usr/bin/env","-i","/usr/bin/ai-linux-os","--state-dir",
               "%S/ai-linux-os","run-due","--quiet"]
    need(len(entries)==1 and shlex.split(entries[0])==command, "QUIET_UNIT_ENTRY")


class Manager:
    def __init__(self, ident):
        uid, _, _, _, runtime, home = ident
        self.uid,self.home = uid,home
        self.stamp = None
        self.env = {"PATH":"/usr/bin:/bin","LANG":"C","HOME":str(home),
                    "XDG_RUNTIME_DIR":str(runtime),
                    "DBUS_SESSION_BUS_ADDRESS":"unix:path="+str(runtime/"bus")}

    def show(self, unit, *keys):
        return query(["/usr/bin/systemctl","--user","show","--all",unit],keys,self.env)

    def members(self, unit, interface, props):
        encoded = unit.replace("-","_2d").replace(".","_2e")
        raw = cmd(["/usr/bin/busctl","--user","get-property","org.freedesktop.systemd1",
            "/org/freedesktop/systemd1/unit/"+encoded,
            "org.freedesktop.systemd1."+interface,*props],self.env)
        rows = raw.splitlines()
        need(len(rows)==len(props) and all(re.fullmatch("[ti] [0-9]+",s) for s in rows),
             "TYPED_SYSTEMD_PROPERTIES")
        return tuple(int(s.split()[1]) for s in rows)

    def state_dir(self):
        text = cmd(["/usr/bin/systemctl","--user","show-environment"],self.env)
        for key, suffix in (("XDG_STATE_HOME",".local/state"),
                            ("XDG_DATA_HOME",".local/share")):
            selected=[line.split("=",1)[1] for line in text.splitlines()
                      if line.startswith(key+"=")]
            need(len(selected)<=1,"MANAGER_STATE_ENV")
            if selected:
                need(Path(selected[0]).resolve(strict=True)==self.home/suffix,"MANAGER_STATE_ENV")
        # A stale Persistent= stamp could cause immediate catch-up instead of
        # the intended fresh calendar activation.
        self.stamp=self.home/".local/share/systemd/timers"/("stamp-"+TIMER)
        need(not os.path.lexists(self.stamp),"FRESH_TIMER_STAMP")
        return self.home/".local/state/ai-linux-os"

    def package_shape(self):
        for u in (TIMER,SERVICE):
            x = self.show(u,"LoadState","FragmentPath","DropInPaths")
            p=x.pop("DropInPaths")
            d=UNITS/"service.d/10-timeout-abort.conf"
            need(x=={"LoadState":"loaded","FragmentPath":str(UNITS/u)} and
                 (not p or (u==SERVICE and p==str(d)==str(d.resolve()) and
                 sha256(read(d,owner=0,bound=600)).hexdigest()=="65ada61f9dc2af8c0cf87c3c71fe0eea50a664c07d451cb478238aed64f1cf41")),
                 "INSTALLED_UNIT_SHAPE")
        need(self.show(TIMER,"Unit")=={"Unit":SERVICE}
             and self.show(SERVICE,"TriggeredBy","Type","Restart")=={
                 "TriggeredBy":TIMER,"Type":"oneshot","Restart":"no"},
             "TIMER_OWNS_SERVICE")

    def turn_on(self):
        # Never invoke a start operation on the service.
        cmd(["/usr/bin/systemctl","--user","enable","--now",TIMER],self.env)

    def turn_off(self):
        try:
            cmd(["/usr/bin/systemctl","--user","disable","--now",TIMER],self.env)
        finally:
            cmd(["/usr/bin/systemctl","--user","stop",SERVICE],self.env)
        need(self.show(TIMER,"ActiveState","UnitFileState")==
             {"ActiveState":"inactive","UnitFileState":"disabled"}, "CLEAN_TIMER")
        need(self.show(SERVICE,"ActiveState")=={"ActiveState":"inactive"}, "CLEAN_SERVICE")
        if self.stamp is not None and os.path.lexists(self.stamp):
            s=self.stamp.lstat()
            need(stat.S_ISREG(s.st_mode) and s.st_uid==self.uid and s.st_nlink==1,
                 "CLEAN_TIMER_STAMP")
            cmd(["/usr/bin/systemctl","--user","clean","--what=state",TIMER],self.env)
            need(not os.path.lexists(self.stamp),"CLEAN_TIMER_STAMP")

    def trigger(self):
        return self.members(TIMER,"Timer",["LastTriggerUSecMonotonic"])[0]

    def invocation(self):
        first,end,code,status = self.members(SERVICE,"Service",
             ["ExecMainStartTimestampMonotonic","ExecMainExitTimestampMonotonic",
              "ExecMainCode","ExecMainStatus"])
        results=self.show(SERVICE,"Result","ConditionResult")
        return Invocation(first,end,code,status,results["Result"],results["ConditionResult"])

    def workbench_closed(self):
        # The quiet leaf can be present during a sample. No open/listen process may be.
        for p in Path("/proc").iterdir():
            if not p.name.isdigit():
                continue
            try:
                if p.stat().st_uid != self.uid:
                    continue
                args = (p/"cmdline").read_bytes().split(b"\0")
            except (ProcessLookupError,FileNotFoundError):
                continue
            workbench = (b"-m" in args and b"aios" in args) or (
                  b"/usr/bin/ai-linux-os" in args)
            need(not workbench or (b"run-due" in args and b"--quiet" in args),
                 "WORKBENCH_ACTIVE")


@dataclass(frozen=True)
class Invocation:
    start:int
    exit:int
    code:int
    status:int
    result:str
    condition:str


def wait_epoch(manager, threshold, previous=0, *, clock=time.monotonic,
               sleep=time.sleep, max_wait=MAX_WAIT):
    until=clock()+max_wait
    saw_edge=False
    while clock()<until:
        manager.workbench_closed()
        trigger=manager.trigger()
        if trigger>max(threshold,previous):
            saw_edge=True
            execution=manager.invocation()
            again=manager.trigger()
            if again==trigger and execution.start>=trigger and execution.exit>=execution.start:
                need(execution.start>0 and execution.code==1 and execution.status==0
                     and execution.result=="success" and execution.condition=="yes", "TIMED_UNIT_FAILED")
                need(not previous or trigger-previous>=40_000_000, "NOT_MINUTELY")
                return trigger
        sleep(0.5)
    raise Blocked("SERVICE_EXIT_MISSING" if saw_edge else "TIMER_EDGE_MISSING")


def state_guards(path,uid):
    s=path.lstat()
    need(path.resolve(strict=True)==path and stat.S_ISDIR(s.st_mode) and s.st_uid==uid
         and stat.S_IMODE(s.st_mode)==0o700 and not list(path.iterdir()),
         "FRESH_PRIVATE_STATE")


def read_counts(db):
    with closing(sqlite3.connect(db.as_uri()+"?mode=ro",uri=True)) as connection:
        need(connection.execute("PRAGMA integrity_check").fetchall()==[("ok",)] and
             connection.execute("PRAGMA foreign_key_check").fetchall()==[], "SQLITE_INTEGRITY")
        return tuple(connection.execute(query).fetchall() for query in (
            "SELECT id,title,at,tz,next_at FROM routine_schedule",
            "SELECT routine_id,scheduled_at,status FROM routine_run",
            "SELECT routine_id,title,scheduled_at,completed_at FROM routine_entry",
        ))


def utc_stamp(d):
    return d.isoformat(timespec="microseconds").replace("+00:00","Z")


def observe(manager,state,store,announce,*, clock=time.monotonic,sleep=time.sleep,
            utc_now=lambda:datetime.now(UTC), diagnostic=lambda phase: None):
    phase="TIMER_ADMISSION"
    def track(step):
        nonlocal phase
        phase=step
        diagnostic(step)
    track(phase)
    manager.package_shape()
    need(manager.show(TIMER,"ActiveState","UnitFileState")==
         {"ActiveState":"inactive","UnitFileState":"disabled"} and
         manager.show(SERVICE,"ActiveState")=={"ActiveState":"inactive"}
         and manager.trigger()==0 and manager.invocation().start==0,"OFF_BY_DEFAULT")
    manager.workbench_closed()
    announce("OFF_BY_DEFAULT")
    track("SEED")
    wall_ref,mono_ref=utc_now(),clock()
    def checked_clock():
        now=clock()
        need(abs((utc_now()-wall_ref).total_seconds()-(now-mono_ref)) <= 5,
             "REALTIME_STEPPED")
        return now
    due=(wall_ref-timedelta(minutes=5)).replace(second=0,microsecond=0)
    label=due.strftime("%H:%M")
    db=state/DB
    consent=state/CONSENT
    armed=False
    try:
        seeded=store(db).add(TITLE,label,tz="UTC",missed="latest",now=due)
        need(seeded["id"]==1, "SEED_UNIQUE")
        stamp,nextstamp=utc_stamp(due),utc_stamp(due+timedelta(days=1))
        need(read_counts(db)==([(1,TITLE,label,"UTC",stamp)],[],[]), "SEED_STATE")
        announce("SYNTHETIC_SEED_ONLY")
        track("CONSENT")
        with consent.open("xb") as f:
            armed=True
            os.fchmod(f.fileno(),0o600)
            f.write(b"disposable timer proof\n")
            f.flush()
            os.fsync(f.fileno())
        threshold=int(checked_clock()*1_000_000)
        track("ENABLE")
        manager.turn_on()
        track("FIRST_EPOCH")
        first=wait_epoch(manager,threshold,clock=checked_clock,sleep=sleep)
        checked_clock()
        track("FIRST_AUDIT")
        once=([(1,TITLE,label,"UTC",nextstamp)],[(1,stamp,"posted")],[(1,TITLE,stamp,None)])
        need(read_counts(db)==once,"FIRST_TIMER_POST")
        announce("TIMER_FIRST_POST")
        track("SECOND_EPOCH")
        wait_epoch(manager,threshold,first,clock=checked_clock,sleep=sleep)
        checked_clock()
        track("SECOND_AUDIT")
        need(read_counts(db)==once,"SECOND_TIMER_DUPLICATE")
        announce("TIMER_SECOND_UNIQUE")
    finally:
        failed_phase=phase
        track("CLEANUP")
        if armed:
            # Revoke before waiting on systemd, even if its bus is failing.
            try:
                consent.unlink()
            finally:
                manager.turn_off()
        # Never blanket-remove a home. If an unexpected entry exists, block
        # and let the host discard the entire private overlay.
        entries={p.name for p in state.iterdir()}
        need(entries <= {DB}, "CLEAN_SQLITE_STATE")
        if DB in entries:
            s=db.lstat()
            need(stat.S_ISREG(s.st_mode) and s.st_nlink==1 and s.st_uid==os.geteuid(),
                 "CLEAN_SQLITE_STATE")
            db.unlink()
        need(not list(state.iterdir()),"CLEAN_PRIVATE_STATE")
        track(failed_phase)
    announce("DISABLED_AND_CLEAN")


def main(args):
    need(sys.flags.isolated and sys.dont_write_bytecode and len(args)==5
         and args[0]=="--test-only", "EXPLICIT_TEST_ONLY")
    nonce,service_pin,timer_pin,routine_pin=args[1:]
    need(re.fullmatch("[a-f0-9]{32}",nonce) and all(re.fullmatch("[a-f0-9]{64}",x)
         for x in (service_pin,timer_pin,routine_pin)), "TEST_PINS")
    phase="LOGIN"
    def diagnostic(step):
        nonlocal phase
        phase=step
    try:
        ident=exact_login(nonce,diagnostic)
        uid,_,_,_,_,home=ident
        diagnostic("PINNED_UNITS")
        check_units(service_pin,timer_pin)
        source=APP/"aios/routines.py"
        need(sha256(read(source,owner=0)).hexdigest()==routine_pin, "PINNED_ROUTINE_STORE")
        sys.path.insert(0,str(APP))
        from aios import routines
        need(Path(routines.__file__).resolve()==source,"INSTALLED_ROUTINE_STORE")
        diagnostic("MANAGER_BIND")
        manager=Manager(ident)
        state=manager.state_dir()
        need(state.is_relative_to(home),"PRIVATE_HOME")
        state_guards(state,uid)
        def announce(stage):
            print("DUSK-TIMER:"+nonce+":"+stage,flush=True)
        announce("EXISTING_LOCAL_MANAGER")
        observe(manager,state,routines.RoutineStore,announce,diagnostic=diagnostic)
        diagnostic("FINAL_IDENTITY")
        need(exact_login(nonce)==ident and Path("/sys/fs/selinux/enforce").read_text().strip()=="1",
             "SAME_MANAGER_ENFORCING")
        manager.workbench_closed()
        announce("DONE")
    except (Exception, KeyboardInterrupt) as exc:
        emit_diagnostic(nonce,phase,exc)
        raise Blocked(quiet_reason(exc)) from None


if __name__=="__main__":
    try:
        main(sys.argv[1:])
    except Blocked as fail:
        token=fail.args[0] if fail.args in (("EXPLICIT_TEST_ONLY",),("TEST_PINS",)) else quiet_reason(fail)
        sys.exit("BLOCKED "+token)
    except Exception:
        sys.exit("BLOCKED PRIVATE_TIMER_FIXTURE")

#!/usr/bin/env python3
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC,datetime,timedelta
from hashlib import sha256
from pathlib import Path
import os,pwd,re,shlex,sqlite3,stat,subprocess,sys,time
from uuid import UUID

ACCOUNT="duskkiosk"
TIMER="dusk-routine.timer"
SERVICE="dusk-routine.service"
UNITS=Path("/usr/lib/systemd/user")
APP=Path("/usr/lib/ai-linux-os")
ENFORCE=Path("/sys/fs/selinux/enforce")
READY = Path("/run/dusk-routine-fixture/login-ready")
CONSENT="background-routines.enabled"
DB="routines.sqlite3"
TITLE="Synthetic Dusk timer verification"
MAX_WAIT=155
CTL=("/usr/bin/systemctl","--user")
DIAG_PHASES = frozenset("""
LOGIN USER_MANAGER NETWORK PINNED_UNITS MANAGER_BIND
TIMER_ADMISSION SEED CONSENT ENABLE ACT RELOAD START FWD REV FIRST_EPOCH
FIRST_AUDIT SECOND_EPOCH SECOND_AUDIT CLEANUP FINAL_IDENTITY
""".split())
DIAG_REASONS = frozenset("""
EXPLICIT_TEST_ONLY TEST_PINS UNSAFE_INPUT CHANGED_INPUT COMMAND_OUTPUT SYSTEMD_PROPERTIES DISPOSABLE_USER
VM_ENFORCING NONADMIN BOOT_ID LOGIN_MARKER EXISTING_LOCAL_LOGIN
EXISTING_USER_MANAGER USER_BUS LOOPBACK_ONLY DISPOSABLE_HOME PINNED_USER_UNIT
REQUIRED_CONSENT EXPECTED_SCHEDULER QUIET_UNIT_ENTRY TYPED_SYSTEMD_PROPERTIES MANAGER_STATE_ENV
FRESH_TIMER_STAMP INSTALLED_UNIT_SHAPE TIMER_OWNS_SERVICE CLEAN_TIMER CLEAN_SERVICE
CLEAN_TIMER_STOP CLEAN_DISABLE CLEAN_STOP CLEAN_STAMP CLEAN_STAMP_LEFT CLEAN_EXTRA CLEAN_REVOKE
TIMER_LINK_TARGET TIMER_LINK_TRIGGERED_BY TIMER_LINK_TYPE TIMER_LINK_RESTART
CLEAN_TIMER_STAMP WORKBENCH_ACTIVE TIMED_UNIT_FAILED NOT_MINUTELY FRESH_PRIVATE_STATE
SQLITE_INTEGRITY OFF_BY_DEFAULT REALTIME_STEPPED SEED_UNIQUE SEED_STATE
FIRST_TIMER_POST SECOND_TIMER_DUPLICATE CLEAN_SQLITE_STATE CLEAN_PRIVATE_STATE PINNED_ROUTINE_STORE
INSTALLED_ROUTINE_STORE PRIVATE_HOME SAME_MANAGER_ENFORCING TIMER_EDGE_MISSING SERVICE_EXIT_MISSING
QUERY_TIMEOUT QUERY_FAILED INPUT_UNAVAILABLE INTERRUPTED UNCLASSIFIED
SERVICE_CONDITION SERVICE_TIMEOUT SERVICE_ABNORMAL_EXIT SERVICE_EXIT_NONZERO SERVICE_RECEIPT_OTHER
""".split())


def quiet_reason(exc):
    if isinstance(exc,Blocked) and len(exc.args)==1:
        x=exc.args[0]
        if type(x) is str and x in DIAG_REASONS:
            return x
    for kind,label in ((subprocess.TimeoutExpired,"QUERY_TIMEOUT"),
            (subprocess.CalledProcessError,"QUERY_FAILED"),(KeyboardInterrupt,"INTERRUPTED"),
            ((OSError,KeyError,UnicodeError),"INPUT_UNAVAILABLE")):
        if isinstance(exc,kind): return label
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
    out=subprocess.run(
        arguments, timeout=10, check=True, env=env or {"PATH":"/usr/bin:/bin","LANG":"C"},
        stdout=subprocess.PIPE,stderr=subprocess.DEVNULL).stdout
    need(len(out)<32768,"COMMAND_OUTPUT")
    return out.decode().strip()


def pairs(raw, keys):
    rows = [line.split("=",1) for line in raw.splitlines()]
    need(len(rows)==len(keys) and all(len(row)==2 for row in rows), "SYSTEMD_PROPERTIES")
    result = dict(rows)
    need(set(result)==set(keys) and len(result)==len(rows), "SYSTEMD_PROPERTIES")
    return result


def query(args, keys, env=None):
    return pairs(cmd([*args, *("--property="+k for k in keys)],env),keys)


def loopback_only(raw):
    return [s.partition(":")[0].strip() for s in raw.splitlines()[2:] if ":" in s]==["lo"]


def exact_login(nonce, diagnostic=lambda phase: None):
    homes=("/home/duskkiosk","/var/home/duskkiosk")
    diagnostic("LOGIN")
    entry=pwd.getpwnam(ACCOUNT)
    uid=entry.pw_uid
    need(os.geteuid()==uid and 1000<=uid<60000 and entry.pw_dir in homes, "DISPOSABLE_USER")
    need(cmd(["/usr/bin/systemd-detect-virt","--vm"]) in ("kvm","qemu")
         and Path("/run/ostree-booted").is_file()
         and ENFORCE.read_text().strip()=="1", "VM_ENFORCING")
    cap=[x.split()[-1] for x in Path("/proc/self/status").read_text().splitlines()
           if x.startswith("CapEff:")]
    need(len(cap)==1 and int(cap[0],16)==0, "NONADMIN")
    boot=Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    parsed=UUID(boot)
    need(parsed.version==4 and str(parsed)==boot, "BOOT_ID")
    parent=READY.parent.lstat()
    need(stat.S_ISDIR(parent.st_mode) and parent.st_uid==0
         and parent.st_mode & 0o022 == 0 and READY.resolve(strict=True)==READY,
         "LOGIN_MARKER")
    marker=read(READY,owner=0,bound=256).decode("ascii")
    pattern=f"DUSK_ROUTINE_LOGIN_V1:{nonce}:{boot}:{uid}:([a-zA-Z0-9]{{1,24}})\\n"
    match=re.fullmatch(pattern,marker)
    need(match is not None, "LOGIN_MARKER")
    seat=match[1]
    keys=("Name","User","Active","Remote","Type","Class","Seat","Service")
    need(query(["/usr/bin/loginctl","show-session",seat],keys)==
         dict(zip(keys,(ACCOUNT,str(uid),"yes","no","wayland","user","seat0","plasmalogin-autologin"))),
         "EXISTING_LOCAL_LOGIN")
    diagnostic("USER_MANAGER")
    p=query(["/usr/bin/loginctl","show-user",str(uid)],("Linger","RuntimePath","Service"))
    rt=Path("/run/user")/str(uid)
    need(p=={"Linger":"no","RuntimePath":str(rt),"Service":f"user@{uid}.service"},
         "EXISTING_USER_MANAGER")
    s=rt.lstat()
    socket=(rt/"bus").lstat()
    need(stat.S_ISDIR(s.st_mode) and s.st_uid==uid and s.st_mode&0o077==0
         and stat.S_ISSOCK(socket.st_mode) and socket.st_uid==uid, "USER_BUS")
    p=query(["/usr/bin/systemctl","show",f"user@{uid}.service"],("MainPID","ActiveState"))
    need(p["ActiveState"]=="active" and p["MainPID"].isdigit() and int(p["MainPID"])>1,
         "EXISTING_USER_MANAGER")
    diagnostic("NETWORK")
    proc=Path("/proc")/p["MainPID"]
    need(proc.stat().st_uid==uid
         and loopback_only(Path("/proc/self/net/dev").read_text())
         and loopback_only((proc/"net/dev").read_text()), "LOOPBACK_ONLY")
    home=Path(entry.pw_dir).resolve(strict=True)
    need(str(home) in homes
         and home.lstat().st_uid==uid, "DISPOSABLE_HOME")
    return uid, boot, seat, p["MainPID"], rt, home


def check_units(service_pin,timer_pin):
    contents = {}
    for name,pin in ((SERVICE,service_pin),(TIMER,timer_pin)):
        raw = read(UNITS/name,owner=0)
        need(sha256(raw).hexdigest()==pin, "PINNED_USER_UNIT")
        lines=contents[name]=raw.decode().splitlines()
        need(lines.count("ConditionPathExists=%S/ai-linux-os/"+CONSENT)==1,"REQUIRED_CONSENT")
    need("OnCalendar=minutely" in contents[TIMER] and "Type=oneshot" in contents[SERVICE],
         "EXPECTED_SCHEDULER")
    entries = [row.split("=",1)[1] for row in contents[SERVICE] if row.startswith("ExecStart=")]
    command = ["/usr/bin/env","-i","/usr/bin/ai-linux-os","--state-dir",
               "%S/ai-linux-os","run-due","--quiet"]
    need(len(entries)==1 and shlex.split(entries[0])==command, "QUIET_UNIT_ENTRY")


class Manager:
    def __init__(self, ident):
        self.uid,_,_,_,runtime,home=ident
        self.home=home
        self.stamp=None
        self.env={
            "PATH":"/usr/bin:/bin","LANG":"C","HOME":str(home),"XDG_RUNTIME_DIR":str(runtime),
            "DBUS_SESSION_BUS_ADDRESS":"unix:path="+str(runtime/"bus")}

    def show(self, unit, *keys):
        return query([*CTL,"show","--all",unit],keys,self.env)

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
        text = cmd([*CTL,"show-environment"],self.env)
        for key, suffix in (("XDG_STATE_HOME",".local/state"),
                            ("XDG_DATA_HOME",".local/share")):
            selected=[line.split("=",1)[1] for line in text.splitlines()
                      if line.startswith(key+"=")]
            need(len(selected)<=1,"MANAGER_STATE_ENV")
            if selected:
                need(Path(selected[0]).resolve(strict=True)==self.home/suffix,"MANAGER_STATE_ENV")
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

    def check_link(self,*,pre,d=lambda s:None):
        keys=("Unit",) if pre else ("Unit","ActiveState","UnitFileState","SubState")
        d("FWD")
        timer=self.show(TIMER,*keys)
        if not pre:
            need((timer.pop("ActiveState"),timer.pop("UnitFileState"))==("active","enabled")
                 and timer.pop("SubState") in ("waiting","running"),"TIMED_UNIT_FAILED")
        need(timer.get("Unit")==SERVICE,"TIMER_LINK_TARGET")
        need(timer=={"Unit":SERVICE},"TIMER_OWNS_SERVICE")
        d("REV")
        service=self.show(SERVICE,"TriggeredBy","Type","Restart")
        link=service.get("TriggeredBy")
        need(link==TIMER or (pre and link==""),"TIMER_LINK_TRIGGERED_BY")
        need(service.get("Type")=="oneshot","TIMER_LINK_TYPE")
        need(service.get("Restart")=="no","TIMER_LINK_RESTART")
        need(len(service)==3,"TIMER_OWNS_SERVICE")

    def check_off(self,reason=None):
        need(self.show(TIMER,"ActiveState","UnitFileState")==
             {"ActiveState":"inactive","UnitFileState":"disabled"},reason or "CLEAN_TIMER")
        need(self.show(SERVICE,"ActiveState")=={"ActiveState":"inactive"},reason or "CLEAN_SERVICE")

    def turn_on(self,d):
        d("ACT")
        cmd([*CTL,"enable","--no-reload",TIMER],self.env)
        d("RELOAD")
        cmd([*CTL,"daemon-reload"],self.env)
        d("START")
        cmd([*CTL,"start",TIMER],self.env)

    def turn_off(self):
        def run(reason,*args):
            try:
                cmd([*CTL,*args],self.env)
            except subprocess.CalledProcessError:
                raise Blocked(reason) from None
        first=None
        for args in (("CLEAN_TIMER_STOP","stop",TIMER),("CLEAN_STOP","stop",SERVICE),
                     ("CLEAN_DISABLE","disable","--no-reload",TIMER),("CLEAN_DISABLE","daemon-reload")):
            try:
                run(*args)
            except (Exception,KeyboardInterrupt) as e:
                if first is None: first=e
        if first is not None:
            raise first
        self.check_off()
        if self.stamp is not None and os.path.lexists(self.stamp):
            s=self.stamp.lstat()
            need(stat.S_ISREG(s.st_mode) and s.st_uid==self.uid and s.st_nlink==1,
                 "CLEAN_TIMER_STAMP")
            run("CLEAN_STAMP","clean","--what=state",TIMER)
            need(not os.path.lexists(self.stamp),"CLEAN_STAMP_LEFT")

    def trigger(self):
        return self.members(TIMER,"Timer",["LastTriggerUSecMonotonic"])[0]

    def invocation(self):
        first,end,code,status = self.members(SERVICE,"Service",
             ["ExecMainStartTimestampMonotonic","ExecMainExitTimestampMonotonic",
              "ExecMainCode","ExecMainStatus"])
        results=self.show(SERVICE,"Result","ConditionResult")
        return Invocation(first,end,code,status,results["Result"],results["ConditionResult"])

    def workbench_closed(self):
        for p in Path("/proc").iterdir():
            if not p.name.isdigit(): continue
            try:
                if p.stat().st_uid!=self.uid: continue
                args=(p/"cmdline").read_bytes().split(b"\0")
            except (ProcessLookupError,FileNotFoundError):
                continue
            workbench = (b"-m" in args and b"aios" in args) or b"/usr/bin/ai-linux-os" in args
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
    edge=False
    while clock()<until:
        manager.workbench_closed()
        tick=manager.trigger()
        if tick>max(threshold,previous):
            edge=True
            e=manager.invocation()
            if manager.trigger()==tick and tick<=e.start<=e.exit:
                c,r=e.condition,e.result
                need(c!="no","SERVICE_CONDITION")
                need(c=="yes","SERVICE_RECEIPT_OTHER")
                need(r!="timeout","SERVICE_TIMEOUT")
                need(not (e.status>0 and (e.code,r) in ((2,"signal"),(3,"core-dump"))),"SERVICE_ABNORMAL_EXIT")
                need(not (e.code==1 and e.status!=0 and r=="exit-code"),"SERVICE_EXIT_NONZERO")
                need(e.start>0 and (e.code,e.status,r)==(1,0,"success"),"SERVICE_RECEIPT_OTHER")
                need(not previous or tick-previous>=40_000_000, "NOT_MINUTELY")
                return tick
        sleep(0.5)
    raise Blocked("SERVICE_EXIT_MISSING" if edge else "TIMER_EDGE_MISSING")


def state_guards(path,uid):
    s=path.lstat()
    need(path.resolve(strict=True)==path and stat.S_ISDIR(s.st_mode) and s.st_uid==uid
         and stat.S_IMODE(s.st_mode)==0o700 and not list(path.iterdir()),
         "FRESH_PRIVATE_STATE")


def read_counts(db):
    with closing(sqlite3.connect(db.as_uri()+"?mode=ro",uri=True)) as conn:
        need(conn.execute("PRAGMA integrity_check").fetchall()==[("ok",)] and
             conn.execute("PRAGMA foreign_key_check").fetchall()==[], "SQLITE_INTEGRITY")
        return tuple(conn.execute(query).fetchall() for query in (
            "SELECT id,title,at,tz,next_at FROM routine_schedule",
            "SELECT routine_id,scheduled_at,status FROM routine_run",
            "SELECT routine_id,title,scheduled_at,completed_at FROM routine_entry",
        ))


def utc_stamp(d):
    return d.isoformat(timespec="microseconds").replace("+00:00","Z")


def cleanup(manager,state,armed):
    db=state/DB
    if armed:
        revoked=False
        try:
            (state/CONSENT).unlink()
            revoked=True
        finally:
            try:
                manager.turn_off()
            finally:
                need(revoked,"CLEAN_REVOKE")
    entries={p.name for p in state.iterdir()}
    need(entries <= {DB}, "CLEAN_EXTRA")
    if DB in entries:
        s=db.lstat()
        need(stat.S_ISREG(s.st_mode) and s.st_nlink==1 and s.st_uid==os.geteuid(),
             "CLEAN_SQLITE_STATE")
        db.unlink()
    need(not list(state.iterdir()),"CLEAN_PRIVATE_STATE")


def observe(manager,state,store,announce,*, clock=time.monotonic,sleep=time.sleep,
            utc_now=lambda:datetime.now(UTC), diagnostic=lambda phase: None):
    track=diagnostic
    track("TIMER_ADMISSION")
    manager.package_shape()
    manager.check_link(pre=True)
    manager.check_off("OFF_BY_DEFAULT")
    need(manager.trigger()==0 and manager.invocation().start==0,"OFF_BY_DEFAULT")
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
        manager.turn_on(d=track)
        manager.check_link(pre=False,d=track)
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
    except BaseException as prior:
        try:
            cleanup(manager,state,armed)
        except BaseException as error:
            raise prior from error
        raise
    track("CLEANUP")
    cleanup(manager,state,armed)
    announce("DISABLED_AND_CLEAN")


def main(args):
    need(sys.flags.isolated and sys.dont_write_bytecode and len(args)==5
         and args[0]=="--test-only", "EXPLICIT_TEST_ONLY")
    nonce,service_pin,timer_pin,routine_pin=args[1:]
    need(re.fullmatch("[a-f0-9]{32}",nonce) and all(re.fullmatch("[a-f0-9]{64}",x)
         for x in (service_pin,timer_pin,routine_pin)), "TEST_PINS")
    phases=["LOGIN"]
    note=phases.append
    try:
        ident=exact_login(nonce,note)
        uid,_,_,_,_,home=ident
        note("PINNED_UNITS")
        check_units(service_pin,timer_pin)
        source=APP/"aios/routines.py"
        need(sha256(read(source,owner=0)).hexdigest()==routine_pin, "PINNED_ROUTINE_STORE")
        sys.path.insert(0,str(APP))
        from aios import routines
        need(Path(routines.__file__).resolve()==source,"INSTALLED_ROUTINE_STORE")
        note("MANAGER_BIND")
        manager=Manager(ident)
        state=manager.state_dir()
        need(state.is_relative_to(home),"PRIVATE_HOME")
        state_guards(state,uid)
        def announce(stage):
            print("DUSK-TIMER:"+nonce+":"+stage,flush=True)
        announce("EXISTING_LOCAL_MANAGER")
        observe(manager,state,routines.RoutineStore,announce,diagnostic=note)
        note("FINAL_IDENTITY")
        need(exact_login(nonce)==ident and ENFORCE.read_text().strip()=="1","SAME_MANAGER_ENFORCING")
        manager.workbench_closed()
        announce("DONE")
    except (Exception, KeyboardInterrupt) as exc:
        emit_diagnostic(nonce,phases[-1],exc)
        raise Blocked(quiet_reason(exc)) from None


if __name__=="__main__":
    try:
        main(sys.argv[1:])
    except Blocked as fail:
        sys.exit("BLOCKED "+quiet_reason(fail))
    except Exception:
        sys.exit("BLOCKED PRIVATE_TIMER_FIXTURE")

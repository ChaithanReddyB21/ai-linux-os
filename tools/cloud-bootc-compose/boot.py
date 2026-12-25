#!/usr/bin/env python3
"""Two offline UEFI boots of a trusted Dusk build. This is not an installer.

Only the temporary overlay and a private copy of OVMF variables are writable.
The fixed non-admin probe is supplied by systemd's test-VM credential interface;
no account, credential secret, login, system unit or agent is baked into the disk.
"""
import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import struct
import subprocess
import sys
import tempfile
import time

OVMF = Path("/usr/share/OVMF")
# No guest shell, host mounts, network, direct kernel or keyboard shortcuts.
# No assertions: even an optimized interpreter must enforce every check.
PROBE_HEAD = r'''
import hashlib, json, os, pathlib, platform, subprocess, time, uuid
P = pathlib.Path
nonce, phase = "NONCE_HERE", PHASE_HERE

def emit(token):
    print("DUSK:" + nonce + ":" + str(phase) + ":" + token, flush=True)

def need(check, stage):
    if not check:
        emit("FAIL_" + stage)
        raise SystemExit(1)
    emit(stage)

def enforcing():
    return (P("/sys/fs/selinux/enforce").read_text().strip() == "1"
            and subprocess.check_output(["/usr/sbin/getenforce"], timeout=20).strip() == b"Enforcing")

def digest(path):
    return hashlib.sha256(P(path).read_bytes()).hexdigest()

def root_disk(path):
    # On ostree/composefs, / can itself be a read-only composed view.
    # Verify the ext4 backing sysroot and writable persistent state instead.
    dev = os.stat(path).st_dev
    name = str(os.major(dev)) + ":" + str(os.minor(dev))
    disk = (P("/sys/dev/block") / name).resolve(strict=True)
    if disk.parent.name != "vda" or not (disk / "partition").is_file():
        return False
    fs = subprocess.check_output(["/usr/bin/findmnt", "-nro", "FSTYPE", "-T", path], timeout=20)
    return fs.strip() == b"ext4"

def active(unit):
    return subprocess.run(["/usr/bin/systemctl", "is-active", "--quiet", unit],
                          timeout=15).returncode == 0

print("", flush=True)
emit("START")
need(os.geteuid() != 0 and not any(int(l.split()[1], 16) for l in
     P("/proc/self/status").read_text().splitlines() if l.startswith("CapEff:")), "NONADMIN")
need(P("/sys/firmware/efi").is_dir(), "UEFI")
need(platform.freedesktop_os_release()["ID"] == "fedora" and
     P("/run/ostree-booted").exists(), "FEDORA_OSTREE")
need(enforcing(), "ENFORCING")
state = P(os.environ["STATE_DIRECTORY"])
need(root_disk("/sysroot") and root_disk(str(state)), "INSTALLED_EXT4")
manifest = P("/usr/lib/ai-linux-os/BUILD-INFO.json")
need(digest(manifest).startswith("5dc9b5ccfd15a0417513e45c1edacb19f49e73a11345caab760cd40b7635cc5e"), "PINNED_BUILD")
assets = json.loads(manifest.read_bytes())["sources"]
paths = {
    "ai-linux-os": "/usr/bin/ai-linux-os",
    "ai-linux-os.desktop": "/usr/share/applications/ai-linux-os.desktop",
    "desktop/plasma/ai-linux-os-agent-desk.desktop": "/usr/share/applications/ai-linux-os-agent-desk.desktop",
    "desktop/plasma/ai-linux-os-add-today.desktop": "/usr/share/applications/ai-linux-os-add-today.desktop",
    "desktop/plasma/ai-linux-os-add-today.py": "/usr/libexec/ai-linux-os-add-today.py",
    "desktop/plasma/layout.js": "/usr/share/ai-linux-os/dusk/layout.js",
    "desktop/plasma/Dusk.png": "/usr/share/ai-linux-os/dusk/Dusk.png",
    "desktop/systemd/dusk-routine.service": "/usr/lib/systemd/user/dusk-routine.service",
    "desktop/systemd/dusk-routine.timer": "/usr/lib/systemd/user/dusk-routine.timer",
}
for item in ("metadata.json","plasmarc","colors","widgets/panel-background.svg",
             "translucent/widgets/panel-background.svg","solid/widgets/panel-background.svg",
             "opaque/widgets/panel-background.svg"):
    paths["desktop/plasma/dusk-glass/"+item]="/usr/share/plasma/desktoptheme/dusk-glass/"+item
for x in ("colors","plasmarc","metadata.json","widgets/tasks.svg","translucent/widgets/panel-background.svg"):
    paths["desktop/plasma/dusk-horizon/"+x]="/usr/share/plasma/desktoptheme/dusk-horizon/"+x
for k in assets:
    if k.startswith("payload/"):
        paths[k] = "/usr/lib/ai-linux-os/" + k.removeprefix("payload/")
need(set(paths) == set(assets) - {"Containerfile"} and
     all(digest(p) == assets[n] for n,p in paths.items()), "DUSK_INTEGRITY")
for p in ("/usr/bin/ai-linux-os", "/usr/share/ai-linux-os/dusk/Dusk.png"):
    label = os.getxattr(p, "security.selinux").rstrip(b"\0").split(b":")
    if len(label) < 3 or label[2] in (b"", b"unlabeled_t"):
        raise SystemExit(1)
emit("APP_LABELS")
help_text = subprocess.check_output(["/usr/bin/ai-linux-os", "--help"], timeout=60)
need(b"--open-agent-desk" in help_text.split(), "WORKBENCH_CLI")
'''
# Do not inject the app probe into the known-good first boot.
WORKBENCH_PROBE = r'''"""Private Workbench test for the offline installed-Dusk VM probe only."""
import contextlib
import hashlib
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import re
import selectors
import signal
import stat
import subprocess
import tempfile


def require(value):
    if not value:
        raise ValueError("fixture check failed")


def check(state):
    """Call only inside the DynamicUser boot fixture after disk/manifest checks."""
    require(os.geteuid() != 0)
    require(not any(int(s.split()[1], 16) for s in Path("/proc/self/status").read_text().splitlines()
                    if s.startswith("CapEff:")))
    mode = state.stat()
    require(stat.S_ISDIR(mode.st_mode) and mode.st_uid == os.geteuid()
            and stat.S_IMODE(mode.st_mode) == 0o700)
    manifest = Path("/usr/lib/ai-linux-os/BUILD-INFO.json").read_bytes()
    require(hashlib.sha256(manifest).hexdigest() ==
            "5dc9b5ccfd15a0417513e45c1edacb19f49e73a11345caab760cd40b7635cc5e")
    digests = json.loads(manifest)["sources"]
    launcher = Path("/usr/bin/ai-linux-os")
    require(hashlib.sha256(launcher.read_bytes()).hexdigest() == digests["ai-linux-os"])
    with tempfile.TemporaryDirectory(dir=state, prefix="wb-") as tmp:
        home = Path(tmp)
        env = {"PATH": "/usr/bin:/bin", "HOME": tmp, "XDG_STATE_HOME": tmp,
               "TMPDIR": tmp, "LANG": "C.UTF-8", "TZ": "UTC"}
        args = [str(launcher), "--state-dir", str(home / "state"), "--port", "0"]

        @contextlib.contextmanager
        def session():
            with subprocess.Popen(args, cwd=home, env=env, stdin=subprocess.DEVNULL,
                                  stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                  start_new_session=True) as p:
                try:
                    with selectors.DefaultSelector() as sel:
                        sel.register(p.stdout, selectors.EVENT_READ)
                        require(sel.select(timeout=65))
                    match = re.fullmatch(rb"http://127\.0\.0\.1:([1-9][0-9]{3,4})/\n",
                                         os.read(p.stdout.fileno(), 128))
                    require(match and 1024 <= int(match[1]) <= 65535)
                    port = int(match[1])

                    def request(path, body=None, token=None, code=200):
                        require(p.poll() is None)
                        conn = HTTPConnection("127.0.0.1", port, timeout=12)
                        try:
                            headers = {"Origin": f"http://127.0.0.1:{port}",
                                       "Content-Type": "application/json"}
                            if token is not None:
                                headers["X-AIOS-CSRF"] = token
                            if body is None:
                                conn.request("GET", path)
                            else:
                                conn.request("POST", path, json.dumps(body), headers)
                            r = conn.getresponse()
                            data = r.read(524289)
                            require(r.status == code and r.getheader("Cache-Control") == "no-store")
                            require(0 < len(data) <= 524288
                                    and str(len(data)) == r.getheader("Content-Length"))
                            if path.startswith("/api/"):
                                require(r.getheader("Content-Type") == "application/json")
                                return json.loads(data)
                            return data
                        finally:
                            conn.close()

                    yield request
                    require(p.poll() is None)
                finally:
                    if p.poll() is None:
                        p.send_signal(signal.SIGINT)
                        try:
                            p.wait(timeout=15)
                        except subprocess.TimeoutExpired:
                            p.kill()
                            p.wait()
            require(p.returncode == 0)

        def snapshot(http):
            status = http("/api/status")
            require(status["routines_available"] is True and status["usage"]["api_enabled"] is False
                    and status["usage"]["spent_tokens"] == 0 and status["agent"]["available"] is False)
            require(re.fullmatch(r"[A-Za-z0-9_-]{43}", status["command_token"]))
            return status

        title = "Dusk offline routine check"
        with session() as http:
            for name in ("index.html", "app.js", "styles.css", "mark.svg"):
                data = http("/" if name == "index.html" else "/" + name)
                require(hashlib.sha256(data).hexdigest() == digests["payload/ui/" + name])
            s = snapshot(http)
            require(s["today"] == [] and s["routines"] == [])
            command = {"command": "add-routine", "title": title, "at": "08:30",
                       "tz": "Asia/Kolkata", "days": [0, 2, 4]}
            http("/api/command", command, code=403)
            require(snapshot(http)["routines"] == [])
            token = s["command_token"]
            new = http("/api/command", command, token)
            item = new["result"]
            require(new["ok"] is True and item["title"] == title and item["paused"] is False
                    and type(item["id"]) is int and item["id"] > 0)
        with session() as http:
            restarted = snapshot(http)
            require(restarted["command_token"] != token)
            require(len(restarted["routines"]) == 1)
            saved = restarted["routines"][0]
            require(saved["title"] == title and saved["id"] == item["id"]
                    and saved["at"] == "08:30" and saved["tz"] == "Asia/Kolkata"
                    and saved["days"] == [0, 2, 4] and saved["paused"] is False)
            pause = {"command": "pause-routine", "id": item["id"]}
            http("/api/command", pause, token, code=403)
            require(snapshot(http)["routines"][0]["paused"] is False)
            result = http("/api/command", pause, restarted["command_token"])
            require(result["ok"] is True and snapshot(http)["routines"][0]["paused"] is True)
    return True


def installed_workbench(state):
    try:
        return check(state)
    except Exception:
        return False

if phase == 2:
    need(installed_workbench(state), "WORKBENCH_OFFLINE")

'''
# Run the installed Trial in a fresh, offline interpreter, not in the host.
# A separate RuntimeDirectory avoids traversing DynamicUser's StateDirectory
# symlink or weakening Trial's no-follow checks on any path component.
TRIAL_CASE = r'''"""Run unprivileged on the installed, disposable VM; stdout is fixed labels only."""
import os, secrets, subprocess, sys, tempfile
from pathlib import Path

PAYLOAD = "/usr/lib/ai-linux-os"
# No shell, file paths, secrets or receipt contents are relayed to the runner.
RECHECK = """
import sys
sys.path.insert(0,sys.argv[1])
from aios.trial_receipts import verify_receipt
report=verify_receipt(sys.argv[2],sys.argv[3],approved_output_root=sys.argv[4],key=sys.stdin.buffer.read(32))
sys.exit(0 if report==dict(task_id=sys.argv[2],state=sys.argv[5],file_count=2) else 1)
"""

def check(ok):
    if not ok:
        raise RuntimeError

def verify():
    check(os.geteuid() != 0)
    sys.path.insert(0,PAYLOAD)
    from aios.trial import Trial, TrialError
    from aios.trial_receipts import stage_receipt
    from aios.usage import UsageLedger, BudgetError
    with tempfile.TemporaryDirectory(dir=Path.cwd()) as tmp:
        root=Path(tmp)
        src, out, store=(root/name for name in ("in","out","store"))
        for folder in (src,out,store):
            folder.mkdir(mode=0o700)
        db=root/"usage.sqlite3"
        ledger=UsageLedger(db)
        initial=ledger.summary()
        check(initial["api_enabled"] is False and initial["spent_tokens"]==initial["held_tokens"]==initial["spent_micros"]==initial["held_micros"]==0)
        try:
            ledger.reserve("offline",input_tokens=1,max_output_tokens=1,input_micros_per_million=1,output_micros_per_million=1)
        except BudgetError:
            pass
        else:
            raise RuntimeError
        for name in ("alpha","beta","excluded"):
            (src/name).write_bytes(b"local")
        live=Trial(src,out,["alpha","beta"])
        ident=live.task_id
        target=out/ident
        check(live.preview()["total_bytes"]==10 and not target.exists())
        try:
            live.apply()
        except TrialError:
            pass
        else:
            raise RuntimeError
        check(not target.exists())
        live.apply(approved=True)
        check({p.name for p in target.iterdir()}=={"alpha","beta"})
        key=secrets.token_bytes(32)
        record=stage_receipt(live, store, approved_output_root=out,key=key)
        check(record==dict(state="recorded",task_id=ident,file_count=2))
        for state in ("verified","conflict"):
            if state=="conflict":
                (target/"alpha").write_bytes(b"edits")
            subprocess.run([sys.executable, "-I","-B","-c",RECHECK,PAYLOAD,ident,str(store),str(out),state],
                           input=key,env={},stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                           timeout=45,check=True)
        undone=live.undo(approved=True)
        check(undone["removed"]==["beta"] and undone["conflicts"]==["alpha"])
        check((target/"alpha").read_bytes()==b"edits" and not (target/"beta").exists())
        check(all((src/n).read_bytes()==b"local" for n in ("alpha","beta","excluded")))
        check(initial==ledger.summary() and ledger.pending()==[] and not db.exists())
if __name__ == "__main__":
    try:
        verify()
    except Exception:
        sys.exit("FAIL LOCAL_TRIAL_RECEIPTS")
    print("PASS LOCAL_TRIAL_RECEIPTS CONFLICT_PRESERVED API_OFF")
'''
TRIAL_PROBE = "TRIAL_CASE = " + repr(TRIAL_CASE) + "\n" + r'''
def installed_trial():
    try:
        require(os.geteuid() != 0)
        runtime = Path("/run") / ("dusk-trial-" + nonce)
        require(os.environ["RUNTIME_DIRECTORY"] == str(runtime))
        require(runtime.resolve(strict=True) == runtime)
        info = runtime.lstat()
        require(stat.S_ISDIR(info.st_mode) and info.st_uid == os.geteuid()
                and stat.S_IMODE(info.st_mode) == 0o700)
        with tempfile.TemporaryDirectory(dir=runtime, prefix="case-") as tmp:
            env = {"PATH": "/usr/bin:/bin", "HOME": tmp, "XDG_STATE_HOME": tmp,
                   "TMPDIR": tmp, "LANG": "C.UTF-8", "TZ": "UTC"}
            result = subprocess.run(
                ["/usr/bin/python3", "-I", "-B", "-"], input=TRIAL_CASE.encode(),
                cwd=tmp, env=env, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                timeout=150)
            return (result.returncode == 0 and result.stdout ==
                    b"PASS LOCAL_TRIAL_RECEIPTS CONFLICT_PRESERVED API_OFF\n")
    except Exception:
        return False

if phase == 2:
    need(installed_trial(), "TRIAL_OFFLINE")

'''
TODAY_CASE = r'''"""Regular-user Workbench check. Run with no arguments on a disposable offline Dusk VM."""
import contextlib
import datetime as dt
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import select
import signal
import subprocess
import sys
import tempfile

BUILD = '5dc9b5ccfd15a0417513e45c1edacb19f49e73a11345caab760cd40b7635cc5e'
stage = "PRECHECK"


def check(condition):
    if not condition:
        raise RuntimeError


@contextlib.contextmanager
def workbench(cmd, package, home):
    global stage
    stage = "LAUNCH"
    env = dict(PATH='/usr/bin:/bin', HOME=str(home), XDG_STATE_HOME=str(home/'xdg'), LANG='C.UTF-8')
    with subprocess.Popen([*cmd,'--state-dir',str(home/'state'),'--port','0'], cwd=package, env=env,
                          stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as process:
        try:
            check(select.select([process.stdout],[],[],45)[0])
            match = re.fullmatch(rb'http://127\.0\.0\.1:([1-9][0-9]{3,4})/\n', process.stdout.readline(64))
            check(match and process.poll() is None)
            port = int(match[1])
            check(1024 <= port <= 65535)
            def request(body=None, token='', expected=200):
                check(process.poll() is None)
                c = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
                try:
                    if body is None:
                        c.request("GET", "/api/status")
                    else:
                        headers = {"Content-Type":"application/json","Origin":"http://127.0.0.1:"+str(port),
                                   "X-AIOS-CSRF":token}
                        c.request("POST","/api/command", json.dumps(body), headers)
                    reply = c.getresponse()
                    check(reply.status == expected and reply.getheader('Cache-Control') == 'no-store')
                    check(reply.getheader('Content-Type')=='application/json')
                    raw = reply.read(32769)
                    check(len(raw)<=32768)
                    data = json.loads(raw)
                    if body is not None:
                        if expected != 200:
                            check('error' in data)
                            return
                        check(data['ok'] is True)
                        return data['result']
                    check(data['routines_available'] is True)
                    usage = data['usage']
                    check(usage['available'] is True and usage['api_enabled'] is False)
                    check(all(type(usage[k]) is int and usage[k]==0 for k in ('spent_tokens','spent_micros','held_tokens',
                              'settled_calls','reserved_calls','reported_calls','unknown_calls')))
                    check(re.fullmatch(r'[A-Za-z0-9_-]{43}', data['command_token']))
                    return data
                finally:
                    c.close()
            yield request
        finally:
            if process.poll() is None:
                process.send_signal(signal.SIGINT)
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=10)
        check(process.returncode==0)


def run():
    global stage
    check(os.geteuid()!=0)
    os.umask(0o077)
    if len(sys.argv)==1:
        package=Path('/usr/lib/ai-linux-os')
        cmd=['/usr/bin/ai-linux-os']
    else:
        check(sys.argv[1:]==['--local-stage'])
        package=Path(__file__).resolve().parent/'staged/payload'
        cmd=[sys.executable,'-B','-Es','-m','aios']
    build=(package/'BUILD-INFO.json').read_bytes()
    check(hashlib.sha256(build).hexdigest()==BUILD)
    sources=json.loads(build)['sources']
    for name,digest in sources.items():
        if name.startswith("payload/"):
            check(hashlib.sha256((package/name[8:]).read_bytes()).hexdigest()==digest)
    if len(sys.argv)==1:
        check(hashlib.sha256(Path(cmd[0]).read_bytes()).hexdigest()==sources['ai-linux-os'])
    # DynamicUser plus ProtectSystem=strict can leave /tmp read-only.
    # Use the service's private StateDirectory, never a real user's Workbench home.
    base = os.environ.get("STATE_DIRECTORY")
    if base:
        check(Path(base).is_absolute() and Path(base).stat().st_uid == os.geteuid())
    with tempfile.TemporaryDirectory(dir=base) as tmp:
        home=Path(tmp)
        with workbench(cmd,package,home) as api:
            stage="EMPTY"
            start=api()
            check(not start['today'] and not start['routines'])
            token=start["command_token"]
            task={"command":"add-today","title":"Dusk synthetic checklist"}
            stage="CSRF"
            api(task,'incorrect',403)
            check(not api()['today'])
            stage="TODAY"
            todo=api(task,token)
            check(todo["title"]==task["title"] and todo['done'] is False)
            check(api()['today']==[todo])
            complete={"command":"complete-today","id":todo['id']}
            done=api(complete,token)
            check(done["done"] is True and done['completed_at'] and api(complete,token)==done)
            check(api()["today"]==[done])
            reopened=api(dict(complete,done=False),token)
            check(reopened==todo)
            stage="ROUTINE"
            at=(dt.datetime.now(dt.UTC)+dt.timedelta(hours=6)).strftime("%H:%M")
            routine=api(dict(command="add-routine",title="Dusk synthetic routine",at=at,tz="UTC"),token)
            check(routine['at']==at and routine['tz']=="UTC" and routine['paused'] is False)
            skip=dict(command="skip-routine",id=routine['id'],expected_next_at=routine["next_at"])
            new=api(skip,token)
            check(dt.datetime.fromisoformat(new['next_at'])-dt.datetime.fromisoformat(routine['next_at'])==dt.timedelta(days=1))
            api(skip,token,409)
            check(api()["routines"]==[new])
            paused=api(dict(command="pause-routine",id=routine['id']),token)
            check(paused==dict(new,paused=True))
            check(api()['routines']==[paused])
        with workbench(cmd,package,home) as api:
            stage="RESTART"
            restored=api()
            check(restored["today"]==[todo] and restored["routines"]==[paused])
            check(token!=restored['command_token'])
            api(task,token,403)
            check(api()['today']==[todo])
            check(api(dict(command="resume-routine",id=routine['id']),restored['command_token'])==new)
            check(api()['routines']==[new])
        stage="NO_USAGE"
        check(not (home/'state/usage.sqlite3').exists())
    print('PASS '+('INSTALLED' if len(sys.argv)==1 else 'STAGED')+' TODAY ROUTINE RESTART STALE_SKIP_REJECTED API_OFF')


if __name__=='__main__':
    try:
        run()
    except Exception:
        sys.exit("FAIL WORKBENCH_"+stage)
'''
TODAY_PROBE = "TODAY_CASE = " + repr(TODAY_CASE) + "\n" + r'''
def installed_today():
    try:
        require(os.geteuid() != 0)
        runtime = Path("/run") / ("dusk-trial-" + nonce)
        require(os.environ["RUNTIME_DIRECTORY"] == str(runtime))
        require(runtime.resolve(strict=True) == runtime)
        info = runtime.lstat()
        require(stat.S_ISDIR(info.st_mode) and info.st_uid == os.geteuid()
                and stat.S_IMODE(info.st_mode) == 0o700)
        with tempfile.TemporaryDirectory(dir=runtime, prefix="today-") as tmp:
            env = {"PATH": "/usr/bin:/bin", "HOME": tmp, "XDG_STATE_HOME": tmp,
                   "STATE_DIRECTORY": tmp, "TMPDIR": tmp, "LANG": "C.UTF-8", "TZ": "UTC"}
            result = subprocess.run(
                ["/usr/bin/python3", "-I", "-B", "-"], input=TODAY_CASE.encode(),
                cwd=tmp, env=env, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                timeout=180)
            return (result.returncode == 0 and result.stdout ==
                    b"PASS INSTALLED TODAY ROUTINE RESTART STALE_SKIP_REJECTED API_OFF\n")
    except Exception:
        return False

if phase == 2:
    need(installed_today(), "TODAY_OFFLINE")

'''
PROBE_TAIL = r'''boot = str(uuid.UUID(P("/proc/sys/kernel/random/boot_id").read_text().strip()))
marker = state / "proof"
if phase == 1:
    with marker.open("x") as f:
        f.write(nonce + ":" + boot)
        f.flush()
        os.fsync(f.fileno())
    d = os.open(state, os.O_DIRECTORY)
    os.fsync(d)
    os.close(d)
    emit("WROTE_MARKER")
else:
    old_nonce, old_boot = marker.read_text().split(":")
    need(old_nonce == nonce and str(uuid.UUID(old_boot)) != boot, "RESTORED_MARKER")
    emit("PRIOR:" + old_boot)
emit("BOOT:" + boot)
# A running display manager is not a logged-in user or proof of visible Plasma.
until = time.monotonic() + 75
while time.monotonic() < until:
    if active("graphical.target") and active("display-manager.service"):
        emit("DISPLAY_MANAGER_ACTIVE")
        break
    time.sleep(3)
else:
    emit("DISPLAY_MANAGER_UNCONFIRMED")
need(enforcing(), "STILL_ENFORCING")
emit("DONE")
'''

class Failure(Exception):
    pass


def need(ok, msg):
    if not ok:
        raise Failure(msg)


def probe_unit(nonce, phase):
    need(re.fullmatch("[0-9a-f]{32}", nonce) and phase in (1, 2), "invalid challenge")
    runtime = ("RuntimeDirectory=dusk-trial-" + nonce + "\nRuntimeDirectoryMode=0700\n"
               if phase == 2 else "")
    probe = PROBE_HEAD + (WORKBENCH_PROBE + TRIAL_PROBE + TODAY_PROBE if phase == 2 else "") + PROBE_TAIL
    script = probe.replace("NONCE_HERE", nonce).replace("PHASE_HERE", str(phase))
    return """[Unit]
Description=Dusk ephemeral installed disk probe
ConditionPathExists=!/etc/initrd-release
After=local-fs.target
SuccessAction=poweroff
FailureAction=poweroff
[Service]
Type=exec
DynamicUser=yes
User=dusk-check
StateDirectory=dusk-check-%s
StateDirectoryMode=0700
%sProtectSystem=strict
ProtectHome=yes
PrivateNetwork=yes
CapabilityBoundingSet=
NoNewPrivileges=yes
StandardInput=data
StandardInputData=%s
StandardOutput=tty
TTYPath=/dev/ttyS1
StandardError=journal
ExecStart=/usr/bin/python3 -I -B -
""" % (nonce, runtime, base64.b64encode(script.encode()).decode())


def credential(name, value):
    payload = base64.b64encode(value.encode()).decode()
    return ["-smbios", "type=11,value=io.systemd.credential.binary:" + name + "=" + payload]


def vm_args(accel, nonce, phase):
    need(accel in ("kvm", "tcg"), "unknown accelerator")
    return [
        "qemu-system-x86_64", "-no-user-config", "-nodefaults",
        "-machine", "q35", "-accel", accel, "-cpu", "host" if accel == "kvm" else "max",
        "-smp", "2", "-m", "4096", "-display", "none", "-device", "virtio-vga",
        "-nic", "none", "-serial", "null", "-serial", "file:serial",
        "-S", "-qmp", "stdio", "-no-reboot",
        "-drive", "if=pflash,unit=0,format=raw,readonly=on,file=code.fd",
        "-drive", "if=pflash,unit=1,format=raw,file=vars.fd",
        "-drive", "if=none,format=qcow2,file=overlay.qcow2,id=disk",
        "-device", "virtio-blk-pci,drive=disk,bootindex=1",
        *credential("systemd.extra-unit.dusk-check.service", probe_unit(nonce, phase)),
        *credential("systemd.unit-dropin.multi-user.target", "[Unit]\nWants=dusk-check.service\n"),
    ]


def validate_markers(serial, nonce, phase, prior):
    prefix = "DUSK:" + nonce + ":" + str(phase) + ":"
    toks = [s[len(prefix):] for s in serial.splitlines() if s.startswith(prefix)]
    # Fixed non-private values only; never echo arbitrary guest or monitor text.
    expected = ["START", "NONADMIN", "UEFI", "FEDORA_OSTREE", "ENFORCING",
                "INSTALLED_EXT4", "PINNED_BUILD", "DUSK_INTEGRITY", "APP_LABELS", "WORKBENCH_CLI"]
    expected += (["WROTE_MARKER"] if phase == 1 else
                 ["WORKBENCH_OFFLINE", "TRIAL_OFFLINE", "TODAY_OFFLINE", "RESTORED_MARKER", "PRIOR:" + prior])
    for i, item in enumerate(expected):
        need(i < len(toks) and toks[i] == item, "no verified " + item.split(":")[0])
    tail = toks[len(expected):]
    need(len(tail) == 4 and re.fullmatch(
        r"BOOT:[a-f0-9]{8}-[a-f0-9]{4}-4[a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}", tail[0]),
        "missing or malformed boot evidence")
    boot_id = tail[0][5:]
    need(boot_id != prior, "not a new boot")
    need(tail[1] in ("DISPLAY_MANAGER_ACTIVE", "DISPLAY_MANAGER_UNCONFIRMED")
         and tail[2:] == ["STILL_ENFORCING", "DONE"], "incomplete boot evidence")
    return boot_id, tail[1]


def validate_shutdown(log, rc, errors=b""):
    need(not errors.strip(), "QEMU emitted host diagnostics; review required")
    events = [json.loads(line) for line in log.splitlines() if line.strip()]
    need(rc == 0 and events and "QMP" in events[0], "QEMU exit or greeting invalid")
    need(not any("error" in m or m.get("event") in ("GUEST_PANICKED", "WATCHDOG",
                                                   "BLOCK_IO_ERROR", "BLOCK_IMAGE_CORRUPTED")
                 for m in events), "QMP failure")
    stops = [m["data"] for m in events if m.get("event") == "SHUTDOWN"]
    need(len(stops) == 1 and stops[0].get("guest") is True
         and stops[0].get("reason") == "guest-shutdown", "no guest-initiated poweroff")


def prestart_diagnostic(work, serial):
    """Classify an expired boot, not success. Never return guest-supplied text."""
    # A partial final QMP line is possible: the VM is still running. Treat
    # malformed or oversized evidence conservatively, not as a quiet guest.
    try:
        with (work / "monitor").open("rb") as f:
            raw = f.read(262145)
        if len(raw) > 262144:
            return "MONITOR_LIMIT"
        messages = [json.loads(line) for line in raw.splitlines() if line.strip()]
        if not messages or not all(isinstance(m, dict) for m in messages):
            return "MONITOR_UNKNOWN"
        if any(m.get("event") in ("BLOCK_IO_ERROR", "BLOCK_IMAGE_CORRUPTED")
               for m in messages):
            return "DISK_EVENT"
        if any(m.get("event") in ("GUEST_PANICKED", "WATCHDOG") for m in messages):
            return "GUEST_EVENT"
        if any("error" in m for m in messages):
            return "MONITOR_ERROR"
        if "QMP" not in messages[0]:
            return "MONITOR_UNKNOWN"
        if (work / "errors").stat().st_size:
            return "HOST_DIAGNOSTIC"
        state = "NO_RESUME"
        for message in messages:
            event = message.get("event")
            if event == "RESUME":
                state = "RESUMED"
            elif event in ("STOP", "SUSPEND", "SHUTDOWN"):
                state = "STOPPED"
        if state == "RESUMED":
            return "RESUMED_SERIAL_DATA" if serial else "RESUMED_SERIAL_EMPTY"
        return state
    except (OSError, ValueError, RecursionError):
        return "MONITOR_UNKNOWN"


def expired_boot(work, serial, nonce, phase, prior):
    try:
        validate_markers(serial, nonce, phase, prior)
    except Failure as exc:
        if str(exc) != "no verified START":
            raise
        raise Failure("no verified START: " + prestart_diagnostic(work, serial)) from None
    raise Failure("guest poweroff timeout after probe completion")


def start(work, accel, nonce, phase, prior, *, diagnostic=None):
    if diagnostic is not None:
        need(phase == 1 and prior == "", "diagnostic allowed only on the first cold boot")
    serial = work / "serial"
    serial.write_bytes(b"")
    before = time.monotonic()
    print(f"BOOT {phase}: starting UEFI {accel}", flush=True)
    with (work / "monitor").open("wb") as stream, (work / "errors").open("wb") as errors:
        args = vm_args(accel, nonce, phase)
        pass_fds = {}
        if diagnostic is not None:
            args = diagnostic.augment_args(args)
            pass_fds = {"pass_fds": diagnostic.pass_fds}
        p = subprocess.Popen(args, cwd=work, stdin=subprocess.PIPE,
                             stdout=stream, stderr=errors, **pass_fds)
        try:
            if diagnostic is not None:
                diagnostic.parent_after_launch()
            p.stdin.write(b'{"execute":"qmp_capabilities"}\n{"execute":"cont"}\n')
            p.stdin.flush()
            deadline = before + (300 if accel == "kvm" else 720)
            while p.poll() is None:
                if time.monotonic() >= deadline:
                    # QEMU is still writing. Bound the snapshot itself and preserve
                    # line endings: universal newline translation repairs torn markers.
                    with serial.open("rb") as source:
                        snapshot = source.read(65536)
                    need(len(snapshot) < 65536, "excessive serial volume")
                    expired_boot(work, snapshot.decode("ascii", errors="replace"),
                                 nonce, phase, prior)
                need(serial.stat().st_size < 65536, "unexpected serial volume")
                try:
                    p.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    continue
        finally:
            p.stdin.close()
            if p.poll() is None:
                p.terminate()
                try:
                    p.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    p.kill()
                    p.wait()
    need(serial.stat().st_size < 65536, "excessive serial volume")
    need(p.returncode == 0, "QEMU failed")
    evidence = validate_markers(serial.read_text(encoding="ascii", errors="replace"), nonce, phase, prior)
    validate_shutdown((work / "monitor").read_bytes(), p.returncode, (work / "errors").read_bytes())
    print(f"PASS BOOT {phase}: UEFI FEDORA_OSTREE INSTALLED_EXT4 ENFORCING DUSK_INTEGRITY "
          f"APP_LABELS WORKBENCH_CLI " + ("WORKBENCH_OFFLINE TRIAL_OFFLINE TODAY_OFFLINE " if phase == 2 else "") +
          f"{evidence[1]} GUEST_POWEROFF {int(time.monotonic()-before)}s", flush=True)
    return evidence[0]


def check_header(disk):
    need(disk.is_file() and not disk.is_symlink(), "expected a regular disk file")
    with disk.open("rb") as f:
        b = f.read(104)
    need(len(b) == 104 and b[:4] == b"QFI\xfb", "expected QCOW2")
    ver, backing, size = struct.unpack_from(">IQI", b, 4)
    need(ver in (2, 3) and not backing and not size, "not standalone QCOW2")
    need(ver == 2 or not (struct.unpack_from(">Q", b, 72)[0] & 4), "external data file")
    need(not struct.unpack_from(">I", b, 32)[0], "encrypted image unsupported")


def image(*args):
    return subprocess.run(["qemu-img", *map(str, args)], timeout=180,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True).stdout


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def verify(disk):
    need(os.geteuid() != 0, "run as unprivileged VM owner")
    check_header(disk)
    disk = disk.resolve(strict=True)
    info = json.loads(image("info", "-f", "qcow2", "--output=json", disk))
    need(info["format"] == "qcow2" and "backing-filename" not in info
         and not info.get("snapshots") and not info.get("encrypted")
         and "data-file" not in info["format-specific"]["data"], "not standalone")
    image("check", "-f", "qcow2", disk)
    original = digest(disk)
    nonce = secrets.token_hex(16)
    accel = "kvm" if os.access("/dev/kvm", os.R_OK | os.W_OK) else "tcg"
    with tempfile.TemporaryDirectory(prefix="dusk-check-", dir="/tmp") as folder:
        work = Path(folder)
        shutil.copyfile(OVMF / "OVMF_CODE_4M.fd", work / "code.fd")
        shutil.copyfile(OVMF / "OVMF_VARS_4M.fd", work / "vars.fd")
        overlay = work / "overlay.qcow2"
        image("create", "-f", "qcow2", "-F", "qcow2", "-b", disk, overlay)
        first = start(work, accel, nonce, 1, "")
        image("check", "-f", "qcow2", overlay)
        start(work, accel, nonce, 2, first)
        image("check", "-f", "qcow2", overlay)
    need(original == digest(disk), "base changed")
    print("PASS TWO_COLD_BOOTS SAME_MARKER BASE_UNCHANGED", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("disk", type=Path, help="fresh powered-off Dusk QCOW2")
    args = parser.parse_args()
    try:
        verify(args.disk)
    except Failure as e:
        sys.exit("FAIL: " + str(e))
    except (OSError, KeyError, ValueError, subprocess.SubprocessError) as e:
        sys.exit("FAIL: " + type(e).__name__)


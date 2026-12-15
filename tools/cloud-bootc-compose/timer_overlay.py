#!/usr/bin/env python3
"""Private disposable timer-only overlay; does not claim or change Graphite."""
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import types
import zlib

HERE = Path(__file__).resolve().parent
PINS = {
    "boot.py": "fc575c98dd27b97082a7dcc4286c44bf9191df6c3672cd756afff389bfa137f5",
    "plasma.py": "111d55e9ae300a28b40340a3b1885c34b77228659eb9235d75a48d035a9f9697",
    "timer_login_ready.py.in": "eaaa0fe1b31d9fca40888d461e58b5238b606685e04383040b224b6e3bae1fab",
    "guest_timer_probe.py": "fea921c343479007e2f5429ac6bd1d02971831e6b7ef468abfcc0ae54ba670a0",
}
ASSETS = (
    "be312174712470cc3c3fc26ff150333656f9c73a72d8c733e455db9bcd48e39e",
    "bbb52cc987c54c49a0e99e36ff5850a18ef60a565135395b957f75d0f86e6c3e",
    "a02e6f7643c0a091bb726ecfcc1fcfebc77a38714fcef79ba8bb5c80269b2dc0",
)
BUILD = "126024909469da1de10dfbbf851900f7b9c56ee8087bfa72f26893144e40fbe9"
SETUP = ("BEGIN","UEFI_OSTREE","ENFORCING","DUSK","PLM_PRESENT","FRESH_OVERLAY",
         "NEW_LOCKED_USER","FIXTURE_READY")
TIMER = ("EXISTING_LOCAL_MANAGER","OFF_BY_DEFAULT","SYNTHETIC_SEED_ONLY","TIMER_FIRST_POST",
         "TIMER_SECOND_UNIQUE","DISABLED_AND_CLEAN","DONE")
WATCH_NAME = "dusk-routine-watch.service"
TIMER_NAME = "dusk-routine-proof.service"
FIRMWARE = 65535-8192
SERIAL_CAP = 65536
MONITOR_CAP = 262144


class Rejected(Exception):
    pass


def need(ok):
    if not ok:
        raise Rejected("PRIVATE_TIMER_OVERLAY")


def bounded(path, limit, owner=None):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as f:
        st = os.fstat(f.fileno())
        need(stat.S_ISREG(st.st_mode) and st.st_size < limit and
             (owner is None or (st.st_uid == owner and st.st_nlink == 1 and not st.st_mode & 0o022)))
        data = f.read(limit)
    need(len(data) < limit)
    return data


def prepare():
    # Read exact helpers from a private, already-owned staging directory.
    sources = {name: bounded(HERE/name,65536,os.geteuid()) for name in PINS}
    need(all(hashlib.sha256(sources[n]).hexdigest()==v for n,v in PINS.items()))
    module=types.ModuleType("_dusk_timer_private_plasma")
    module.__file__=str(HERE/"plasma.py")
    exec(compile(sources["plasma.py"],"<pinned-plasma>","exec"),vars(module))
    need(module.PIN==PINS["boot.py"] and BUILD[:16] in module.SETUP)
    return module,sources["timer_login_ready.py.in"],sources["guest_timer_probe.py"]


def envelope(body, argv, check_build=False):
    need(0<len(body)<=20_000 and all(x.isascii() for x in argv))
    data=base64.b64encode(zlib.compress(body,9)).decode("ascii")
    # All inputs are verified local immutable script bytes and fixed command args.
    # Limit output before decompression, then authenticate the exact compiled bytes.
    return (
        "import base64,hashlib,sys,zlib\n"
        "o=zlib.decompressobj()\n"
        f"b=o.decompress(base64.b64decode({data!r},validate=True),{len(body)+1})\n"
        f"if len(b)!={len(body)} or not o.eof or o.unused_data or o.unconsumed_tail"
        f" or hashlib.sha256(b).hexdigest()!={hashlib.sha256(body).hexdigest()!r}:\n"
        "    sys.exit('BLOCKED TIMER_PAYLOAD')\n"
        + (("from pathlib import Path\n"
          "with open('/usr/lib/ai-linux-os/BUILD-INFO.json','rb') as m:\n"
          "    manifest=m.read(65537)\n"
          f"if len(manifest)>65536 or hashlib.sha256(manifest).hexdigest()!={BUILD!r}:\n"
          "    sys.exit('BLOCKED TIMER_BUILD')\n") if check_build else "") +
        f"sys.argv={argv!r}\n"
        "exec(compile(b,'<private-fixture>','exec'),{'__name__':'__main__'})\n"
    )


def unit(body, argv, watcher):
    header=(
        "[Unit]\nDescription=Private disposable Dusk timer proof\n"
        "ConditionVirtualization=vm\nConditionPathExists=!/etc/initrd-release\n"
        "FailureAction=poweroff\n"
    )
    service="[Service]\nPrivateNetwork=yes\nNoNewPrivileges=yes\nProtectSystem=strict\nProtectHome=read-only\n"
    if watcher:
        header+="After=dusk-fixture.service plasmalogin.service\nRequires=dusk-fixture.service\n"
        service+=(
            "Type=oneshot\nRemainAfterExit=yes\nTimeoutStartSec=880s\nUMask=0022\n"
            "RuntimeDirectory=dusk-routine-fixture\nRuntimeDirectoryMode=0755\nRuntimeDirectoryPreserve=yes\n"
            "ReadWritePaths=-/var/home/duskkiosk -/home/duskkiosk /run/dusk-routine-fixture\n"
            "StandardOutput=journal\n"
        )
    else:
        header+=f"After={WATCH_NAME}\nRequires={WATCH_NAME}\nSuccessAction=poweroff\n"
        service+=(
            "Type=exec\nUser=duskkiosk\nRuntimeMaxSec=390s\nTimeoutStopSec=10s\nUMask=0077\n"
            "CapabilityBoundingSet=\n"
            "ReadWritePaths=-/var/home/duskkiosk/.local/state/ai-linux-os"
            " -/home/duskkiosk/.local/state/ai-linux-os\nStandardOutput=tty\nTTYPath=/dev/ttyS1\n"
        )
    packed=base64.b64encode(envelope(body,argv,check_build=not watcher).encode()).decode("ascii")
    return (header+service+"StandardError=journal\nStandardInput=data\nStandardInputData="+packed+
            "\nExecStart=/usr/bin/python3 -I -B -\n")


def arguments(plasma, watcher, probe, accel, nonce):
    need(re.fullmatch("[0-9a-f]{32}",nonce))
    # Retain pinned machine/firmware, setup program and auth path exactly.
    # Remove stock graphical observer ONLY from this separate timer proof.
    original=plasma.arguments(accel,nonce)
    points=[i for i,a in enumerate(original) if a=="-smbios"]
    need(len(points)==3 and points==list(range(len(original)-6,len(original),2)))
    before=original[:points[0]+2]
    need(original[points[0]+1] == plasma.base.credential(
         "systemd.extra-unit.dusk-fixture.service",plasma.make_unit(nonce,True))[1])
    need(before[before.index("-nic")+1]=="none" and
         not any(o in before for o in ("-fsdev","-virtfs","-net","-netdev","-chardev","-usb","-device-eject")))
    args=before+plasma.base.credential("systemd.extra-unit."+WATCH_NAME,
        unit(watcher,["<private>","--test-only",nonce],True))
    args+=plasma.base.credential("systemd.extra-unit."+TIMER_NAME,
        unit(probe,["<private>","--test-only",nonce,*ASSETS],False))
    args+=plasma.base.credential("systemd.unit-dropin.multi-user.target",
        "[Unit]\nWants=dusk-fixture.service "+WATCH_NAME+" "+TIMER_NAME+"\n")
    prefix="type=11,value="
    strings=[args[i+1] for i,a in enumerate(args) if a=="-smbios"]
    need(len(strings)==4 and all(s.startswith(prefix) and s.isascii() and "," not in s[len(prefix):]
                                for s in strings))
    size=6+sum(len(s)-len(prefix)+1 for s in strings)
    need(size<=FIRMWARE)
    return args,size


def markers(data,nonce):
    need(len(data)<SERIAL_CAP and data.endswith(b"\n"))
    expected=[f"DUSKDESK:{nonce}:{s}".encode() for s in SETUP]
    expected += [f"DUSK-TIMER:{nonce}:{s}".encode() for s in TIMER]
    actual=[line.removesuffix(b"\r") for line in data.split(b"\n")
            if line.startswith((b"DUSKDESK:",b"DUSK-TIMER:",b"BLOCKED "))]
    need(actual==expected)


def monitor(base,data,rc,errors):
    need(len(data)<MONITOR_CAP and data.endswith(b"\n"))
    base.validate_shutdown(data,rc,errors)
    lines=[json.loads(line) for line in data.split(b"\n") if line]
    need(all(type(x) is dict for x in lines) and "QMP" in lines[0] and
         sum("QMP" in x for x in lines)==1)
    start=lines.index(next(x for x in lines if x.get("event")=="SHUTDOWN"))
    replies=[(i,x) for i,x in enumerate(lines) if "id" in x or "return" in x]
    need([x for _,x in replies]==[{"return":{},"id":"ready"},{"return":{},"id":"start"}]
         and all(0<i<start for i,_ in replies))


def guest(plasma,watcher,probe,work,nonce):
    accel="kvm" if os.access("/dev/kvm",os.R_OK|os.W_OK) else "tcg"
    argv,_=arguments(plasma,watcher,probe,accel,nonce)
    serial=work/"serial"
    serial.touch(exist_ok=False)
    log,err=work/"monitor",work/"errors"
    with log.open("xb") as output,err.open("xb") as errors:
        child=subprocess.Popen(argv,cwd=work,stdin=subprocess.PIPE,stdout=output,stderr=errors)
        try:
            for name,request in (("ready","qmp_capabilities"),("start","cont")):
                child.stdin.write(json.dumps({"execute":request,"id":name}).encode()+b"\n")
                child.stdin.flush()
            until=time.monotonic()+1450
            while child.poll() is None:
                need(time.monotonic()<until and serial.stat().st_size<SERIAL_CAP and
                     log.stat().st_size<MONITOR_CAP and err.stat().st_size<SERIAL_CAP)
                try:
                    child.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    pass
        finally:
            if child.poll() is None:
                child.terminate()
                try:
                    child.wait(timeout=12)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait(timeout=12)
            child.stdin.close()
    monitor(plasma.base,bounded(log,MONITOR_CAP),child.returncode,bounded(err,SERIAL_CAP))
    markers(bounded(serial,SERIAL_CAP),nonce)


def stage(path, expected):
    need(path.is_absolute() and re.fullmatch(r"dusk\.[A-Za-z0-9]{8}",path.name) and
         re.fullmatch("[a-f0-9]{64}",expected) and path.resolve(strict=True)==path)
    s=path.lstat()
    need(stat.S_ISDIR(s.st_mode) and s.st_uid==os.geteuid() and stat.S_IMODE(s.st_mode)==0o700)
    f=path/"out/dusk/dusk.qcow2"
    s=f.lstat()
    need(f.resolve(strict=True)==f and stat.S_ISREG(s.st_mode) and s.st_uid==os.geteuid()
         and s.st_nlink==1 and not s.st_mode&0o022)
    return f


def verify(plasma,watcher,probe,path,expected):
    base=plasma.base
    need(os.geteuid()!=0 and sys.platform=="linux" and os.uname().machine=="x86_64" and
         shutil.disk_usage("/tmp").free>=8*1024**3)
    disk=stage(path,expected)
    base.check_header(disk)
    info=json.loads(base.image("info","-f","qcow2","--output=json",disk))
    need(info["format"]=="qcow2" and not {"backing-filename","full-backing-filename"} & info.keys()
         and not info.get("snapshots") and not info.get("encrypted") and not info.get("dirty-flag")
         and not {"data-file","encrypt"} & info["format-specific"]["data"].keys())
    base.image("check","-f","qcow2",disk)
    need(base.digest(disk)==expected)
    with tempfile.TemporaryDirectory(prefix="dusk-timer-private-",dir="/tmp") as folder:
        work=Path(folder)
        shutil.copyfile(base.OVMF/"OVMF_CODE_4M.fd",work/"code.fd")
        shutil.copyfile(base.OVMF/"OVMF_VARS_4M.fd",work/"vars.fd")
        overlay=work/"overlay.qcow2"
        base.image("create","-f","qcow2","-F","qcow2","-b",disk,overlay)
        try:
            guest(plasma,watcher,probe,work,secrets.token_hex(16))
        finally:
            base.image("check","-f","qcow2",overlay)
            need(base.digest(disk)==expected)


def main(argv):
    need(sys.flags.isolated and sys.dont_write_bytecode)
    fixture=prepare()
    if argv==["--preflight"]:
        _,size=arguments(*fixture,"tcg","a"*32)
        print("PASS STATIC_TIMER_OVERLAY",size,"NO_VM")
        return
    need(len(argv)==3 and argv[0]=="--test-only")
    os.umask(0o077)
    verify(*fixture,Path(argv[1]),argv[2])
    print("PASS PRIVATE_TIMER_TWO_EPOCHS DUE_ONCE OPTED_OUT GUEST_POWEROFF BASE_UNCHANGED")


if __name__=="__main__":
    try:
        main(sys.argv[1:])
    except Exception:
        sys.exit("BLOCKED PRIVATE_TIMER_OVERLAY")


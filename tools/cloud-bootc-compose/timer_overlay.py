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
    "boot.py": "971a3cb64f53c9f170ba5c2d049db739987d77d3f97a8118b8fdd62732c06ed3",
    "plasma.py": "d668c344745a7383a6375ddd5611d71d676049c35e0c2f006dc18f043a85d050",
    "timer_login_ready.py.in": "eaaa0fe1b31d9fca40888d461e58b5238b606685e04383040b224b6e3bae1fab",
    "guest_timer_probe.py": "aad103192d7d0c9059bf080d28d080686b09065cb4a54e85a174131812a9c937",
}
ASSETS = (
    "be312174712470cc3c3fc26ff150333656f9c73a72d8c733e455db9bcd48e39e",
    "bbb52cc987c54c49a0e99e36ff5850a18ef60a565135395b957f75d0f86e6c3e",
    "79f2886820ba26dd2b1b3a5946e4029bc4db2aaad69259813769140fed3c1ab6",
)
BUILD = "d48f6d24cdf4ecf6acc2c6fc631eeee23dd3649e2d7d5fa024abd94f2582239c"
SETUP = ("BEGIN","UEFI_OSTREE","ENFORCING","DUSK","PLM_PRESENT","FRESH_OVERLAY",
         "NEW_LOCKED_USER","FIXTURE_READY")
TIMER = ("EXISTING_LOCAL_MANAGER","OFF_BY_DEFAULT","SYNTHETIC_SEED_ONLY","TIMER_FIRST_POST",
         "TIMER_SECOND_UNIQUE","DISABLED_AND_CLEAN","DONE")
WATCH_NAME = "dusk-routine-watch.service"
TIMER_NAME = "dusk-routine-proof.service"
WATCH = ("BEGIN", "READY")
PROBE_BEGIN = "BEGIN"
PROBE_DONE = "VERIFIED"
ADMISSION_DETAIL = {
    "INSTALLED_UNIT_SHAPE": "ADMISSION_UNIT_SHAPE",
    "TIMER_OWNS_SERVICE": "ADMISSION_UNIT_LINK",
    "TIMER_LINK_TARGET": "ADMISSION_UNIT_LINK_TARGET",
    "TIMER_LINK_TRIGGERED_BY": "ADMISSION_UNIT_LINK_TRIGGERED_BY",
    "TIMER_LINK_TYPE": "ADMISSION_UNIT_LINK_TYPE",
    "TIMER_LINK_RESTART": "ADMISSION_UNIT_LINK_RESTART",
    "SYSTEMD_PROPERTIES": "ADMISSION_PROPERTY_SHAPE",
    "TYPED_SYSTEMD_PROPERTIES": "ADMISSION_TYPED_SHAPE",
    "OFF_BY_DEFAULT": "ADMISSION_DEFAULT_OFF",
    "WORKBENCH_ACTIVE": "ADMISSION_WORKBENCH_OPEN",
    "QUERY_FAILED": "ADMISSION_QUERY_FAILED",
    "QUERY_TIMEOUT": "ADMISSION_QUERY_TIMEOUT",
}
# Legacy ENABLE includes live readback; new probes identify the exact boundary.
# SERVICE_FAILED means an invalid execution receipt, not necessarily a nonzero exit.
FIRST_DETAIL = {
    ("CONSENT", "INPUT_UNAVAILABLE"): "FIRST_EPOCH_CONSENT_IO",
    ("CONSENT", "REALTIME_STEPPED"): "FIRST_EPOCH_CLOCK",
    ("ENABLE", "QUERY_FAILED"): "FIRST_EPOCH_ENABLE_QUERY_FAILED",
    ("ENABLE", "QUERY_TIMEOUT"): "FIRST_EPOCH_ENABLE_QUERY_TIMEOUT",
    ("ENABLE", "INPUT_UNAVAILABLE"): "FIRST_EPOCH_ENABLE_IO",
    ("ENABLE", "TIMED_UNIT_FAILED"): "FIRST_EPOCH_LINK_STATE",
    ("ENABLE", "TIMER_LINK_TARGET"): "FIRST_EPOCH_LINK_TARGET",
    ("ENABLE", "TIMER_LINK_TRIGGERED_BY"): "FIRST_EPOCH_LINK_TRIGGERED_BY",
    ("ENABLE", "TIMER_LINK_TYPE"): "FIRST_EPOCH_LINK_TYPE",
    ("ENABLE", "TIMER_LINK_RESTART"): "FIRST_EPOCH_LINK_RESTART",
    ("ENABLE", "TIMER_OWNS_SERVICE"): "FIRST_EPOCH_LINK_SHAPE",
    ("ENABLE", "SYSTEMD_PROPERTIES"): "FIRST_EPOCH_LINK_SHAPE",
    ("ACT", "QUERY_FAILED"): "FIRST_EPOCH_ENABLE_QUERY_FAILED",
    ("RELOAD", "QUERY_FAILED"): "FIRST_EPOCH_ENABLE_QUERY_FAILED",
    ("START", "QUERY_FAILED"): "FIRST_EPOCH_ENABLE_QUERY_FAILED",
    ("ACT", "INPUT_UNAVAILABLE"): "FIRST_EPOCH_ENABLE_IO",
    ("RELOAD", "INPUT_UNAVAILABLE"): "FIRST_EPOCH_ENABLE_IO",
    ("START", "INPUT_UNAVAILABLE"): "FIRST_EPOCH_ENABLE_IO",
    ("FWD", "QUERY_FAILED"): "FIRST_EPOCH_ENABLE_QUERY_FAILED",
    ("FWD", "INPUT_UNAVAILABLE"): "FIRST_EPOCH_ENABLE_IO",
    ("FWD", "TIMED_UNIT_FAILED"): "FIRST_EPOCH_LINK_STATE",
    ("FWD", "TIMER_LINK_TARGET"): "FIRST_EPOCH_LINK_TARGET",
    ("FWD", "TIMER_OWNS_SERVICE"): "FIRST_EPOCH_LINK_SHAPE",
    ("FWD", "SYSTEMD_PROPERTIES"): "FIRST_EPOCH_LINK_SHAPE",
    ("REV", "QUERY_FAILED"): "FIRST_EPOCH_ENABLE_QUERY_FAILED",
    ("REV", "INPUT_UNAVAILABLE"): "FIRST_EPOCH_ENABLE_IO",
    ("REV", "TIMER_LINK_TRIGGERED_BY"): "FIRST_EPOCH_LINK_TRIGGERED_BY",
    ("REV", "TIMER_LINK_TYPE"): "FIRST_EPOCH_LINK_TYPE",
    ("REV", "TIMER_LINK_RESTART"): "FIRST_EPOCH_LINK_RESTART",
    ("REV", "TIMER_OWNS_SERVICE"): "FIRST_EPOCH_LINK_SHAPE",
    ("REV", "SYSTEMD_PROPERTIES"): "FIRST_EPOCH_LINK_SHAPE",
    ("ACT", "QUERY_TIMEOUT"): "FIRST_EPOCH_ENABLE_COMMAND_TIMEOUT",
    ("RELOAD", "QUERY_TIMEOUT"): "FIRST_EPOCH_ENABLE_RELOAD_TIMEOUT",
    ("START", "QUERY_TIMEOUT"): "FIRST_EPOCH_ENABLE_START_TIMEOUT",
    ("FWD", "QUERY_TIMEOUT"): "FIRST_EPOCH_ENABLE_TIMER_READBACK_TIMEOUT",
    ("REV", "QUERY_TIMEOUT"): "FIRST_EPOCH_ENABLE_SERVICE_READBACK_TIMEOUT",
    ("FIRST_EPOCH", "QUERY_FAILED"): "FIRST_EPOCH_WAIT_QUERY_FAILED",
    ("FIRST_EPOCH", "QUERY_TIMEOUT"): "FIRST_EPOCH_WAIT_QUERY_TIMEOUT",
    ("FIRST_EPOCH", "SYSTEMD_PROPERTIES"): "FIRST_EPOCH_WAIT_SHAPE",
    ("FIRST_EPOCH", "TYPED_SYSTEMD_PROPERTIES"): "FIRST_EPOCH_WAIT_SHAPE",
    ("FIRST_EPOCH", "INPUT_UNAVAILABLE"): "FIRST_EPOCH_WAIT_IO",
    ("FIRST_EPOCH", "TIMER_EDGE_MISSING"): "FIRST_EPOCH_EDGE_MISSING",
    ("FIRST_EPOCH", "SERVICE_EXIT_MISSING"): "FIRST_EPOCH_SERVICE_EXIT_MISSING",
    ("FIRST_EPOCH", "TIMED_UNIT_FAILED"): "FIRST_EPOCH_SERVICE_FAILED",
    ("FIRST_EPOCH", "SERVICE_CONDITION"): "FIRST_EPOCH_SERVICE_CONDITION",
    ("FIRST_EPOCH", "SERVICE_TIMEOUT"): "FIRST_EPOCH_SERVICE_TIMEOUT",
    ("FIRST_EPOCH", "SERVICE_ABNORMAL_EXIT"): "FIRST_EPOCH_SERVICE_ABNORMAL_EXIT",
    ("FIRST_EPOCH", "SERVICE_EXIT_NONZERO"): "FIRST_EPOCH_SERVICE_EXIT_NONZERO",
    ("FIRST_EPOCH", "SERVICE_RECEIPT_OTHER"): "FIRST_EPOCH_SERVICE_RECEIPT_OTHER",
    ("FIRST_EPOCH", "WORKBENCH_ACTIVE"): "FIRST_EPOCH_WORKBENCH_OPEN",
    ("FIRST_EPOCH", "REALTIME_STEPPED"): "FIRST_EPOCH_CLOCK",
    ("FIRST_AUDIT", "SQLITE_INTEGRITY"): "FIRST_EPOCH_SQLITE_INTEGRITY",
    ("FIRST_AUDIT", "FIRST_TIMER_POST"): "FIRST_EPOCH_SQLITE_ROWS",
    ("FIRST_AUDIT", "UNCLASSIFIED"): "FIRST_EPOCH_AUDIT_ERROR",
}
# Failure-only details from the existing guest, strictly after the first SQLite audit.
SECOND_DETAIL = {
    ("SECOND_EPOCH", "TIMER_EDGE_MISSING"): "SECOND_EPOCH_EDGE_MISSING",
    ("SECOND_EPOCH", "SERVICE_EXIT_MISSING"): "SECOND_EPOCH_SERVICE_EXIT_MISSING",
    ("SECOND_EPOCH", "QUERY_TIMEOUT"): "SECOND_EPOCH_WAIT_QUERY_TIMEOUT",
    ("SECOND_EPOCH", "QUERY_FAILED"): "SECOND_EPOCH_WAIT_QUERY_FAILED",
    ("SECOND_EPOCH", "SYSTEMD_PROPERTIES"): "SECOND_EPOCH_WAIT_SHAPE",
    ("SECOND_EPOCH", "TYPED_SYSTEMD_PROPERTIES"): "SECOND_EPOCH_WAIT_SHAPE",
    ("SECOND_EPOCH", "INPUT_UNAVAILABLE"): "SECOND_EPOCH_WAIT_IO",
    ("SECOND_EPOCH", "NOT_MINUTELY"): "SECOND_EPOCH_INTERVAL",
    ("SECOND_EPOCH", "REALTIME_STEPPED"): "SECOND_EPOCH_CLOCK",
    ("SECOND_EPOCH", "WORKBENCH_ACTIVE"): "SECOND_EPOCH_WORKBENCH_OPEN",
    ("SECOND_EPOCH", "SERVICE_CONDITION"): "SECOND_EPOCH_SERVICE_CONDITION",
    ("SECOND_EPOCH", "SERVICE_TIMEOUT"): "SECOND_EPOCH_SERVICE_TIMEOUT",
    ("SECOND_EPOCH", "SERVICE_ABNORMAL_EXIT"): "SECOND_EPOCH_SERVICE_ABNORMAL_EXIT",
    ("SECOND_EPOCH", "SERVICE_EXIT_NONZERO"): "SECOND_EPOCH_SERVICE_EXIT_NONZERO",
    ("SECOND_EPOCH", "SERVICE_RECEIPT_OTHER"): "SECOND_EPOCH_SERVICE_RECEIPT_OTHER",
    ("SECOND_AUDIT", "SQLITE_INTEGRITY"): "SECOND_EPOCH_SQLITE_INTEGRITY",
    ("SECOND_AUDIT", "SECOND_TIMER_DUPLICATE"): "SECOND_EPOCH_SQLITE_ROWS",
    ("SECOND_AUDIT", "UNCLASSIFIED"): "SECOND_EPOCH_AUDIT_ERROR",
}
CLEANUP_DETAIL = {
    "CLEAN_REVOKE": "CLEANUP_REVOKE",
    # Both stopping the timer and removing its enable link are deactivation.
    "CLEAN_TIMER_STOP": "CLEANUP_DISABLE",
    "CLEAN_DISABLE": "CLEANUP_DISABLE",
    "CLEAN_STOP": "CLEANUP_STOP",
    "CLEAN_TIMER": "CLEANUP_TIMER_STATE",
    "CLEAN_SERVICE": "CLEANUP_SERVICE_STATE",
    "CLEAN_TIMER_STAMP": "CLEANUP_STAMP_SHAPE",
    "CLEAN_STAMP": "CLEANUP_STAMP_COMMAND",
    "CLEAN_STAMP_LEFT": "CLEANUP_STAMP_REMAINS",
    "CLEAN_EXTRA": "CLEANUP_EXTRA_STATE",
    "CLEAN_SQLITE_STATE": "CLEANUP_DATABASE",
    "CLEAN_PRIVATE_STATE": "CLEANUP_NOT_EMPTY",
    "SYSTEMD_PROPERTIES": "CLEANUP_PROPERTY_SHAPE",
    "QUERY_FAILED": "CLEANUP_QUERY_FAILED",
    "QUERY_TIMEOUT": "CLEANUP_QUERY_TIMEOUT",
    "INPUT_UNAVAILABLE": "CLEANUP_IO",
}
CLEANUP_TIMEOUT = {
    "CLEAN_TIMER_STOP_Q": "CLEANUP_TIMER_STOP_TIMEOUT",
    "CLEAN_STOP_Q": "CLEANUP_SERVICE_STOP_TIMEOUT",
    "CLEAN_DISABLE_Q": "CLEANUP_DISABLE_TIMEOUT",
    "CLEAN_RELOAD_Q": "CLEANUP_RELOAD_TIMEOUT",
    "CLEAN_TIMER_Q": "CLEANUP_TIMER_READBACK_TIMEOUT",
    "CLEAN_SERVICE_Q": "CLEANUP_SERVICE_READBACK_TIMEOUT",
    "CLEAN_STAMP_Q": "CLEANUP_STAMP_CLEAN_TIMEOUT",
}
LABELS = frozenset(("HOST", "BOOT_SETUP", "WATCHER", "USER_MANAGER", "ADMISSION", "SEED",
                    "FIRST_EPOCH", "SECOND_EPOCH", "CLEANUP", "QMP", "DISK", "MALFORMED",
                    "SERIAL_SETUP", "SERIAL_WATCHER", "SERIAL_PROBE", "SERIAL_LIMIT", "SERIAL_READ")) \
    | frozenset(ADMISSION_DETAIL.values()) | frozenset(FIRST_DETAIL.values()) \
    | frozenset(SECOND_DETAIL.values()) | frozenset(CLEANUP_DETAIL.values()) | frozenset(CLEANUP_TIMEOUT.values()) | {"CLEANUP_IDENTITY"}
PREFIXES = (b"DUSKDESK:", b"DUSK-WATCH:", b"DUSK-PROBE:", b"DUSK-TIMER:", b"DUSK-TIMER-DIAG:")
DIAG = {
    "LOGIN": "USER_MANAGER", "USER_MANAGER": "USER_MANAGER",
    "NETWORK": "USER_MANAGER", "PINNED_UNITS": "USER_MANAGER",
    "MANAGER_BIND": "USER_MANAGER", "TIMER_ADMISSION": "ADMISSION",
    "SEED": "SEED", "CONSENT": "FIRST_EPOCH", "ENABLE": "FIRST_EPOCH",
    "ACT": "FIRST_EPOCH",
    "RELOAD": "FIRST_EPOCH",
    "START": "FIRST_EPOCH",
    "FWD": "FIRST_EPOCH",
    "REV": "FIRST_EPOCH",
    "FIRST_EPOCH": "FIRST_EPOCH", "FIRST_AUDIT": "FIRST_EPOCH",
    "SECOND_EPOCH": "SECOND_EPOCH", "SECOND_AUDIT": "SECOND_EPOCH",
    "CLEANUP": "CLEANUP", "FINAL_IDENTITY": "CLEANUP",
}
REASONS = frozenset(("BOOT_ID CHANGED_INPUT CLEAN_PRIVATE_STATE CLEAN_SERVICE "
                     "CLEAN_SQLITE_STATE CLEAN_TIMER CLEAN_TIMER_STAMP COMMAND_OUTPUT "
                     "DISPOSABLE_HOME DISPOSABLE_USER EXISTING_LOCAL_LOGIN EXISTING_USER_MANAGER "
                     "EXPECTED_SCHEDULER EXPLICIT_TEST_ONLY FIRST_TIMER_POST FRESH_PRIVATE_STATE "
                     "FRESH_TIMER_STAMP INSTALLED_ROUTINE_STORE INSTALLED_UNIT_SHAPE INTERRUPTED "
                     "LOGIN_MARKER LOOPBACK_ONLY MANAGER_STATE_ENV NONADMIN NOT_MINUTELY OFF_BY_DEFAULT "
                     "PINNED_ROUTINE_STORE PINNED_USER_UNIT PRIVATE_HOME QUIET_UNIT_ENTRY REALTIME_STEPPED "
                     "REQUIRED_CONSENT SAME_MANAGER_ENFORCING SECOND_TIMER_DUPLICATE SEED_STATE SEED_UNIQUE "
                     "SQLITE_INTEGRITY SYSTEMD_PROPERTIES TEST_PINS TIMED_UNIT_FAILED "
                     "TIMER_INVOCATION_UNPROVED TIMER_OWNS_SERVICE TYPED_SYSTEMD_PROPERTIES "
                     "TIMER_LINK_TARGET TIMER_LINK_TRIGGERED_BY TIMER_LINK_TYPE TIMER_LINK_RESTART "
                     "UNSAFE_INPUT USER_BUS VM_ENFORCING WORKBENCH_ACTIVE TIMER_EDGE_MISSING "
                     "SERVICE_CONDITION SERVICE_TIMEOUT SERVICE_ABNORMAL_EXIT SERVICE_EXIT_NONZERO "
                     "SERVICE_RECEIPT_OTHER "
                     "SERVICE_EXIT_MISSING QUERY_FAILED QUERY_TIMEOUT INPUT_UNAVAILABLE UNCLASSIFIED").split())
FIRMWARE = 65535-8192
SERIAL_CAP = 65536
MONITOR_CAP = 262144


class Rejected(Exception):
    pass


def need(ok, label="HOST"):
    if not ok:
        raise Rejected(label if label in LABELS else "MALFORMED")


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
    need(0<len(body)<=20_000 and len(argv)==(6 if check_build else 3) and
         all(type(x) is str and x.isascii() for x in argv) and
         argv[1]=="--test-only" and re.fullmatch("[a-f0-9]{32}",argv[2]))
    data=base64.b64encode(zlib.compress(body,9)).decode("ascii")
    # All inputs are verified local immutable script bytes and fixed command args.
    # Limit output before decompression, then authenticate the exact compiled bytes.
    role="DUSK-PROBE" if check_build else "DUSK-WATCH"
    after="VERIFIED" if check_build else "READY"
    announce=role+":"+argv[2]+":"
    return (
        "import base64,hashlib,os,sys,termios,zlib\n"
        "def report(s):\n"
        "    if not os.isatty(1): raise OSError('fixture terminal required')\n"
        "    sys.stdout.flush()\n"
        f"    record=('\\n'+{announce!r}+s+'\\n').encode('ascii')\n"
        "    if os.write(1,record)!=len(record): raise OSError('fixture terminal short write')\n"
        "    termios.tcdrain(1)\n"
        "report('BEGIN')\n"
        "try:\n"
        "    o=zlib.decompressobj()\n"
        f"    b=o.decompress(base64.b64decode({data!r},validate=True),{len(body)+1})\n"
        f"    if len(b)!={len(body)} or not o.eof or o.unused_data or o.unconsumed_tail"
        f" or hashlib.sha256(b).hexdigest()!={hashlib.sha256(body).hexdigest()!r}:\n"
        "        raise ValueError('fixture payload rejected')\n"
        + (("    with open('/usr/lib/ai-linux-os/BUILD-INFO.json','rb') as m:\n"
          "        manifest=m.read(65537)\n"
          f"    if len(manifest)>65536 or hashlib.sha256(manifest).hexdigest()!={BUILD!r}:\n"
          "        raise ValueError('fixture manifest rejected')\n") if check_build else "") +
        f"    sys.argv={argv!r}\n"
        "    exec(compile(b,'<private-fixture>','exec'),{'__name__':'__main__'})\n"
        "except (Exception,SystemExit):\n"
        "    report('REJECT'); sys.exit(1)\n"
        f"report({after!r})\n"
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
            "StandardOutput=tty\nTTYPath=/dev/ttyS1\n"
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


def transcript(data,nonce):
    """Diagnostic grade only. Never use an incomplete prefix as success."""
    if (type(data) is not bytes or len(data)>=SERIAL_CAP or type(nonce) is not str
        or not re.fullmatch("[a-f0-9]{32}",nonce)):
        return "MALFORMED"
    challenge=nonce.encode("ascii")
    def candidate(prefix, word):
        return prefix+challenge+b":"+word.encode("ascii")
    expected=[candidate(b"DUSKDESK:", s) for s in SETUP]
    expected += [candidate(b"DUSK-WATCH:", s) for s in WATCH]
    expected += [candidate(b"DUSK-PROBE:", PROBE_BEGIN)]
    expected += [candidate(b"DUSK-TIMER:", s) for s in TIMER]
    expected += [candidate(b"DUSK-PROBE:", PROBE_DONE)]
    setup_i=len(SETUP)
    watch_i=setup_i+len(WATCH)
    probe_i=watch_i+1
    def pending(i):
        if i<setup_i: return "BOOT_SETUP"
        if i<watch_i: return "WATCHER"
        if i<=probe_i: return "USER_MANAGER"
        return ("ADMISSION","SEED","FIRST_EPOCH","SECOND_EPOCH",
                "CLEANUP","CLEANUP","CLEANUP","QMP")[i-probe_i-1]
    def protocol_issue(i):
        if i<setup_i: return "SERIAL_SETUP"
        if i<watch_i: return "SERIAL_WATCHER"
        return "SERIAL_PROBE"
    rows=[row.removesuffix(b"\r") for row in data.split(b"\n")[:-1]
          if row.startswith((*PREFIXES,b"BLOCKED "))]
    tail=data.rsplit(b"\n",1)[-1]
    i=0
    for j,row in enumerate(rows):
        if i>=len(expected):
            return "SERIAL_PROBE"
        if row==expected[i]:
            i+=1
            continue
        phase=pending(i)
        if i<setup_i and j==len(rows)-1:
            words={"REJECT_"+SETUP[i]}
            if SETUP[i]=="FRESH_OVERLAY":
                words.add("REJECT_FEDORA_CONFIG")
            if SETUP[i]=="FIXTURE_READY":
                words.update(("REJECT_DUSK_LAYOUT","REJECT_WELCOME_CONFIG","REJECT_CONFIG_SECTION"))
            if row in {candidate(b"DUSKDESK:",s) for s in words}:
                return "BOOT_SETUP"
        if phase=="WATCHER" and i==setup_i+1 and row==candidate(b"DUSK-WATCH:","REJECT") and j==len(rows)-1:
            return phase
        if i>=probe_i and row==candidate(b"DUSK-PROBE:","REJECT") and j==len(rows)-1:
            return phase
        prefix=b"DUSK-TIMER-DIAG:"+challenge+b":"
        if i>=probe_i and row.startswith(prefix) and rows[j+1:]==[candidate(b"DUSK-PROBE:","REJECT")]:
            # Use phase only if it agrees with the validated success prefix.
            m=re.fullmatch(rb"([A-Z_]{1,32}):([A-Z_]{1,64})",row[len(prefix):])
            if m and not tail:
                # Cleanup can supersede a failed seed or tick. Never infer success.
                if m[1]==b"CLEANUP" and probe_i+2<=i<=probe_i+5:
                    reason=m[2].decode("ascii")
                    # Only normal teardown follows both audited timer markers.
                    # Earlier failure cleanup must never attest those milestones.
                    if i==probe_i+5 and reason in CLEANUP_TIMEOUT:
                        return CLEANUP_TIMEOUT[reason]
                    early=("CLEAN_EXTRA","CLEAN_SQLITE_STATE","CLEAN_PRIVATE_STATE","INPUT_UNAVAILABLE")
                    if reason in CLEANUP_DETAIL and (i>probe_i+2 or reason in early):
                        return CLEANUP_DETAIL[reason]
                if m[1]==b"FINAL_IDENTITY" and i==probe_i+6 and m[2].decode("ascii") in REASONS:
                    return "CLEANUP_IDENTITY"
            if m and m[2].decode("ascii") in REASONS and DIAG.get(m[1].decode("ascii"))==phase:
                # Refine only complete, nonce-bound terminal rejections.
                if phase=="FIRST_EPOCH" and not tail:
                    return FIRST_DETAIL.get((m[1].decode("ascii"),m[2].decode("ascii")),phase)
                if phase=="SECOND_EPOCH" and not tail:
                    return SECOND_DETAIL.get((m[1].decode("ascii"),m[2].decode("ascii")),phase)
                if m[1]==b"TIMER_ADMISSION" and not tail:
                    return ADMISSION_DETAIL.get(m[2].decode("ascii"),phase)
                return phase
            # Fall back to the coarse grade without relaying diagnostic text.
            if m and m[1]==b"CLEANUP" and m[2].decode("ascii") in REASONS and i>=probe_i+2:
                return "CLEANUP"
        return protocol_issue(i)
    if i==len(expected):
        return "COMPLETE" if not tail and data.endswith(b"\n") else "SERIAL_PROBE"
    # An unfinished final line may explain a timeout, but cannot be trusted.
    return pending(i)


def markers(data,nonce):
    grade=transcript(data,nonce)
    need(grade=="COMPLETE",grade)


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
    timed_out=False
    noisy=False
    with log.open("xb") as output,err.open("xb") as errors:
        child=subprocess.Popen(argv,cwd=work,stdin=subprocess.PIPE,stdout=output,stderr=errors)
        try:
            try:
                for name,request in (("ready","qmp_capabilities"),("start","cont")):
                    child.stdin.write(json.dumps({"execute":request,"id":name}).encode()+b"\n")
                    child.stdin.flush()
            except (OSError,AttributeError) as exc:
                raise Rejected("QMP") from exc
            until=time.monotonic()+1450
            while child.poll() is None:
                if (serial.stat().st_size>=SERIAL_CAP or log.stat().st_size>=MONITOR_CAP
                    or err.stat().st_size>=SERIAL_CAP):
                    noisy=True
                    break
                if time.monotonic()>=until:
                    timed_out=True
                    break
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
    if noisy:
        raise Rejected("SERIAL_LIMIT")
    # First establish the bounded guest phase even when QMP exit was not clean.
    # A complete transcript is not success: the original shutdown verifier is
    # still mandatory, where a late timeout also cannot become a pass.
    try:
        serial_raw=bounded(serial,SERIAL_CAP)
    except (OSError,Rejected) as exc:
        raise Rejected("SERIAL_READ") from exc
    markers(serial_raw,nonce)
    need(not timed_out,"QMP")
    try:
        monitor(plasma.base,bounded(log,MONITOR_CAP),child.returncode,bounded(err,SERIAL_CAP))
    except Exception as exc:
        raise Rejected("QMP") from exc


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
    try:
        disk=stage(path,expected)
        base.check_header(disk)
        info=json.loads(base.image("info","-f","qcow2","--output=json",disk))
        need(info["format"]=="qcow2" and not {"backing-filename","full-backing-filename"} & info.keys()
             and not info.get("snapshots") and not info.get("encrypted") and not info.get("dirty-flag")
             and not {"data-file","encrypt"} & info["format-specific"]["data"].keys())
        base.image("check","-f","qcow2",disk)
        need(base.digest(disk)==expected)
    except Exception as exc:
        raise Rejected("DISK") from exc
    with tempfile.TemporaryDirectory(prefix="dusk-timer-private-",dir="/tmp") as folder:
        work=Path(folder)
        shutil.copyfile(base.OVMF/"OVMF_CODE_4M.fd",work/"code.fd")
        shutil.copyfile(base.OVMF/"OVMF_VARS_4M.fd",work/"vars.fd")
        overlay=work/"overlay.qcow2"
        try:
            base.image("create","-f","qcow2","-F","qcow2","-b",disk,overlay)
        except Exception as exc:
            raise Rejected("DISK") from exc
        try:
            guest(plasma,watcher,probe,work,secrets.token_hex(16))
        finally:
            try:
                try:
                    base.image("check","-f","qcow2",overlay)
                finally:
                    need(base.digest(disk)==expected,"DISK")
            except Exception as exc:
                raise Rejected("DISK") from exc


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
    except Exception as exc:
        # Only locally enumerated labels may reach the receipt, never reason text.
        label=exc.args[0] if type(exc) is Rejected and len(exc.args)==1 else "HOST"
        print("BLOCKED TIMER_"+(label if type(label) is str and label in LABELS else "HOST"),flush=True)
        sys.exit(1)

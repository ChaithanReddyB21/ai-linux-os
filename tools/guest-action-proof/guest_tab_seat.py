#!/usr/bin/env python3
"""Private PR #7 disposable guest provisioning. Never install as a product unit.

Run only as a host-authenticated SMBIOS test capsule in a no-NIC overlay.
Run root mode as dusk-agent-marker.service. Run launch(nonce, exact_ui_bytes)
from the --test-only capsule as User=duskkiosk in dusk-agent-ui.service after
and requiring that marker unit. A seat attestation is not window-focus proof.
"""
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import pwd
import re
import stat
import subprocess
import sys
import time
from uuid import UUID

P = Path
USER = "duskkiosk"
BUILD = "126024909469da1de10dfbbf851900f7b9c56ee8087bfa72f26893144e40fbe9"
UI = "cd7f31a4d455e6ff0c4814c57d4bd5241d34e123714548a6c5a12b2b2bd84f09"
RUNDIR = P("/run/dusk-agent-fixture")
WATCH_CGROUP = "/system.slice/dusk-agent-marker.service"
UI_CGROUP = "/system.slice/dusk-agent-ui.service"
NONCE = r"[a-f0-9]{32}"
MAX_SEAT_WAIT = 830
EXCLUDED_FS = {"9p", "virtiofs", "nfs", "nfs4", "cifs", "smb3", "fuse.sshfs", "sshfs"}


class Blocked(Exception):
    pass


def need(ok, label):
    if not ok:
        raise Blocked(label)


def restricted_read(path, limit, owner=0, mode=None, single_link=True):
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK|os.O_CLOEXEC)
    with os.fdopen(fd,"rb") as f:
        st=os.fstat(f.fileno())
        need(stat.S_ISREG(st.st_mode) and st.st_uid==owner and (not single_link or st.st_nlink==1)
             and not st.st_mode&0o022 and 0<st.st_size<=limit
             and (mode is None or stat.S_IMODE(st.st_mode)==mode),"PINNED_FILE")
        data=f.read(limit+1)
        need(len(data)==st.st_size,"PINNED_READ")
        return data


def cmd(*args):
    result=subprocess.run(args,check=True,timeout=8,
        stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
        env={"PATH":"/usr/bin:/bin","LC_ALL":"C"})
    need(len(result.stdout)<=32768,"COMMAND_BOUNDS")
    return result.stdout.decode("ascii","strict").strip()


def cgroup(path):
    rows=P("/proc/self/cgroup").read_text().splitlines()
    need(rows==["0::"+path],"PRIVATE_CAPSULE")


def exact_boot(nonce):
    need(re.fullmatch(NONCE,nonce) and sys.flags.isolated and sys.dont_write_bytecode,"TEST_ONLY")
    need(cmd("/usr/bin/systemd-detect-virt","--vm") in ("qemu","kvm")
         and P("/sys/firmware/efi").is_dir() and P("/run/ostree-booted").is_file()
         and P("/sys/fs/selinux/enforce").read_text().strip()=="1","GUEST_ENFORCING_OSTREE")
    need(hashlib.sha256(restricted_read(P("/usr/lib/ai-linux-os/BUILD-INFO.json"),65536,single_link=False)).
         hexdigest()==BUILD,"PINNED_APP")
    need({p.name for p in P("/sys/class/net").iterdir()}=={"lo"},"LOOPBACK_ONLY")
    boot=P("/proc/sys/kernel/random/boot_id").read_text().strip()
    need(str(UUID(boot))==boot and UUID(boot).version==4,"BOOT_ID")
    return boot


def root_safety():
    # Check PID 1's actual guest namespace as well as our PrivateNetwork view.
    names={line.split(":",1)[0].strip() for line in P("/proc/1/net/dev").read_text().
           splitlines()[2:] if ":" in line}
    need(names=={"lo"},"INIT_LOOPBACK_ONLY")
    for row in P("/proc/1/mountinfo").read_text().splitlines():
        fs=row.split(" - ",1)[1].split()[0]
        need(fs not in EXCLUDED_FS,"NO_GUEST_HOST_MOUNTS")
    need(P("/run").resolve(strict=True)==P("/run") and P("/run").stat().st_uid==0,"GUEST_RUN")


def identity():
    user=pwd.getpwnam(USER)
    allowed={P("/home/duskkiosk"),P("/var/home/duskkiosk")}
    home=P(user.pw_dir)
    need(1000<=user.pw_uid<60000 and home in allowed,"DISPOSABLE_ACCOUNT")
    home=home.resolve(strict=True)
    st=home.lstat()
    need(home in allowed and stat.S_ISDIR(st.st_mode) and st.st_uid==user.pw_uid
         and not st.st_mode&0o022,"DISPOSABLE_HOME")
    return user.pw_uid,home


def properties(raw, keys):
    rows=[line.split("=",1) for line in raw.splitlines()]
    need(all(len(r)==2 for r in rows) and len(rows)==len(keys),"LOGIN_PROPERTIES")
    out=dict(rows)
    need(set(out)==set(keys) and len(out)==len(rows),"LOGIN_PROPERTIES")
    return out


@dataclass(frozen=True)
class Peer:
    uid:int
    seat:str
    leader:int
    dev:int
    inode:int
    socket:str

    def marker(self,nonce,boot):
        return (f"DUSK_AGENT_SEAT_V1:{nonce}:{boot}:{self.uid}:{self.seat}:{self.leader}:"
                f"{self.dev}:{self.inode}:{self.socket}\n").encode("ascii")


def active_peer(uid, run=cmd, runtime_base=P("/run/user")):
    settings={"User":str(uid),"Name":USER,"Type":"wayland","Class":"user","Seat":"seat0",
              "Active":"yes","Remote":"no","State":"active","LockedHint":"no",
              "Service":"plasmalogin-autologin"}
    props=tuple(settings)+("Leader",)
    seats=[]
    for row in run("/usr/bin/loginctl","list-sessions","--no-legend","--no-pager").splitlines():
        columns=row.split()
        if len(columns)<3 or columns[1:3]!=[str(uid),USER]:
            continue
        sid=columns[0]
        need(re.fullmatch(r"[A-Za-z0-9]{1,24}",sid),"LOGIN_ID")
        got=properties(run("/usr/bin/loginctl","show-session",sid,"--all","--no-pager",
                           *("--property="+k for k in props)),props)
        pid=got.pop("Leader")
        if got==settings:
            need(re.fullmatch(r"[1-9][0-9]{0,9}",pid) and int(pid)>1,"LOGIN_LEADER")
            seats.append((sid,int(pid)))
    need(len(seats)<=1,"MULTIPLE_LOCAL_SEATS")
    if not seats:return None
    sid,leader=seats[0]
    path=runtime_base/str(uid)
    if not path.is_dir():return None
    st=path.lstat()
    need(path.resolve(strict=True)==path and stat.S_ISDIR(st.st_mode) and st.st_uid==uid
         and stat.S_IMODE(st.st_mode)==0o700,"WAYLAND_RUNTIME")
    sockets=[]
    for cand in path.iterdir():
        if re.fullmatch(r"wayland-[0-9]{1,5}",cand.name):
            si=cand.lstat()
            need(stat.S_ISSOCK(si.st_mode) and si.st_uid==uid and si.st_ino>0,"WAYLAND_SOCKET")
            sockets.append((si.st_dev,si.st_ino,cand.name))
    need(len(sockets)<=1,"MULTIPLE_WAYLAND_SOCKETS")
    return Peer(uid,sid,leader,*sockets[0]) if sockets else None


def wait_for_peer(uid, sample=active_peer, clock=time.monotonic, pause=time.sleep):
    end=clock()+MAX_SEAT_WAIT
    previous=None
    while clock()<end:
        try:
            found=sample(uid)
        except (OSError,subprocess.SubprocessError):
            found=None
        if found is not None and found==previous:
            return found
        previous=found
        pause(2)
    raise Blocked("LOCAL_PLASMA_NOT_READY")


def exclusive(path,data):
    fd = os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW|os.O_CLOEXEC,0o644)
    with os.fdopen(fd,"wb") as f:
        os.fchmod(f.fileno(),0o644)
        f.write(data)
        f.flush()
        os.fsync(f.fileno())


def legacy(nonce,boot,uid):
    return f"DUSK_AGENT_GUEST_V1:{nonce}:{boot}:{uid}\n".encode("ascii")


def directory_ok(path):
    st=path.lstat()
    need(path.resolve(strict=True)==path and stat.S_ISDIR(st.st_mode)
         and st.st_uid==0 and stat.S_IMODE(st.st_mode)==0o755,"GUEST_MARKER_DIR")


def provision(nonce):
    need(os.getuid()==os.geteuid()==0,"ROOT_MARKER_ONLY")
    cgroup(WATCH_CGROUP)
    boot=exact_boot(nonce)
    root_safety()
    uid,_=identity()
    status=cmd("/usr/bin/passwd","-S",USER).split()
    need(len(status)>=2 and status[0]==USER and status[1] in {"L","LK"},"LOCKED_FIXTURE")
    peer=wait_for_peer(uid)
    need(active_peer(uid)==peer and exact_boot(nonce)==boot,"LOCAL_SEAT_CHANGED")
    RUNDIR.mkdir(mode=0o755,exist_ok=False)
    os.chmod(RUNDIR,0o755)
    directory_ok(RUNDIR)
    exclusive(RUNDIR/"seat-ready",peer.marker(nonce,boot))
    # Consumer-compatible marker publishes only after stricter seat attestation.
    exclusive(RUNDIR/"guest-ready",legacy(nonce,boot,uid))


def launch(args, ui_bytes):
    """Call only from the pinned host-provided --test-only service envelope."""
    need(len(args)==2 and args[0]=="--test-only","TEST_ONLY")
    nonce=args[1]
    cgroup(UI_CGROUP)
    boot=exact_boot(nonce)
    uid,home=identity()
    need(os.getuid()==os.geteuid()==uid,"DISPOSABLE_LAUNCHER_ONLY")
    bits=[line.split()[1] for line in P("/proc/self/status").read_text().splitlines()
          if line.startswith("CapEff:")]
    need(len(bits)==1 and int(bits[0],16)==0,"NONADMIN")
    need(type(ui_bytes) is bytes and len(ui_bytes)==14662 and
         hashlib.sha256(ui_bytes).hexdigest()==UI,"PINNED_FIXTURE")
    peer=active_peer(uid)
    directory_ok(RUNDIR)
    need(peer is not None and restricted_read(RUNDIR/"guest-ready",256,mode=0o644)==
         legacy(nonce,boot,uid) and restricted_read(RUNDIR/"seat-ready",256,mode=0o644)==
         peer.marker(nonce,boot),"STABLE_ATTESTED_SEAT")
    need(active_peer(uid)==peer,"LOCAL_SEAT_CHANGED")
    os.environ.clear()
    os.environ.update({"PATH":"/usr/bin:/bin","LC_ALL":"C","HOME":str(home),
                       "XDG_RUNTIME_DIR":f"/run/user/{uid}","WAYLAND_DISPLAY":peer.socket})
    sys.argv=["<Dusk synthetic Tab>","--test-only",nonce]
    exec(compile(ui_bytes,"<pinned Dusk synthetic Tab>","exec"),{"__name__":"__main__"})


if __name__=="__main__":
    try:
        need(len(sys.argv)==3 and sys.argv[1]=="--test-only","TEST_ONLY")
        provision(sys.argv[2])
    except Blocked as error:
        raise SystemExit("BLOCKED DUSK_AGENT_MARKER_"+str(error)) from None
    except Exception:
        raise SystemExit("BLOCKED DUSK_AGENT_MARKER_IO") from None


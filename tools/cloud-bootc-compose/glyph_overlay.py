#!/usr/bin/env python3
"""Private planned dock glyph gate layered on the stock verifier at dcf383d.

No default launch and no show/save/upload/--frame path. Source digest for the
detector must be reviewed and pinned before enabling this adapter.
"""
import contextlib
import hashlib
import os
from pathlib import Path
import re
import shutil
import signal
import stat
import sys
import types

HERE = Path(__file__).resolve().parent
BOOT = "fc575c98dd27b97082a7dcc4286c44bf9191df6c3672cd756afff389bfa137f5"
PLASMA = "111d55e9ae300a28b40340a3b1885c34b77228659eb9235d75a48d035a9f9697"
SVG = "25c959f86ff1a910390dce0fd70809906ad8f10cc28fb5893ca9fcfbc3ce7990"
COMPARATOR = "a9c6cb926c1b7b7c594ef66e4dbd7230e3ce8b56d171fad0d004bac152352d6d"
STOCK_PASS = "PASS DUSK_GRAPHITE_STOCK_READY"
GLYPH_PASS = "PASS DUSK_DOCK_GLYPH_RENDERED"
NO_MATCH = "BLOCKED DUSK_DOCK_GLYPH_NO_MATCH"
FAIL = "BLOCKED PRIVATE_DUSK_DOCK_GLYPH"
LABELS = (
    "PASS GUEST_POWEROFF NO_QMP_STORAGE_FAULTS",
    "PASS OVERLAY_CHECK BASE_UNCHANGED",
    "PASS PLM_KIOSK_WAYLAND KWIN_SHELL ENFORCING SESSION_STABLE",
    "PASS PLASMASHELL_THEME_BREEZE_DARK",
    "PASS PLASMASHELL_DOCK_LAUNCHER_IDENTITY",
)


class Closed(Exception):
    pass


def need(ok):
    if not ok:
        raise Closed()


class Sink:
    """Bound captured tool text; no relay of it or an error buffer."""
    def __init__(self, budget):
        self.budget, self.data, self.spoke = budget, "", False

    def write(self, text):
        self.spoke |= bool(text)
        if len(self.data)+len(text)<=self.budget:
            self.data+=text
        else:
            self.budget=0  # No existing prefix can pass a receipt after overflow.
        return len(text)

    def flush(self):
        pass


def read_pin(name, expected, max_size):
    path=HERE/name
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    with os.fdopen(fd,"rb") as source:
        s=os.fstat(source.fileno())
        need(stat.S_ISREG(s.st_mode) and s.st_uid==os.geteuid()
             and not s.st_mode&0o022 and 0<s.st_size<=max_size)
        data=source.read(max_size+1)
    need(len(data)==s.st_size and hashlib.sha256(data).hexdigest()==expected)
    return data


def prepare():
    # Fail before reading host inputs or invoking any verifier if the detector
    # has not been independently reviewed and pinned.
    need(isinstance(COMPARATOR,str) and re.fullmatch("[a-f0-9]{64}",COMPARATOR))
    read_pin("boot.py",BOOT,65536)
    core=read_pin("plasma.py",PLASMA,65536)
    source=read_pin("glyph_detector.py",COMPARATOR,65536)
    svg=read_pin("ai-linux-os.svg",SVG,243)
    need(len(svg)==243)
    plasma=types.ModuleType("_private_dusk_glyph_plasma")
    plasma.__file__=str(HERE/"plasma.py")
    module=types.ModuleType("_private_dusk_glyph_detector")
    quiet=Sink(0)
    with contextlib.redirect_stdout(quiet),contextlib.redirect_stderr(quiet):
        exec(compile(core,"<Plasma verifier>","exec"),vars(plasma))
        sys.modules[module.__name__]=module
        try:
            exec(compile(source,"<pinned glyph comparator>","exec"),vars(module))
        finally:
            sys.modules.pop(module.__name__,None)
    need(not quiet.spoke and plasma.PIN==BOOT and callable(getattr(module,"summarize",None))
         and callable(getattr(module,"agree",None)))
    return plasma,module.summarize,module.agree,svg


def call_silently(comparator,*inputs):
    # A private host time cap with no access to a live user event loop.
    if signal.getitimer(signal.ITIMER_REAL)!=(0,0):
        return None
    def timed_out(*_):
        raise Closed()
    before=signal.signal(signal.SIGALRM,timed_out)
    quiet=Sink(0)
    try:
        signal.setitimer(signal.ITIMER_REAL,20)
        with contextlib.redirect_stdout(quiet),contextlib.redirect_stderr(quiet):
            verdict=comparator(*inputs)
    except (Exception,SystemExit):
        return None
    finally:
        signal.setitimer(signal.ITIMER_REAL,0)
        signal.signal(signal.SIGALRM,before)
    return None if quiet.spoke else verdict


def summary_shape(s,w,h):
    return (type(s) is tuple and len(s)==6 and all(type(v) is int for v in s)
            and s[:2]==(w,h) and 0<=s[2]<s[4]<=w and 0<=s[3]<s[5]<=h)


def attach_pick(plasma,summarize,validate_summaries,svg):
    original_pick=plasma.pick_frame
    results=[]
    def pick(work):
        original_check=plasma.frame_check
        original_detail=plasma.peripheral_detail
        captures=0
        eligible=[]
        checked=None
        def check(frame):
            nonlocal captures,checked
            captures+=1
            checked=None
            verdict=original_check(frame)  # May raise for blank or malformed.
            checked=(captures,id(frame),*verdict[:2])
            return verdict
        def detail(frame,w,h):
            good=original_detail(frame,w,h)
            if good:
                if checked is None or checked[1]!=id(frame) or checked[2:]!=(w,h):
                    eligible.clear()
                    return good
                # Do not add detector work to stock's high-res maximum memory.
                # Keep only bounded integers, never an older frame buffer.
                s=(call_silently(summarize,svg,frame)
                   if 800<=w<=1920 and 540<=h<=1080 else None)
                eligible.append((*checked,s if summary_shape(s,w,h) else None))
                if len(eligible)>2:
                    eligible.pop(0)
            return good
        plasma.frame_check,plasma.peripheral_detail=check,detail
        try:
            chosen=original_pick(work)  # All stock candidates still validated.
        finally:
            plasma.frame_check,plasma.peripheral_detail=original_check,original_detail
        if not eligible or captures!=len(plasma.SHOTS) or eligible[-1][1]!=id(chosen):
            results.append(False)
            return chosen
        decision=False
        if (len(eligible)==2 and eligible[-2][0]+1==eligible[-1][0]
            and eligible[-2][2:4]==eligible[-1][2:4] and all(m[-1] is not None for m in eligible)):
            decision=call_silently(validate_summaries,eligible[-2][-1],eligible[-1][-1]) is True
        results.append(decision)
        return chosen  # No different frame selection or pass/fail manipulation.
    plasma.pick_frame=pick
    return original_pick,results


def verify(plasma,summarize,validate_summaries,svg,disk,expected):
    # No persistent image output argument is accepted here.
    need(plasma.base.digest(disk)==expected)
    out,err=Sink(1024),Sink(0)
    pick,results=attach_pick(plasma,summarize,validate_summaries,svg)
    try:
        with contextlib.redirect_stdout(out),contextlib.redirect_stderr(err):
            plasma.verify(disk,output=None)
    finally:
        plasma.pick_frame=pick
    need(plasma.base.digest(disk)==expected)
    lines=out.data.split("\n")
    need(out.budget>0 and not err.spoke and len(lines)==7 and tuple(lines[:5])==LABELS and lines[-1]=="")
    frame=re.fullmatch(r"PASS QMP_FRAME ([1-9][0-9]{2,3})x([1-9][0-9]{2,3}) SHA256 [a-f0-9]{64}",lines[-2])
    need(frame and 800<=int(frame[1])<=4096 and 540<=int(frame[2])<=2560)
    return results==[True]


def stage(folder,expected):
    need(folder.is_absolute() and re.fullmatch(r"dusk\.[A-Za-z0-9]{8}",folder.name)
         and re.fullmatch("[a-f0-9]{64}",expected) and folder.resolve(strict=True)==folder)
    s=folder.lstat()
    need(stat.S_ISDIR(s.st_mode) and s.st_uid==os.geteuid() and stat.S_IMODE(s.st_mode)==0o700)
    disk=folder/"out/dusk/dusk.qcow2"
    s=disk.lstat()
    need(disk.resolve(strict=True)==disk and stat.S_ISREG(s.st_mode) and s.st_uid==os.geteuid()
         and s.st_nlink==1 and not s.st_mode&0o022)
    return disk


def main(args):
    need(sys.flags.isolated and sys.dont_write_bytecode and len(args)==3 and args[0]=="--test-only")
    need(os.geteuid()!=0 and sys.platform=="linux" and os.uname().machine=="x86_64"
         and shutil.disk_usage("/tmp").free>=8*1024**3)
    os.umask(0o077)
    bundle=prepare()
    glyph=verify(*bundle,stage(Path(args[1]),args[2]),args[2])
    print(STOCK_PASS)
    print(GLYPH_PASS if glyph else NO_MATCH)


if __name__=="__main__":
    try:
        main(sys.argv[1:])
    except (Exception,SystemExit):
        sys.exit(FAIL)


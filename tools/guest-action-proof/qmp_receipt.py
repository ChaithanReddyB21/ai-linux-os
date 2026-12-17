"""Bounded receipt decoder for the private Tab VM. It never opens a socket."""
import json
import re
from threading import Lock

NO_WIRE_LINE = 8192
NO_WIRE_TOTAL = 32768
TOKEN = r"[a-f0-9]{32}"
READY = "qmp_capabilities"
START = "cont"
TAB = "dusk-tab-once"


class Refused(RuntimeError):
    pass


def need(ok):
    if not ok:
        raise Refused("BLOCKED PRIVATE_TAB_QMP")


def unique(items):
    d={}
    for key,value in items:
        need(key not in d)
        d[key]=value
    return d


def bad_constant(_):
    raise Refused("BLOCKED PRIVATE_TAB_QMP")


class Receipts:
    """Authenticate the owned peer externally; recognizable JSON isn't authority."""

    def __init__(self):
        self._lock=Lock()
        self._phase=-1
        self._pending=None
        self._buf=b""
        self._received=0
        self._run=None
        self._gate=None
        self._resume=False
        self._dead=False

    def expect(self,name):
        """Register the exact locally minted request ID before sending."""
        with self._lock:
            try:
                need(not self._dead and self._pending is None and type(name) is str)
                p=self._phase
                if p in (0,1):
                    need(name==(READY,START)[p])
                elif p==2:
                    m=re.fullmatch(f"dusk-ui-open-({TOKEN})",name)
                    need(m is not None)
                    self._run=m[1]
                elif p in (3,4):
                    m=re.fullmatch(f"dusk-fixture-({TOKEN})-([1-2])",name)
                    need(m is not None and m[2]==str(p-2))
                    if p==3:
                        self._gate=m[1]
                    else:
                        need(m[1]==self._gate)
                elif p==5:
                    need(name==TAB)
                elif p==6:
                    need(name=="dusk-ui-after-"+self._run)
                else:
                    raise Refused("BLOCKED PRIVATE_TAB_QMP")
                self._pending=name
            except Refused:
                self._dead=True
                raise

    def _row(self,raw):
        need(0<len(raw)<=NO_WIRE_LINE and b"\r" not in raw)
        x=json.loads(raw.decode("ascii"),object_pairs_hook=unique,parse_constant=bad_constant)
        need(type(x) is dict)
        p=self._phase
        if p==-1:
            need(set(x)=={"QMP"} and type(x["QMP"]) is dict)
            q=x["QMP"]
            need(set(q)=={"version","capabilities"} and type(q["version"]) is dict
                 and set(q["version"])=={"qemu","package"})
            v=q["version"]
            need(type(v["package"]) is str and len(v["package"])<=512
                 and type(v["qemu"]) is dict and set(v["qemu"])=={"major","minor","micro"}
                 and all(type(n) is int and 0<=n<1000 for n in v["qemu"].values())
                 and type(q["capabilities"]) is list and q["capabilities"] in ([],["oob"]))
            self._phase=0
            return ("greeting",)
        if "event" in x:
            need(set(x)=={"event","timestamp"} or set(x)=={"event","timestamp","data"})
            stamp=x["timestamp"]
            need(type(stamp) is dict and set(stamp)=={"seconds","microseconds"}
                 and type(stamp["seconds"]) is int and 0<=stamp["seconds"]<2**63
                 and type(stamp["microseconds"]) is int and 0<=stamp["microseconds"]<=999999)
            if x["event"]=="RESUME":
                need(p in (1,2) and (p==2 or self._pending==START)
                     and not self._resume and "data" not in x)
                self._resume=True
                return ("resume",)
            need(x["event"]=="SHUTDOWN" and p==7 and self._pending is None
                 and type(x.get("data")) is dict and set(x["data"])=={"guest","reason"}
                 and x["data"]["guest"] is True and x["data"]["reason"]=="guest-shutdown")
            self._phase=8
            return ("guest_shutdown",)
        need(self._pending is not None and set(x)=={"id","return"} and type(x["id"]) is str
             and x["id"]==self._pending and type(x["return"]) is dict and not x["return"])
        need(p != 2 or self._resume)
        name=self._pending
        self._pending=None
        self._phase+=1
        return ("ack",name)

    def feed(self,chunk:bytes):
        """Return only fixed event labels and matched locally expected tokens."""
        with self._lock:
            try:
                need(not self._dead and type(chunk) is bytes and 0<len(chunk)<=NO_WIRE_LINE)
                self._received+=len(chunk)
                need(self._received<=NO_WIRE_TOTAL)
                result=[]
                while chunk:
                    part,sep,chunk=chunk.partition(b"\n")
                    self._buf+=part
                    need(len(self._buf)<=NO_WIRE_LINE)
                    if not sep:
                        break
                    row,self._buf=self._buf.removesuffix(b"\r"),b""
                    result.append(self._row(row))
                return tuple(result)
            except (Refused,ValueError,UnicodeError,RecursionError):
                self._dead=True
                self._buf=b""
                raise Refused("BLOCKED PRIVATE_TAB_QMP") from None

    def complete(self):
        with self._lock:
            return not self._dead and self._pending is None and not self._buf and self._phase==8

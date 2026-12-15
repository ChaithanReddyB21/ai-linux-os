"""Does not boot QEMU or run any actual systemd unit."""
import base64
import contextlib
import io
import json
from pathlib import Path
import re
import tempfile
import unittest
from unittest.mock import patch
import timer_overlay as a

NONCE = "a" * 32


def credentials(argv):
    fields = [argv[i+1] for i,v in enumerate(argv) if v == "-smbios"]
    return dict((k,base64.b64decode(v,validate=True).decode("ascii"))
                for k,v in (field.split("io.systemd.credential.binary:",1)[1].split("=",1)
                            for field in fields))


def program(text):
    p,=re.findall(r"^StandardInputData=(\S+)$",text,re.M)
    return base64.b64decode(p,validate=True).decode()


def qmp(*rows):
    return b"".join(json.dumps(v).encode()+b"\n" for v in rows)


MESSAGES = [{"QMP":{}},{"return":{},"id":"ready"},{"event":"RESUME"},
            {"return":{},"id":"start"},{"event":"SHUTDOWN","data":
             {"guest":True,"reason":"guest-shutdown"}}]


class Offline(unittest.TestCase):
    def setUp(self):
        self.plasma,self.watcher,self.probe=a.prepare()

    def test_exact_stock_setup_no_graphite_or_external_interfaces(self):
        for accel in ("tcg","kvm"):
            args,size=a.arguments(self.plasma,self.watcher,self.probe,accel,NONCE)
            units=credentials(args)
            self.assertEqual(size,42752)
            self.assertLessEqual(size,a.FIRMWARE)
            self.assertEqual(set(units),{"systemd.extra-unit."+i for i in
              ("dusk-fixture.service",a.WATCH_NAME,a.TIMER_NAME)}|{"systemd.unit-dropin.multi-user.target"})
            self.assertEqual(units["systemd.extra-unit.dusk-fixture.service"],
                             self.plasma.make_unit(NONCE,True))
            self.assertEqual(args[args.index("-nic")+1],"none")
            for option in ("-netdev","-fsdev","-virtfs","-chardev"):
                self.assertNotIn(option,args)
            watch=units["systemd.extra-unit."+a.WATCH_NAME]
            probe=units["systemd.extra-unit."+a.TIMER_NAME]
            self.assertIn("After=dusk-fixture.service plasmalogin.service\n",watch)
            self.assertIn("RuntimeDirectoryPreserve=yes\n",watch)
            self.assertNotIn("SuccessAction=poweroff\n",watch)
            self.assertIn("User=duskkiosk\n",probe)
            self.assertIn("SuccessAction=poweroff\n",probe)
            self.assertIn("CapabilityBoundingSet=\n",probe)
            self.assertNotIn("dusk-observe.service","".join(units.values()))
            for u in (watch,probe):
                self.assertIn("PrivateNetwork=yes\n",u)
                self.assertIn("ProtectSystem=strict\n",u)
                self.assertIn("ProtectHome=read-only\n",u)
                code=compile(program(u),"<envelope>","exec")
                self.assertIsNotNone(code)

    def test_envelope_does_not_run_wrong_payload(self):
        code=a.envelope(b"print('PARTIAL')",["dummy"])
        out=io.StringIO()
        with patch.object(a.sys,"argv",["before"]),contextlib.redirect_stdout(out):
            exec(code,{})
        self.assertEqual(out.getvalue(),"PARTIAL\n")
        with self.assertRaisesRegex(SystemExit,"BLOCKED TIMER_PAYLOAD"):
            exec(code.replace(a.hashlib.sha256(b"print('PARTIAL')").hexdigest(),"0"*64),{})
        self.assertEqual(out.getvalue(),"PARTIAL\n")
        with self.assertRaises(a.Rejected):
            a.envelope(b"x"*20001,["dummy"])
        with self.assertRaises(a.Rejected):
            a.arguments(self.plasma,a.os.urandom(19000),a.os.urandom(19000),"tcg",NONCE)

    def test_exact_markers_reject_spoofs_truncation_extras(self):
        stages=[f"DUSKDESK:{NONCE}:{s}".encode() for s in a.SETUP]+[
                f"DUSK-TIMER:{NONCE}:{s}".encode() for s in a.TIMER]
        exact=b"\r\n".join(stages)+b"\r\n"
        a.markers(b"firmware note\n"+exact,NONCE)
        for raw in [exact.rstrip(),exact+stages[-1]+b"\n",exact.replace(stages[4],b""),exact.replace(
                    stages[-2],stages[-1]),exact.replace(NONCE.encode(),b"b"*32),
                    exact+b"BLOCKED PRIVATE\n",exact.replace(stages[1],stages[1]+b"\xff"),
                    exact+b"\0"*65536,exact.replace(stages[7],b"spoof "+stages[7])]:
            with self.assertRaises(a.Rejected): a.markers(raw,NONCE)

    def test_monitor_requires_ordered_acks_and_guest_poweroff(self):
        a.monitor(self.plasma.base,qmp(*MESSAGES),0,b"")
        for msg,rc,err in [
            (MESSAGES,1,b""),(MESSAGES,0,b"SECRET"),
            (MESSAGES[:-1],0,b""),(MESSAGES[1:],0,b""),
            (MESSAGES[:2]+MESSAGES[3:]+MESSAGES[1:2],0,b""),
            (MESSAGES+[MESSAGES[-1]],0,b""),
            (MESSAGES[:2]+[{"event":"BLOCK_IO_ERROR"}]+MESSAGES[2:],0,b""),
            (MESSAGES[:-1]+[{"event":"SHUTDOWN","data":{"guest":False,"reason":"host-qmp-quit"}}],0,b""),
            (MESSAGES[:-1]+[{"error":{"desc":"PRIVATE"}}]+MESSAGES[-1:],0,b""),
            (MESSAGES[:2]+[MESSAGES[0]]+MESSAGES[2:],0,b""),
        ]:
            with self.assertRaises((a.Rejected,self.plasma.Failure)):
                a.monitor(self.plasma.base,qmp(*msg),rc,err)

    def test_read_nofollow_and_bounded(self):
        with tempfile.TemporaryDirectory() as t:
            root=Path(t)
            data=root/"input"
            data.write_bytes(b"x"*31)
            self.assertEqual(len(a.bounded(data,32)),31)
            with self.assertRaises(a.Rejected): a.bounded(data,31)
            link=root/"link"
            link.symlink_to(data)
            with self.assertRaises(OSError): a.bounded(link,32)
            copy=root/"copy"
            copy.hardlink_to(data)
            with self.assertRaises(a.Rejected): a.bounded(data,32,a.os.geteuid())

    def test_public_cli_output_no_argument_default(self):
        out=io.StringIO()
        with contextlib.redirect_stdout(out),patch.object(a,"verify") as verify:
            a.main(["--preflight"])
            with self.assertRaises(a.Rejected): a.main([])
            verify.assert_not_called()
        self.assertEqual(out.getvalue(),"PASS STATIC_TIMER_OVERLAY 42752 NO_VM\n")


if __name__=="__main__":
    unittest.main()


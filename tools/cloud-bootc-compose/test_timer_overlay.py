"""Does not boot QEMU or run any actual systemd unit."""
import base64
import errno
import contextlib
import io
import json
from pathlib import Path
import os
import pty
import re
import subprocess
import sys
import tempfile
import types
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
            fields=[args[i+1] for i,v in enumerate(args) if v == "-smbios"]
            self.assertEqual(size,6+sum(len(f.removeprefix("type=11,value="))+1 for f in fields))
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

    def pty_run(self, code, preceding=b""):
        master,slave=pty.openpty()
        try:
            try:
                if preceding:
                    self.assertEqual(os.write(slave,preceding),len(preceding))
                result=subprocess.run([sys.executable,"-I","-B","-"],input=code.encode(),
                                      stdout=slave,stderr=subprocess.PIPE,timeout=5)
            finally:
                os.close(slave)
            blocks=[]
            while True:
                try:
                    data=os.read(master,4096)
                except OSError as exc:
                    if exc.errno==errno.EIO: break
                    raise
                if not data: break
                blocks.append(data)
            return result.returncode,b"".join(blocks),result.stderr
        finally:
            os.close(master)

    def test_pty_envelope_auth_and_truncation(self):
        args=["dummy","--test-only",NONCE]
        code=a.envelope(b"print('PARTIAL',flush=True)",args)
        begin=f"\r\nDUSK-WATCH:{NONCE}:BEGIN\r\n".encode()
        ready=f"\r\nDUSK-WATCH:{NONCE}:READY\r\n".encode()
        reject=f"\r\nDUSK-WATCH:{NONCE}:REJECT\r\n".encode()
        pre=b"undelimited tty note"
        setup=b"\r\n".join(self.markers()[:8])+b"\r\n"
        self.assertEqual(self.pty_run(code,pre),(0,pre+begin+b"PARTIAL\r\n"+ready,b""))
        self.assertEqual(a.transcript(setup+pre+begin+b"PARTIAL\r\n"+ready,NONCE),"USER_MANAGER")
        self.assertEqual(a.transcript(setup+pre+begin[2:]+b"PARTIAL\r\n"+ready,NONCE),"SERIAL_WATCHER")
        hashed=a.hashlib.sha256(b"print('PARTIAL',flush=True)").hexdigest()
        zchunk=base64.b64encode(a.zlib.compress(b"print('PARTIAL',flush=True)",9)).decode()
        for mutated in (code.replace(hashed,"0"*64),code.replace(zchunk,"!"),
                        code.replace(zchunk,"dXNlLW5laXRoZXI="),
                        a.envelope(b"raise RuntimeError('PRIVATE')",args),
                        a.envelope(b"sys.exit('PRIVATE')",args)):
            self.assertEqual(self.pty_run(mutated,pre),(1,pre+begin+reject,b""))
            self.assertEqual(a.transcript(setup+pre+begin+reject,NONCE),"WATCHER")
        with self.assertRaises(a.Rejected):
            a.envelope(b"x"*20001,args)
        with self.assertRaises(a.Rejected):
            a.arguments(self.plasma,a.os.urandom(19000),a.os.urandom(19000),"tcg",NONCE)

    def test_pty_probe_fixture_build_read_failure_is_sealed(self):
        code=a.envelope(b"print('SHOULD_NOT_EXECUTE')",["dummy","--test-only",NONCE,*a.ASSETS],
                        check_build=True)
        # Synthetic fault injection. This avoids reading anything on the actual host.
        code=code.replace("with open('/usr/lib/ai-linux-os/BUILD-INFO.json','rb') as m:",
                          "raise OSError('PRIVATE');\n    with open('/dev/null','rb') as m:")
        begin=f"\r\nDUSK-PROBE:{NONCE}:BEGIN\r\n".encode()
        reject=f"\r\nDUSK-PROBE:{NONCE}:REJECT\r\n".encode()
        self.assertEqual(self.pty_run(code),(1,begin+reject,b""))
        prefix=b"\n".join(self.markers()[:10])+b"\n"
        self.assertEqual(a.transcript(prefix+begin+reject,NONCE),"USER_MANAGER")
        notty=subprocess.run([sys.executable,"-I","-B","-"],input=code.encode(),
                             capture_output=True,timeout=5)
        self.assertNotEqual(notty.returncode,0)
        self.assertEqual(notty.stdout,b"")

    @staticmethod
    def markers():
        return ([f"DUSKDESK:{NONCE}:{s}".encode() for s in a.SETUP]+
                [f"DUSK-WATCH:{NONCE}:{s}".encode() for s in a.WATCH]+
                [f"DUSK-PROBE:{NONCE}:BEGIN".encode()]+
                [f"DUSK-TIMER:{NONCE}:{s}".encode() for s in a.TIMER]+
                [f"DUSK-PROBE:{NONCE}:VERIFIED".encode()])

    def test_exact_markers_reject_spoofs_truncation_extras(self):
        stages=self.markers()
        exact=b"\r\n".join(stages)+b"\r\n"
        a.markers(b"firmware note\n"+exact,NONCE)
        for raw in [exact.rstrip(),exact+stages[-1]+b"\n",exact.replace(stages[4],b""),exact.replace(
                    stages[-2],stages[-1]),exact.replace(NONCE.encode(),b"b"*32),
                    exact+b"BLOCKED PRIVATE\n",exact.replace(stages[1],stages[1]+b"\xff"),
                    exact+b"\0"*65536,exact.replace(stages[7],b"spoof "+stages[7])]:
            with self.assertRaises(a.Rejected): a.markers(raw,NONCE)

    def test_each_bounded_prefix_is_a_diagnostic_never_a_pass(self):
        stages=self.markers()
        expected=(["BOOT_SETUP"]*8+["WATCHER"]*2+["USER_MANAGER"]*2+
                  ["ADMISSION","SEED","FIRST_EPOCH","SECOND_EPOCH","CLEANUP","CLEANUP","CLEANUP"])
        self.assertEqual(len(expected),len(stages))
        for count,label in enumerate(expected):
            with self.subTest(count=count,label=label):
                prefix=b"\n".join(stages[:count])+b"\n"
                self.assertEqual(a.transcript(prefix,NONCE),label)
                self.assertEqual(a.transcript(prefix+b"DUSK-WATCH:PARTIAL",NONCE),label)
                with self.assertRaisesRegex(a.Rejected,"^"+label+"$"):
                    a.markers(prefix,NONCE)
        self.assertEqual(a.transcript(b"\n".join(stages)+b"\n",NONCE),"COMPLETE")

    def test_watcher_and_probe_rejects_are_nonce_bound(self):
        stages=self.markers()
        reject=lambda p: f"{p}:{NONCE}:REJECT".encode()
        self.assertEqual(a.transcript(b"\n".join(stages[:9]+[reject("DUSK-WATCH")])+b"\n",NONCE),"WATCHER")
        self.assertEqual(a.transcript(b"\n".join(stages[:13]+[reject("DUSK-PROBE")])+b"\n",NONCE),"SEED")
        for line in (reject("DUSK-PROBE").replace(NONCE.encode(),b"b"*32),
                     reject("DUSK-PROBE")+b" PRIVATE",reject("DUSK-PROBE")+b"\0",
                     b"DUSK-WATCH:"+NONCE.encode()+b":REJECT",b"DUSK-TIMER:evil"):
            self.assertEqual(a.transcript(b"\n".join(stages[:13]+[line])+b"\n",NONCE),"SERIAL_PROBE")

    def test_probe_diag_is_failure_only_bound_to_stage_no_raw_reasons(self):
        stages=self.markers()
        emit=lambda phase,reason: f"DUSK-TIMER-DIAG:{NONCE}:{phase}:{reason}".encode()
        reject=f"DUSK-PROBE:{NONCE}:REJECT".encode()
        for phase,reason,count,label in [
            ("USER_MANAGER","USER_BUS",11,"USER_MANAGER"),("TIMER_ADMISSION","INSTALLED_UNIT_SHAPE",12,"ADMISSION_UNIT_SHAPE"),
            ("SEED","SEED_STATE",13,"SEED"),("FIRST_AUDIT","FIRST_TIMER_POST",14,"FIRST_EPOCH"),
            ("SECOND_EPOCH","TIMER_EDGE_MISSING",15,"SECOND_EPOCH"),
            ("CLEANUP","CLEAN_SQLITE_STATE",13,"CLEANUP"),("FINAL_IDENTITY","SAME_MANAGER_ENFORCING",17,"CLEANUP"),
        ]:
            msg=emit(phase,reason)
            body=b"\n".join(stages[:count]+[msg,reject])+b"\n"
            with self.assertRaisesRegex(a.Rejected,"^"+label+"$"):
                a.markers(body,NONCE)
            for extra in ([msg],[msg,msg,reject],[msg,reject,stages[-1]],
                          [emit("UNTRUSTED","USER_BUS"),reject],
                          [emit(phase,"PRIVATE_PATH"),reject],
                          [msg.replace(NONCE.encode(),b"c"*32),reject]):
                bad=b"\n".join(stages[:count]+extra)+b"\n"
                with self.assertRaisesRegex(a.Rejected,"^SERIAL_PROBE$"):
                    a.markers(bad,NONCE)

    def test_admission_detail_needs_exact_terminal_rejection(self):
        stages = self.markers()
        prefix = b"\n".join(stages[:12])+b"\n"
        diag = f"DUSK-TIMER-DIAG:{NONCE}:TIMER_ADMISSION:".encode()
        reject = f"DUSK-PROBE:{NONCE}:REJECT\n".encode()
        cases = (
            ("INSTALLED_UNIT_SHAPE", "ADMISSION_UNIT_SHAPE"),
            ("TIMER_OWNS_SERVICE", "ADMISSION_UNIT_LINK"),
            ("TIMER_LINK_TARGET", "ADMISSION_UNIT_LINK_TARGET"),
            ("TIMER_LINK_TRIGGERED_BY", "ADMISSION_UNIT_LINK_TRIGGERED_BY"),
            ("TIMER_LINK_TYPE", "ADMISSION_UNIT_LINK_TYPE"),
            ("TIMER_LINK_RESTART", "ADMISSION_UNIT_LINK_RESTART"),
            ("SYSTEMD_PROPERTIES", "ADMISSION_PROPERTY_SHAPE"),
            ("TYPED_SYSTEMD_PROPERTIES", "ADMISSION_TYPED_SHAPE"),
            ("OFF_BY_DEFAULT", "ADMISSION_DEFAULT_OFF"),
            ("WORKBENCH_ACTIVE", "ADMISSION_WORKBENCH_OPEN"),
            ("QUERY_FAILED", "ADMISSION_QUERY_FAILED"),
            ("QUERY_TIMEOUT", "ADMISSION_QUERY_TIMEOUT"),
        )
        for reason,label in cases:
            with self.subTest(reason=reason):
                body = diag+reason.encode()+b"\n"
                exact = prefix+body+reject
                self.assertIn(label,a.LABELS)
                with self.assertRaisesRegex(a.Rejected,"^"+label+"$"):
                    a.markers(exact,NONCE)
                with self.assertRaisesRegex(a.Rejected,"^ADMISSION$"):
                    a.markers(exact+b"incomplete tail",NONCE)
                for invalid in (prefix+body, prefix+body+reject[:-1],
                                prefix+body+body+reject,
                                exact.replace(b"TIMER_ADMISSION",b"PINNED_UNITS"),
                                exact.replace(b"REJECT",b"REJECT EXTRA")):
                    with self.assertRaisesRegex(a.Rejected,"^SERIAL_PROBE$"):
                        a.markers(invalid,NONCE)
        for ordinary in (prefix, prefix+reject, prefix+diag+b"INPUT_UNAVAILABLE\n"+reject):
            with self.assertRaisesRegex(a.Rejected,"^ADMISSION$"):
                a.markers(ordinary,NONCE)

    def test_wire_rejection_stages_are_distinct_and_never_pass(self):
        stages=self.markers()
        for n,label in ((3,"SERIAL_SETUP"),(8,"SERIAL_WATCHER"),(11,"SERIAL_PROBE")):
            row=b"DUSK-PROBE:"+NONCE.encode()+b":unexpected"
            raw=b"\n".join(stages[:n]+[row])+b"\n"
            self.assertEqual(a.transcript(raw,NONCE),label)
            with self.assertRaisesRegex(a.Rejected,"^"+label+"$"):
                a.markers(raw,NONCE)

    def test_only_fixed_blocked_stdout_no_stderr(self):
        r=subprocess.run([sys.executable,"-I","-B",str(Path(__file__).with_name("timer_overlay.py")),"INVALID"],capture_output=True,check=False)
        self.assertEqual((r.returncode,r.stdout,r.stderr),(1,b"BLOCKED TIMER_HOST\n",b""))

    def test_guest_exact_relationships_without_loading_or_starting_units(self):
        guest = types.ModuleType("_pinned_guest_timer_contract")
        with patch.dict(sys.modules,{guest.__name__:guest}):
            exec(compile(self.probe,"<pinned-timer-guest>","exec"),vars(guest))
        manager = object.__new__(guest.Manager)
        timer,service = guest.TIMER,guest.SERVICE
        baseline = {"TriggeredBy":timer,"Type":"oneshot","Restart":"no"}
        shapes = ("LoadState","FragmentPath","DropInPaths")
        setup = [(timer,shapes),(service,shapes),(timer,("Unit",))]
        direct = (service,("TriggeredBy","Type","Restart"))
        rows = (
            ({"Unit":service}, baseline, None, True),
            ({"Unit":"other.service"}, baseline, "TIMER_LINK_TARGET", False),
            ({"Unit":service,"Extra":""}, baseline, "TIMER_OWNS_SERVICE", False),
            ({"Unit":service}, {**baseline,"TriggeredBy":""}, "TIMER_LINK_TRIGGERED_BY", True),
            ({"Unit":service}, {**baseline,"TriggeredBy":timer+" other.timer","Type":"simple"}, "TIMER_LINK_TRIGGERED_BY", True),
            ({"Unit":service}, {**baseline,"Type":"simple"}, "TIMER_LINK_TYPE", True),
            ({"Unit":service}, {**baseline,"Restart":"always"}, "TIMER_LINK_RESTART", True),
            ({"Unit":service}, {**baseline,"Extra":""}, "TIMER_OWNS_SERVICE", True),
            ({"Unit":service}, None, "QUERY_FAILED", True),
        )
        for forward,reverse,reason,reaches_service in rows:
            calls = []
            def show(unit,*keys):
                calls.append((unit,keys))
                if keys == shapes:
                    return {"LoadState":"loaded","FragmentPath":str(guest.UNITS/unit),"DropInPaths":""}
                if keys == ("Unit",):
                    return forward
                if reverse is None:
                    raise subprocess.CalledProcessError(1,["/synthetic/systemctl"])
                return reverse
            manager.show = show
            with self.subTest(reason=reason):
                if reason is None:
                    manager.package_shape()
                else:
                    with self.assertRaises((guest.Blocked,subprocess.CalledProcessError)) as accepted:
                        manager.package_shape()
                    self.assertEqual(guest.quiet_reason(accepted.exception),reason)
                self.assertEqual(calls,setup+([direct] if reaches_service else []))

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
        m=re.fullmatch(r"PASS STATIC_TIMER_OVERLAY ([1-9][0-9]{0,4}) NO_VM\n",out.getvalue())
        self.assertIsNotNone(m)
        self.assertLessEqual(int(m[1]),a.FIRMWARE)


if __name__=="__main__":
    unittest.main()

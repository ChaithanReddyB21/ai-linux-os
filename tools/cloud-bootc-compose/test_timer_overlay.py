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
            ("SEED","SEED_STATE",13,"SEED"),("FIRST_AUDIT","FIRST_TIMER_POST",14,"FIRST_EPOCH_SQLITE_ROWS"),
            ("ENABLE","TIMER_LINK_TRIGGERED_BY",14,"FIRST_EPOCH_LINK_TRIGGERED_BY"),
            ("ENABLE","TIMED_UNIT_FAILED",14,"FIRST_EPOCH_LINK_STATE"),
            ("SECOND_EPOCH","TIMER_EDGE_MISSING",15,"SECOND_EPOCH_EDGE_MISSING"),
            ("CLEANUP","CLEAN_SQLITE_STATE",13,"CLEANUP_DATABASE"),
            ("FINAL_IDENTITY","SAME_MANAGER_ENFORCING",17,"CLEANUP_IDENTITY"),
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

    def test_first_epoch_requires_seeded_prefix_and_terminal_rejection(self):
        guest=self.pinned_guest()
        stages=self.markers()
        prefix=b"\n".join(stages[:14])+b"\n"
        reject=f"DUSK-PROBE:{NONCE}:REJECT\n".encode()
        cases=(
            ("CONSENT", "INPUT_UNAVAILABLE", "CONSENT_IO"),
            ("CONSENT", "REALTIME_STEPPED", "CLOCK"),
            ("ENABLE", "QUERY_FAILED", "ENABLE_QUERY_FAILED"),
            ("ENABLE", "QUERY_TIMEOUT", "ENABLE_QUERY_TIMEOUT"),
            ("ENABLE", "INPUT_UNAVAILABLE", "ENABLE_IO"),
            ("ENABLE", "TIMED_UNIT_FAILED", "LINK_STATE"),
            ("ENABLE", "TIMER_LINK_TARGET", "LINK_TARGET"),
            ("ENABLE", "TIMER_LINK_TRIGGERED_BY", "LINK_TRIGGERED_BY"),
            ("ENABLE", "TIMER_LINK_TYPE", "LINK_TYPE"),
            ("ENABLE", "TIMER_LINK_RESTART", "LINK_RESTART"),
            ("ENABLE", "TIMER_OWNS_SERVICE", "LINK_SHAPE"),
            ("ENABLE", "SYSTEMD_PROPERTIES", "LINK_SHAPE"),
            ("ACT", "QUERY_FAILED", "ENABLE_QUERY_FAILED"),
            ("RELOAD", "QUERY_FAILED", "ENABLE_QUERY_FAILED"),
            ("START", "QUERY_FAILED", "ENABLE_QUERY_FAILED"),
            ("ACT", "INPUT_UNAVAILABLE", "ENABLE_IO"),
            ("RELOAD", "INPUT_UNAVAILABLE", "ENABLE_IO"),
            ("START", "INPUT_UNAVAILABLE", "ENABLE_IO"),
            ("FWD", "QUERY_FAILED", "ENABLE_QUERY_FAILED"),
            ("FWD", "INPUT_UNAVAILABLE", "ENABLE_IO"),
            ("FWD", "TIMED_UNIT_FAILED", "LINK_STATE"),
            ("FWD", "TIMER_LINK_TARGET", "LINK_TARGET"),
            ("FWD", "TIMER_OWNS_SERVICE", "LINK_SHAPE"),
            ("FWD", "SYSTEMD_PROPERTIES", "LINK_SHAPE"),
            ("REV", "QUERY_FAILED", "ENABLE_QUERY_FAILED"),
            ("REV", "INPUT_UNAVAILABLE", "ENABLE_IO"),
            ("REV", "TIMER_LINK_TRIGGERED_BY", "LINK_TRIGGERED_BY"),
            ("REV", "TIMER_LINK_TYPE", "LINK_TYPE"),
            ("REV", "TIMER_LINK_RESTART", "LINK_RESTART"),
            ("REV", "TIMER_OWNS_SERVICE", "LINK_SHAPE"),
            ("REV", "SYSTEMD_PROPERTIES", "LINK_SHAPE"),
            ("ACT", "QUERY_TIMEOUT", "ENABLE_COMMAND_TIMEOUT"),
            ("RELOAD", "QUERY_TIMEOUT", "ENABLE_RELOAD_TIMEOUT"),
            ("START", "QUERY_TIMEOUT", "ENABLE_START_TIMEOUT"),
            ("FWD", "QUERY_TIMEOUT", "ENABLE_TIMER_READBACK_TIMEOUT"),
            ("REV", "QUERY_TIMEOUT", "ENABLE_SERVICE_READBACK_TIMEOUT"),
            ("FIRST_EPOCH", "QUERY_FAILED", "WAIT_QUERY_FAILED"),
            ("FIRST_EPOCH", "QUERY_TIMEOUT", "WAIT_QUERY_TIMEOUT"),
            ("FIRST_EPOCH", "SYSTEMD_PROPERTIES", "WAIT_SHAPE"),
            ("FIRST_EPOCH", "TYPED_SYSTEMD_PROPERTIES", "WAIT_SHAPE"),
            ("FIRST_EPOCH", "INPUT_UNAVAILABLE", "WAIT_IO"),
            ("FIRST_EPOCH", "TIMER_EDGE_MISSING", "EDGE_MISSING"),
            ("FIRST_EPOCH", "SERVICE_EXIT_MISSING", "SERVICE_EXIT_MISSING"),
            ("FIRST_EPOCH", "TIMED_UNIT_FAILED", "SERVICE_FAILED"),
            ("FIRST_EPOCH", "SERVICE_CONDITION", "SERVICE_CONDITION"),
            ("FIRST_EPOCH", "SERVICE_TIMEOUT", "SERVICE_TIMEOUT"),
            ("FIRST_EPOCH", "SERVICE_ABNORMAL_EXIT", "SERVICE_ABNORMAL_EXIT"),
            ("FIRST_EPOCH", "SERVICE_EXIT_NONZERO", "SERVICE_EXIT_NONZERO"),
            ("FIRST_EPOCH", "SERVICE_RECEIPT_OTHER", "SERVICE_RECEIPT_OTHER"),
            ("FIRST_EPOCH", "WORKBENCH_ACTIVE", "WORKBENCH_OPEN"),
            ("FIRST_EPOCH", "REALTIME_STEPPED", "CLOCK"),
            ("FIRST_AUDIT", "SQLITE_INTEGRITY", "SQLITE_INTEGRITY"),
            ("FIRST_AUDIT", "FIRST_TIMER_POST", "SQLITE_ROWS"),
            ("FIRST_AUDIT", "UNCLASSIFIED", "AUDIT_ERROR"),
        )
        self.assertEqual(a.FIRST_DETAIL,{(p,r):"FIRST_EPOCH_"+v for p,r,v in cases})
        for phase,reason,suffix in cases:
            with self.subTest(phase=phase,reason=reason):
                output=io.StringIO()
                with contextlib.redirect_stdout(output):
                    guest.emit_diagnostic(NONCE,phase,guest.Blocked(reason))
                row=output.getvalue().encode("ascii")
                self.assertEqual(row,f"DUSK-TIMER-DIAG:{NONCE}:{phase}:{reason}\n".encode())
                exact=prefix+row+reject
                label="FIRST_EPOCH_"+suffix
                self.assertIn(label,a.LABELS)
                for valid in (exact,exact.replace(b"\n",b"\r\n")):
                    with self.assertRaisesRegex(a.Rejected,"^"+label+"$"):
                        a.markers(valid,NONCE)
                for invalid in (prefix+row, exact[:-1], prefix+row+row+reject,
                                exact+reject, exact+stages[-1]+b"\n", exact+b"tail",
                                exact.replace(stages[13]+b"\n",b""),
                                prefix+stages[14]+b"\n"+row+reject,
                                exact.replace(row,row.replace(NONCE.encode(),b"b"*32)),
                                exact.replace(reject,reject.replace(NONCE.encode(),b"c"*32)),
                                exact.replace(row,row[:-1]+b":PRIVATE\n")):
                    with self.assertRaisesRegex(a.Rejected,"^(SERIAL_PROBE|FIRST_EPOCH)$"):
                        a.markers(invalid,NONCE)
        for pair in ("CONSENT:QUERY_FAILED","ENABLE:FIRST_TIMER_POST",
                     "FIRST_EPOCH:TIMER_LINK_TARGET","FIRST_AUDIT:TIMED_UNIT_FAILED"):
            misplaced=f"DUSK-TIMER-DIAG:{NONCE}:{pair}\n".encode()
            with self.assertRaisesRegex(a.Rejected,"^FIRST_EPOCH$"):
                a.markers(prefix+misplaced+reject,NONCE)

    def test_second_details_require_first_audit_and_exact_terminal_rejection(self):
        stages=self.markers()
        guest=self.pinned_guest()
        reject=f"DUSK-PROBE:{NONCE}:REJECT\n".encode()
        cases=(
            ("SECOND_EPOCH","TIMER_EDGE_MISSING","EDGE_MISSING"),
            ("SECOND_EPOCH","SERVICE_EXIT_MISSING","SERVICE_EXIT_MISSING"),
            ("SECOND_EPOCH","QUERY_TIMEOUT","WAIT_QUERY_TIMEOUT"),
            ("SECOND_EPOCH","QUERY_FAILED","WAIT_QUERY_FAILED"),
            ("SECOND_EPOCH","SYSTEMD_PROPERTIES","WAIT_SHAPE"),
            ("SECOND_EPOCH","TYPED_SYSTEMD_PROPERTIES","WAIT_SHAPE"),
            ("SECOND_EPOCH","INPUT_UNAVAILABLE","WAIT_IO"),
            ("SECOND_EPOCH","NOT_MINUTELY","INTERVAL"),
            ("SECOND_EPOCH","REALTIME_STEPPED","CLOCK"),
            ("SECOND_EPOCH","WORKBENCH_ACTIVE","WORKBENCH_OPEN"),
            ("SECOND_EPOCH","SERVICE_CONDITION","SERVICE_CONDITION"),
            ("SECOND_EPOCH","SERVICE_TIMEOUT","SERVICE_TIMEOUT"),
            ("SECOND_EPOCH","SERVICE_ABNORMAL_EXIT","SERVICE_ABNORMAL_EXIT"),
            ("SECOND_EPOCH","SERVICE_EXIT_NONZERO","SERVICE_EXIT_NONZERO"),
            ("SECOND_EPOCH","SERVICE_RECEIPT_OTHER","SERVICE_RECEIPT_OTHER"),
            ("SECOND_AUDIT","SQLITE_INTEGRITY","SQLITE_INTEGRITY"),
            ("SECOND_AUDIT","SECOND_TIMER_DUPLICATE","SQLITE_ROWS"),
            ("SECOND_AUDIT","UNCLASSIFIED","AUDIT_ERROR"),
        )
        self.assertEqual(a.SECOND_DETAIL,{(p,r):"SECOND_EPOCH_"+s for p,r,s in cases})
        for phase,reason,suffix in cases:
            label="SECOND_EPOCH_"+suffix
            self.assertIn(label,a.LABELS)
            diagnostic=io.StringIO()
            with contextlib.redirect_stdout(diagnostic):
                guest.emit_diagnostic(NONCE,phase,guest.Blocked(reason))
            row=diagnostic.getvalue().encode("ascii")
            self.assertEqual(row,f"DUSK-TIMER-DIAG:{NONCE}:{phase}:{reason}\n".encode())
            for n in range(len(stages)+1):
                prefix=b"".join(stage+b"\n" for stage in stages[:n])
                exact=prefix+row+reject
                for raw in (exact,exact.replace(b"\n",b"\r\n"),prefix+row,exact+b"tail",
                            exact[:-1],exact+reject,prefix+row+row+reject,
                            exact.replace(row,row.replace(NONCE.encode(),b"b"*32)),
                            exact.replace(reject,reject.replace(NONCE.encode(),b"c"*32))):
                    with self.subTest(phase=phase,reason=reason,n=n),self.assertRaises(a.Rejected) as got:
                        a.markers(raw,NONCE)
                    self.assertEqual(got.exception.args==(label,),
                                     n==15 and raw in (exact,exact.replace(b"\n",b"\r\n")))
        prefix=b"\n".join(stages[:15])+b"\n"
        self.assertEqual(a.transcript(prefix+reject,NONCE),"SECOND_EPOCH")
        for phase,reason in (("SECOND_AUDIT","WORKBENCH_ACTIVE"),("SECOND_EPOCH","SQLITE_INTEGRITY")):
            row=f"DUSK-TIMER-DIAG:{NONCE}:{phase}:{reason}\n".encode()
            self.assertEqual(a.transcript(prefix+row+reject,NONCE),"SECOND_EPOCH")

    def test_cleanup_detail_is_terminal_bounded_and_failure_only(self):
        guest=self.pinned_guest()
        stages=self.markers()
        reject=f"DUSK-PROBE:{NONCE}:REJECT\n".encode()
        diag=f"DUSK-TIMER-DIAG:{NONCE}:CLEANUP:".encode()
        for reason,label in (
            ("CLEAN_REVOKE","CLEANUP_REVOKE"),
            ("CLEAN_TIMER_STOP","CLEANUP_DISABLE"),
            ("CLEAN_DISABLE","CLEANUP_DISABLE"),
            ("CLEAN_STOP","CLEANUP_STOP"),
            ("CLEAN_TIMER","CLEANUP_TIMER_STATE"),
            ("CLEAN_SERVICE","CLEANUP_SERVICE_STATE"),
            ("CLEAN_TIMER_STAMP","CLEANUP_STAMP_SHAPE"),
            ("CLEAN_STAMP","CLEANUP_STAMP_COMMAND"),
            ("CLEAN_STAMP_LEFT","CLEANUP_STAMP_REMAINS"),
            ("CLEAN_EXTRA","CLEANUP_EXTRA_STATE"),
            ("CLEAN_SQLITE_STATE","CLEANUP_DATABASE"),
            ("CLEAN_PRIVATE_STATE","CLEANUP_NOT_EMPTY"),
            ("SYSTEMD_PROPERTIES","CLEANUP_PROPERTY_SHAPE"),
            ("QUERY_FAILED","CLEANUP_QUERY_FAILED"),
            ("QUERY_TIMEOUT","CLEANUP_QUERY_TIMEOUT"),
            ("INPUT_UNAVAILABLE","CLEANUP_IO"),
        ):
            self.assertIn(reason,guest.DIAG_REASONS)
            self.assertIn(label,a.LABELS)
            for n in (14,15,16):
                with self.subTest(reason=reason,n=n):
                    prefix=b"\n".join(stages[:n])+b"\n"
                    row=diag+reason.encode()+b"\n"
                    exact=prefix+row+reject
                    with self.assertRaisesRegex(a.Rejected,"^"+label+"$"):
                        a.markers(exact,NONCE)
                    for invalid in (prefix+row,prefix+row+row+reject,exact[:-1],
                                    exact+b"tail",exact+reject,exact+stages[-1]+b"\n",
                                    exact.replace(b"REJECT",b"REJECT EXTRA"),
                                    exact.replace(row,diag+b"PRIVATE\n"),
                                    exact.replace(row,row.replace(NONCE.encode(),b"c"*32)),
                                    exact.replace(reject,reject.replace(NONCE.encode(),b"b"*32)),
                                    b"\n".join(stages[:12])+b"\n"+row+reject,
                                    b"\n".join(stages[:17])+b"\n"+row+reject):
                        with self.assertRaises(a.Rejected) as caught:
                            a.markers(invalid,NONCE)
                        self.assertIn(caught.exception.args[0],("SERIAL_PROBE","CLEANUP"))
        late=b"\n".join(stages[:17])+b"\n"
        for tail in (late,late+reject,late+diag+b"CLEAN_TIMER\n"+reject):
            self.assertEqual(a.transcript(tail,NONCE),"CLEANUP")
        early=b"\n".join(stages[:13])+b"\n"
        self.assertEqual(a.transcript(early+diag+b"CLEAN_DISABLE\n"+reject,NONCE),"SERIAL_PROBE")

    def test_cleanup_timeout_requires_both_audits_and_terminal_rejection(self):
        guest=self.pinned_guest()
        stages=self.markers()
        reject=f"DUSK-PROBE:{NONCE}:REJECT\n".encode()
        cases={
            "CLEAN_TIMER_STOP_Q":"CLEANUP_TIMER_STOP_TIMEOUT",
            "CLEAN_STOP_Q":"CLEANUP_SERVICE_STOP_TIMEOUT",
            "CLEAN_DISABLE_Q":"CLEANUP_DISABLE_TIMEOUT",
            "CLEAN_RELOAD_Q":"CLEANUP_RELOAD_TIMEOUT",
            "CLEAN_TIMER_Q":"CLEANUP_TIMER_READBACK_TIMEOUT",
            "CLEAN_SERVICE_Q":"CLEANUP_SERVICE_READBACK_TIMEOUT",
            "CLEAN_STAMP_Q":"CLEANUP_STAMP_CLEAN_TIMEOUT",
        }
        self.assertEqual(cases,a.CLEANUP_TIMEOUT)
        for reason,label in cases.items():
            self.assertIn(reason,guest.DIAG_REASONS)
            self.assertIn(label,a.LABELS)
            stream=io.StringIO()
            with contextlib.redirect_stdout(stream):
                guest.emit_diagnostic(NONCE,"CLEANUP",guest.Blocked(reason))
            row=stream.getvalue().encode()
            for i in range(len(stages)+1):
                prefix=b"".join(stage+b"\n" for stage in stages[:i])
                exact=prefix+row+reject
                for raw in (exact,prefix+row,exact+b"tail",exact+reject,
                            exact.replace(row,row.replace(NONCE.encode(),b"c"*32))):
                    with self.subTest(reason=reason,i=i),self.assertRaises(a.Rejected) as caught:
                        a.markers(raw,NONCE)
                    self.assertEqual(caught.exception.args==(label,),i==16 and raw==exact)

    def test_enable_timeout_is_attributed_to_each_actual_command(self):
        guest=self.pinned_guest()
        timer,service=guest.TIMER,guest.SERVICE
        commands=(
            [*guest.CTL,"enable","--no-reload",timer],
            [*guest.CTL,"daemon-reload"],
            [*guest.CTL,"start",timer],
            [*guest.CTL,"show","--all",timer,"--property=Unit",
             "--property=ActiveState","--property=UnitFileState","--property=SubState"],
            [*guest.CTL,"show","--all",service,"--property=TriggeredBy",
             "--property=Type","--property=Restart"],
        )
        replies=(b"",b"",b"",f"Unit={service}\nActiveState=active\nUnitFileState=enabled\nSubState=waiting\n".encode(),
                 f"TriggeredBy={timer}\nType=oneshot\nRestart=no\n".encode())
        boundaries=(
            ("ACT","FIRST_EPOCH_ENABLE_COMMAND_TIMEOUT"),
            ("RELOAD","FIRST_EPOCH_ENABLE_RELOAD_TIMEOUT"),
            ("START","FIRST_EPOCH_ENABLE_START_TIMEOUT"),
            ("FWD","FIRST_EPOCH_ENABLE_TIMER_READBACK_TIMEOUT"),
            ("REV","FIRST_EPOCH_ENABLE_SERVICE_READBACK_TIMEOUT"),
        )
        for failed,(phase,label) in enumerate(boundaries):
            with self.subTest(phase=phase), tempfile.TemporaryDirectory() as tmp:
                root=Path(tmp)
                manager=guest.Manager((os.geteuid(),None,None,None,root,root))
                calls=[]
                phases=[]
                error=subprocess.TimeoutExpired(commands[failed],10,output=b"PRIVATE")
                def run(argv,*,timeout,check,env,stdout,stderr):
                    i=len(calls)
                    self.assertEqual(argv,commands[i])
                    self.assertEqual(phases[-1],boundaries[i][0])
                    self.assertEqual((timeout,check,env,stdout,stderr),
                                     (20 if i==1 else 10,True,manager.env,subprocess.PIPE,subprocess.DEVNULL))
                    calls.append(argv)
                    if i==failed:
                        raise error
                    return subprocess.CompletedProcess(argv,0,replies[i])
                with patch.object(guest.subprocess,"run",side_effect=run), self.assertRaises(subprocess.TimeoutExpired) as caught:
                    manager.turn_on(d=phases.append,clock=lambda:0)
                    manager.check_link(pre=False,d=phases.append)
                self.assertIs(caught.exception,error)
                self.assertEqual(calls,list(commands[:failed+1]))
                buf=io.StringIO()
                with contextlib.redirect_stdout(buf):
                    guest.emit_diagnostic(NONCE,phases[-1],caught.exception)
                row=buf.getvalue().encode("ascii")
                self.assertEqual(row,f"DUSK-TIMER-DIAG:{NONCE}:{phase}:QUERY_TIMEOUT\n".encode())
                transcript=b"\n".join(self.markers()[:14])+b"\n"+row+f"DUSK-PROBE:{NONCE}:REJECT\n".encode()
                with self.assertRaisesRegex(a.Rejected,"^"+label+"$"):
                    a.markers(transcript,NONCE)

    def test_reload_uses_only_unspent_enable_time(self):
        guest=self.pinned_guest()
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            manager=guest.Manager((os.geteuid(),None,None,None,root,root))
            for durations,expected_caps,failed in (
                    ((1,15,1),(10,19,10),None),   # Slow reload, spare enable time.
                    ((9,5,1),(10,11,10),None),
                    ((10,0,0),(10,),"ACT"),       # Ambiguous late returns fail closed.
                    ((9,11,0),(10,11),"RELOAD"),
                    ((1,1,11),(10,19,10),"START")):
                with self.subTest(durations=durations):
                    now=[100.0]
                    phases,caps=[],[]
                    def run(argv,*,timeout,**_):
                        caps.append(timeout)
                        now[0]+=durations[len(caps)-1]
                        return subprocess.CompletedProcess(argv,0,b"")
                    with patch.object(guest.subprocess,"run",side_effect=run):
                        if failed:
                            with self.assertRaises(subprocess.TimeoutExpired):
                                manager.turn_on(d=phases.append,clock=lambda:now[0])
                            self.assertEqual(phases[-1],failed)
                        else:
                            manager.turn_on(d=phases.append,clock=lambda:now[0])
                            self.assertEqual(phases,["ACT","RELOAD","START"])
                    self.assertEqual(tuple(caps),expected_caps)

    def test_split_activation_with_two_real_waits_and_revocation(self):
        guest=self.pinned_guest()
        timer,service=guest.TIMER,guest.SERVICE
        start=[("enable","--no-reload",timer),("daemon-reload",),("start",timer)]
        stop=[("stop",timer),("stop",service),("disable","--no-reload",timer),("daemon-reload",)]
        wall=guest.datetime(2026,1,1,0,6,tzinfo=guest.UTC)
        due=wall-guest.timedelta(minutes=5)
        stamp,after=guest.utc_stamp(due),guest.utc_stamp(due+guest.timedelta(days=1))
        seed=([(1,guest.TITLE,"00:01","UTC",stamp)],[],[])
        once=([(1,guest.TITLE,"00:01","UTC",after)],[(1,stamp,"posted")],[(1,guest.TITLE,stamp,None)])
        for case in ("ok","ACT","RELOAD","START","START+STOP","duplicate","too_soon","one_edge"):
            with self.subTest(case=case), tempfile.TemporaryDirectory() as tmp:
                root=Path(tmp)
                consent=root/guest.CONSENT
                manager=guest.Manager((os.geteuid(),None,None,None,root,root))
                now,edge=12.0,0
                actions,phases,receipts=[],[],[]
                def add(*args,**kwargs):
                    (root/guest.DB).touch()
                    return {"id":1}
                def show(unit,*keys):
                    fields={"Unit":service,"ActiveState":"active" if edge else "inactive",
                            "SubState":"waiting","UnitFileState":"enabled" if edge else "disabled",
                            "TriggeredBy":timer if edge else "","Type":"oneshot","Restart":"no"}
                    return {k:fields[k] for k in keys}
                manager.package_shape=manager.workbench_closed=lambda:None
                manager.show=show
                manager.trigger=lambda:edge
                manager.invocation=lambda:guest.Invocation(edge,edge+1,1,0,"success","yes")
                def clock():
                    return wall+guest.timedelta(seconds=now-12)
                def sleep(seconds):
                    nonlocal now,edge
                    now+=seconds
                    second=32.5 if case=="too_soon" else 72.5
                    if now==second and case!="one_edge":
                        edge=int(now*1_000_000)
                def run(argv,*,timeout,check,env,stdout,stderr):
                    nonlocal now,edge
                    cmd=tuple(argv[len(guest.CTL):])
                    self.assertEqual(argv[:len(guest.CTL)],list(guest.CTL))
                    self.assertEqual((timeout,check,env,stdout,stderr),
                                     (20 if cmd==("daemon-reload",) else 10,True,manager.env,subprocess.PIPE,subprocess.DEVNULL))
                    actions.append(cmd)
                    if consent.exists():
                        self.assertEqual(cmd,start[len(actions)-1])
                        if cmd==start[2]:
                            # Timer may fire while systemctl is still returning, even if it times out.
                            now,edge=13.0,12_500_000
                        if case.split("+")[0]==phases[-1]:
                            raise subprocess.TimeoutExpired(argv,10)
                    else:
                        if cmd==stop[0]:
                            edge=0
                            if case=="START+STOP":
                                raise subprocess.CalledProcessError(1,argv)
                    return subprocess.CompletedProcess(argv,0,b"")
                def exercise():
                    guest.observe(manager,root,lambda p:types.SimpleNamespace(add=add),receipts.append,
                                  clock=lambda:now,sleep=sleep,utc_now=clock,diagnostic=phases.append)
                mutated=(once[0],once[1],once[2]*2)
                with patch.object(guest.time,"monotonic",return_value=0), patch.object(guest.subprocess,"run",side_effect=run), \
                     patch.object(guest,"read_counts",side_effect=[seed,once,mutated if case=="duplicate" else once]):
                    if case=="ok":
                        exercise()
                        self.assertEqual(receipts,list(a.TIMER[1:-1]))
                    elif case in ("duplicate","too_soon","one_edge"):
                        reason={"duplicate":"SECOND_TIMER_DUPLICATE","too_soon":"NOT_MINUTELY",
                                "one_edge":"TIMER_EDGE_MISSING"}[case]
                        with self.assertRaisesRegex(guest.Blocked,"^"+reason+"$"):
                            exercise()
                        self.assertEqual(receipts,list(a.TIMER[1:4]))
                    else:
                        with self.assertRaises(subprocess.TimeoutExpired) as caught:
                            exercise()
                        self.assertEqual(phases[-1],case.split("+")[0])
                        self.assertEqual(receipts,list(a.TIMER[1:3]))
                        if case=="START+STOP":
                            self.assertEqual(guest.quiet_reason(caught.exception.__cause__),"CLEAN_TIMER_STOP")
                self.assertEqual(actions,start[:{"ACT":1,"RELOAD":2}.get(case,3)]+stop)
                self.assertFalse(consent.exists())
                self.assertEqual({p.name for p in root.iterdir()}, {guest.DB} if case=="START+STOP" else set())

    def test_guest_cleanup_uses_real_order_with_synthetic_commands(self):
        # Exercise turn_off -> show/query/pairs -> cmd. Only the process boundary
        # is simulated; a command fault must not prevent the other shutdowns.
        guest=self.pinned_guest()
        timer,service=guest.TIMER,guest.SERVICE
        commands=[
            ["stop",timer],
            ["stop",service],
            ["disable","--no-reload",timer],
            ["daemon-reload"],
            ["show","--all",timer,"--property=ActiveState","--property=UnitFileState"],
            ["show","--all",service,"--property=ActiveState"],
            ["clean","--what=state",timer],
        ]
        for scenario,faults,reason,count in (
            ("ok",{},None,7),
            ("absent",{},None,6),
            ("timer_stop",{0:"exit"},"CLEAN_TIMER_STOP",4),
            ("service_stop",{1:"exit"},"CLEAN_STOP",4),
            ("disable",{2:"exit"},"CLEAN_DISABLE",4),
            ("reload",{3:"exit"},"CLEAN_DISABLE",4),
            ("reload_timeout",{3:"timeout"},"CLEAN_RELOAD_Q",4),
            ("all_fail",{0:"exit",1:"exit",2:"timeout"},"CLEAN_TIMER_STOP",4),
            ("stop_disable",{1:"exit",2:"exit"},"CLEAN_STOP",4),
            ("timer_timeout",{0:"timeout",1:"exit"},"CLEAN_TIMER_STOP_Q",4),
            ("service_timeout",{1:"timeout",2:"exit"},"CLEAN_STOP_Q",4),
            ("disable_timeout",{2:"timeout"},"CLEAN_DISABLE_Q",4),
            ("timer_readback_timeout",{4:"timeout"},"CLEAN_TIMER_Q",5),
            ("timer_query",{4:"exit"},"QUERY_FAILED",5),
            ("service_query",{5:"timeout"},"CLEAN_SERVICE_Q",6),
            ("active",{},"CLEAN_TIMER",5),
            ("enabled",{},"CLEAN_TIMER",5),
            ("duplicate",{},"SYSTEMD_PROPERTIES",5),
            ("busy",{},"CLEAN_SERVICE",6),
            ("unexpected",{},"SYSTEMD_PROPERTIES",6),
            ("hardlink",{},"CLEAN_TIMER_STAMP",6),
            ("symlink",{},"CLEAN_TIMER_STAMP",6),
            ("clean",{6:"exit"},"CLEAN_STAMP",7),
            ("clean_timeout",{6:"timeout"},"CLEAN_STAMP_Q",7),
            ("left",{},"CLEAN_STAMP_LEFT",7),
        ):
            with self.subTest(scenario=scenario), tempfile.TemporaryDirectory() as tmp:
                home=Path(tmp)
                manager=guest.Manager((os.geteuid(),None,None,None,home,home))
                stamp=manager.stamp=home/"stamp"
                if scenario=="symlink":
                    stamp.symlink_to(home/"missing")
                elif scenario!="absent":
                    stamp.touch()
                if scenario=="hardlink":
                    os.link(stamp,home/"alias")
                calls=[]
                def run(argv,*,timeout,check,env,stdout,stderr):
                    self.assertIs(env,manager.env)
                    i=len(calls)
                    self.assertEqual((timeout,check,stdout,stderr),
                                     (20 if i==3 else 10,True,subprocess.PIPE,subprocess.DEVNULL))
                    self.assertEqual(argv[:2],["/usr/bin/systemctl","--user"])
                    calls.append(argv[2:])
                    self.assertEqual(argv[2:],commands[i])
                    if faults.get(i)=="timeout":
                        raise subprocess.TimeoutExpired(["PRIVATE"],10)
                    if faults.get(i)=="exit":
                        raise subprocess.CalledProcessError(1,["PRIVATE"])
                    raw=b""
                    if i==4:
                        raw={"active":b"ActiveState=active\nUnitFileState=disabled\n",
                             "enabled":b"ActiveState=inactive\nUnitFileState=enabled\n",
                             "duplicate":b"ActiveState=inactive\nActiveState=inactive\n"
                             }.get(scenario,b"UnitFileState=disabled\nActiveState=inactive\n")
                    if i==5:
                        raw={"busy":b"ActiveState=activating\n",
                             "unexpected":b"ActiveState=inactive\nExtra=PRIVATE\n"
                             }.get(scenario,b"ActiveState=inactive\n")
                    if i==6 and scenario!="left":
                        stamp.unlink()
                    return subprocess.CompletedProcess(argv,0,raw)
                with patch.object(guest.time,"monotonic",return_value=0), patch.object(guest.subprocess,"run",side_effect=run):
                    if reason:
                        with self.assertRaises((guest.Blocked,subprocess.SubprocessError)) as caught:
                            manager.turn_off()
                        self.assertEqual(guest.quiet_reason(caught.exception),reason)
                        self.assertTrue(os.path.lexists(stamp))
                    else:
                        manager.turn_off()
                        self.assertFalse(os.path.lexists(stamp))
                self.assertEqual(calls,commands[:count])

    def test_cleanup_reload_borrows_only_unspent_disable_time(self):
        guest=self.pinned_guest()
        commands=[("stop",guest.TIMER),("stop",guest.SERVICE),
                  ("disable","--no-reload",guest.TIMER),("daemon-reload",)]
        # No sleep or system changes. Move the monotonic clock at the actual
        # subprocess boundary, including late successful returns from systemctl.
        for disable,reload,expected,reason in (
                (0,19,(10,10,10,20),None),
                (1,15,(10,10,10,19),None),
                (9,10,(10,10,10,11),None),
                (9,11,(10,10,10,11),"CLEAN_RELOAD_Q"),
                (9,12,(10,10,10,11),"CLEAN_RELOAD_Q"),
                (10,1,(10,10,10,10),"CLEAN_DISABLE_Q"),
                (11,9,(10,10,10,9),"CLEAN_DISABLE_Q"),
                (20,0,(10,10,10),"CLEAN_DISABLE_Q")):
            with self.subTest(disable=disable,reload=reload),tempfile.TemporaryDirectory() as tmp:
                root=Path(tmp)
                m=guest.Manager((os.geteuid(),None,None,None,root,root))
                now=[100]
                caps=[]
                def run(argv,*,timeout,**_):
                    idx=len(caps)
                    self.assertEqual(tuple(argv),(*guest.CTL,*commands[idx]))
                    caps.append(timeout)
                    now[0]+=(9,9,disable,reload)[idx]
                    return subprocess.CompletedProcess(argv,0,b"")
                with patch.object(guest.time,"monotonic",side_effect=lambda:now[0]), \
                     patch.object(guest.subprocess,"run",side_effect=run), patch.object(m,"check_off") as readback:
                    if reason:
                        with self.assertRaisesRegex(guest.Blocked,"^"+reason+"$"):
                            m.turn_off()
                        readback.assert_not_called()
                    else:
                        m.turn_off()
                        readback.assert_called_once_with()
                self.assertEqual(tuple(caps),expected)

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

    def pinned_guest(self):
        guest = types.ModuleType("_pinned_guest_timer_contract")
        with patch.dict(sys.modules,{guest.__name__:guest}):
            exec(compile(self.probe,"<pinned-timer-guest>","exec"),vars(guest))
        return guest

    def test_first_service_receipt_uses_typed_reads_and_stable_edge(self):
        # Emulate only systemd command output; real Manager, wait, diagnostic,
        # and host parser consume it. No actual timer or VM is claimed.
        g=self.pinned_guest()
        m=object.__new__(g.Manager)
        m.env={"LANG":"C"}
        m.workbench_closed=lambda:None
        threshold,tick=1_000_000,2_000_000
        props=["ExecMainStartTimestampMonotonic","ExecMainExitTimestampMonotonic",
               "ExecMainCode","ExecMainStatus"]
        cases=(
            ("success",1,0,"success","yes",None),
            ("condition",1,0,"success","no","SERVICE_CONDITION"),
            ("priority",2,9,"timeout","no","SERVICE_CONDITION"),
            ("timeout",2,9,"timeout","yes","SERVICE_TIMEOUT"),
            ("signal",2,15,"signal","yes","SERVICE_ABNORMAL_EXIT"),
            ("core",3,11,"core-dump","yes","SERVICE_ABNORMAL_EXIT"),
            ("nonzero",1,1,"exit-code","yes","SERVICE_EXIT_NONZERO"),
            ("retryable_nonzero",1,75,"exit-code","yes","SERVICE_EXIT_NONZERO"),
            ("crossed_signal",3,15,"signal","yes","SERVICE_RECEIPT_OTHER"),
            ("crossed_core",2,11,"core-dump","yes","SERVICE_RECEIPT_OTHER"),
            ("empty_signal",2,0,"signal","yes","SERVICE_RECEIPT_OTHER"),
            ("empty_core",3,0,"core-dump","yes","SERVICE_RECEIPT_OTHER"),
            ("unknown_condition",2,9,"timeout","PRIVATE_SENTINEL","SERVICE_RECEIPT_OTHER"),
            ("zero_exit_result",1,0,"exit-code","yes","SERVICE_RECEIPT_OTHER"),
            ("nonzero_success",1,1,"success","yes","SERVICE_RECEIPT_OTHER"),
            ("result_only",1,7,"PRIVATE_SENTINEL","yes","SERVICE_RECEIPT_OTHER"),
            ("unknown_code",7,9,"signal","yes","SERVICE_RECEIPT_OTHER"),
            ("edge_changed",1,75,"exit-code","yes","SERVICE_EXIT_MISSING"),
            ("in_flight",1,75,"exit-code","yes","SERVICE_EXIT_MISSING"),
            ("stale_service",1,75,"exit-code","yes","SERVICE_EXIT_MISSING"),
            ("no_fresh_edge",1,75,"exit-code","yes","TIMER_EDGE_MISSING"),
        )
        stages=self.markers()
        prefix=b"\n".join(stages[:14])+b"\n"
        reject=f"DUSK-PROBE:{NONCE}:REJECT\n".encode()
        for case,code,status,result,condition,reason in cases:
            with self.subTest(case=case):
                now=[0.]
                reads=[]
                def reply(argv,env):
                    self.assertIs(env,m.env)
                    if argv[0]=="/usr/bin/busctl":
                        self.assertEqual(argv[1:4],["--user","get-property","org.freedesktop.systemd1"])
                        if argv[5]=="org.freedesktop.systemd1.Timer":
                            self.assertEqual(argv[4],"/org/freedesktop/systemd1/unit/dusk_2droutine_2etimer")
                            self.assertEqual(argv[6:],["LastTriggerUSecMonotonic"])
                            reads.append("trigger")
                            value=threshold if case=="no_fresh_edge" else tick
                            if case=="edge_changed" and reads.count("trigger")%2==0:
                                value+=1
                            return f"t {value}"
                        self.assertEqual(argv[4:6],["/org/freedesktop/systemd1/unit/dusk_2droutine_2eservice",
                                                   "org.freedesktop.systemd1.Service"])
                        self.assertEqual(argv[6:],props)
                        reads.append("typed")
                        start=tick-1 if case=="stale_service" else tick+1
                        end=0 if case=="in_flight" else tick+2
                        return f"t {start}\nt {end}\ni {code}\ni {status}"
                    self.assertEqual(argv,[*g.CTL,"show","--all",g.SERVICE,
                                           "--property=Result","--property=ConditionResult"])
                    reads.append("result")
                    return f"Result={result}\nConditionResult={condition}"
                def sleep(step):
                    now[0]+=step
                def check():
                    return g.wait_epoch(m,threshold,clock=lambda:now[0],sleep=sleep,max_wait=1)
                with patch.object(g,"cmd",side_effect=reply):
                    if reason is None:
                        self.assertEqual(check(),tick)
                        self.assertEqual(reads,["trigger","typed","result","trigger"])
                        continue
                    with self.assertRaises(g.Blocked) as err:
                        check()
                self.assertEqual(g.quiet_reason(err.exception),reason)
                output=io.StringIO()
                with contextlib.redirect_stdout(output):
                    g.emit_diagnostic(NONCE,"FIRST_EPOCH",err.exception)
                diag=output.getvalue().encode("ascii")
                self.assertNotIn(b"PRIVATE_SENTINEL",diag)
                self.assertEqual(diag,f"DUSK-TIMER-DIAG:{NONCE}:FIRST_EPOCH:{reason}\n".encode())
                suffix={"TIMER_EDGE_MISSING":"EDGE_MISSING"}.get(reason,reason)
                with self.assertRaisesRegex(a.Rejected,"^FIRST_EPOCH_"+suffix+"$"):
                    a.markers(prefix+diag+reject,NONCE)
                if case=="no_fresh_edge":
                    self.assertEqual(reads,["trigger","trigger"])
                else:
                    calls=["trigger","typed","result","trigger"]
                    self.assertEqual(reads,calls*(2 if reason=="SERVICE_EXIT_MISSING" else 1))

    def test_epoch_deadline_applies_to_completed_reads_in_both_epochs(self):
        g=self.pinned_guest()
        self.assertEqual(g.MAX_WAIT,155)
        origin=1000.
        threshold=int((origin-61)*1_000_000)
        tick=int((origin+154)*1_000_000)
        receipt=g.Invocation(tick,tick+1,1,0,"success","yes")
        stages=("closed","trigger","invocation","stable")
        for previous in (0,int((origin-60)*1_000_000)):
            for slow,stage in enumerate(stages):
                for finish in (154.999,155.,155.5):
                    with self.subTest(previous=previous,stage=stage,finish=finish):
                        now=[origin]
                        calls=[]
                        def read(label,result):
                            self.assertEqual(label,stages[len(calls)])
                            calls.append(label)
                            now[0]=origin+(finish if len(calls)>slow else 154.5)
                            return result
                        m=types.SimpleNamespace(
                            workbench_closed=lambda: read("closed",None),
                            trigger=lambda: read("trigger" if len(calls)==1 else "stable",tick),
                            invocation=lambda: read("invocation",receipt))
                        def sleep(step):
                            now[0]+=step
                        def run():
                            return g.wait_epoch(m,threshold,previous,clock=lambda:now[0],sleep=sleep)
                        if finish<g.MAX_WAIT:
                            self.assertEqual(run(),tick)
                            self.assertEqual(calls,list(stages))
                        else:
                            reason="TIMER_EDGE_MISSING" if slow<2 else "SERVICE_EXIT_MISSING"
                            with self.assertRaises(g.Blocked) as blocked:
                                run()
                            self.assertEqual(g.quiet_reason(blocked.exception),reason)
                            self.assertEqual(calls,list(stages[:2] if slow<2 else stages))

    def test_guest_exact_relationships_without_loading_or_starting_units(self):
        guest = self.pinned_guest()
        manager = object.__new__(guest.Manager)
        timer,service = guest.TIMER,guest.SERVICE
        live = {"Unit":service,"ActiveState":"active","UnitFileState":"enabled","SubState":"waiting"}
        baseline = {"TriggeredBy":timer,"Type":"oneshot","Restart":"no"}
        blank = {**baseline,"TriggeredBy":""}
        forward = {"Unit":service}
        shapes = ("LoadState","FragmentPath","DropInPaths")
        rows = (
            (True, forward, baseline, None, True),
            (True, forward, blank, None, True),
            (True, {"Unit":"other.service"}, blank, "TIMER_LINK_TARGET", False),
            (True, {**forward,"Extra":""}, blank, "TIMER_OWNS_SERVICE", False),
            (True, forward, {**baseline,"TriggeredBy":" "}, "TIMER_LINK_TRIGGERED_BY", True),
            (True, forward, {**baseline,"TriggeredBy":timer+" other.timer"}, "TIMER_LINK_TRIGGERED_BY", True),
            (True, forward, {**blank,"Type":"simple"}, "TIMER_LINK_TYPE", True),
            (True, forward, {**blank,"Restart":"always"}, "TIMER_LINK_RESTART", True),
            (True, forward, {**blank,"Extra":""}, "TIMER_OWNS_SERVICE", True),
            (False, live, baseline, None, True),
            (False, {**live,"SubState":"running"}, baseline, None, True),
            (False, {**live,"SubState":"elapsed"}, baseline, "TIMED_UNIT_FAILED", False),
            (False, live, blank, "TIMER_LINK_TRIGGERED_BY", True),
            (False, live, {**baseline,"TriggeredBy":timer+" other.timer"}, "TIMER_LINK_TRIGGERED_BY", True),
            (False, live, {**baseline,"Type":"simple"}, "TIMER_LINK_TYPE", True),
            (False, live, {**baseline,"Restart":"always"}, "TIMER_LINK_RESTART", True),
            (False, {**live,"Unit":"other.service"}, baseline, "TIMER_LINK_TARGET", False),
            (False, {**live,"ActiveState":"inactive"}, baseline, "TIMED_UNIT_FAILED", False),
            (False, {**live,"UnitFileState":"disabled"}, baseline, "TIMED_UNIT_FAILED", False),
            (False, live, None, "QUERY_FAILED", True),
        )
        for pre,front,back,reason,reaches_service in rows:
            calls = []
            first = ("Unit",) if pre else ("Unit","ActiveState","UnitFileState","SubState")
            def show(unit,*keys):
                calls.append((unit,keys))
                if keys == shapes:
                    return {"LoadState":"loaded","FragmentPath":str(guest.UNITS/unit),"DropInPaths":""}
                if keys == first:
                    return front.copy()
                if back is None:
                    raise subprocess.CalledProcessError(1,["/synthetic/systemctl"])
                return back.copy()
            def check_links():
                if pre:
                    manager.package_shape()
                manager.check_link(pre=pre)
            manager.show = show
            with self.subTest(pre=pre,reason=reason):
                if reason is None:
                    check_links()
                else:
                    with self.assertRaises((guest.Blocked,subprocess.CalledProcessError)) as accepted:
                        check_links()
                    self.assertEqual(guest.quiet_reason(accepted.exception),reason)
                expected = [(timer,shapes),(service,shapes)] if pre else []
                expected += [(timer,first)]
                if reaches_service:
                    expected += [(service,("TriggeredBy","Type","Restart"))]
                self.assertEqual(calls,expected)

    def test_guest_admission_live_link_and_cleanup_order(self):
        guest = self.pinned_guest()
        probes = (
            ("ok",None),("ok_running",None),("old_running","OFF_BY_DEFAULT"),("old_enabled","OFF_BY_DEFAULT"),
            ("old_service_active","OFF_BY_DEFAULT"),("old_trigger","OFF_BY_DEFAULT"),
            ("old_invocation","OFF_BY_DEFAULT"),("old_reverse","TIMER_LINK_TRIGGERED_BY"),
            ("live_blank","TIMER_LINK_TRIGGERED_BY"),("live_reverse","TIMER_LINK_TRIGGERED_BY"),
            ("live_forward","TIMER_LINK_TARGET"),("live_idle","TIMED_UNIT_FAILED"),
            ("live_disabled","TIMED_UNIT_FAILED"),("live_elapsed","TIMED_UNIT_FAILED"),("enable_error","QUERY_FAILED"),
            ("cleanup_error","CLEAN_TIMER"),("revoke","CLEAN_REVOKE"),
            ("enable_and_stop","QUERY_FAILED"),("first_and_stop","TIMER_EDGE_MISSING"),
            ("second_and_stop","SERVICE_EXIT_MISSING"),("revoke_and_stop","CLEAN_REVOKE"),
            ("extra","CLEAN_EXTRA"),("bad_db","CLEAN_SQLITE_STATE"),
        )
        timer,service = guest.TIMER,guest.SERVICE
        wall = guest.datetime(2026,1,1,0,6,tzinfo=guest.UTC)
        due = wall-guest.timedelta(minutes=5)
        stamp,after = guest.utc_stamp(due),guest.utc_stamp(due+guest.timedelta(days=1))
        seed = ([(1,guest.TITLE,"00:01","UTC",stamp)],[],[])
        once = ([(1,guest.TITLE,"00:01","UTC",after)],[(1,stamp,"posted")],[(1,guest.TITLE,stamp,None)])
        for scenario,reason in probes:
            with self.subTest(case=scenario), tempfile.TemporaryDirectory() as tmp:
                root=Path(tmp)
                consent=root/guest.CONSENT
                db=root/guest.DB
                manager=object.__new__(guest.Manager)
                now=[12.0]
                active=False
                calls=[]
                phases=[]
                receipts=[]
                waits=[]
                def on(d):
                    nonlocal active
                    d("ACT")
                    self.assertTrue(consent.is_file())
                    calls.append("enable")
                    active=True
                    now[0]=13.0
                    if scenario in ("enable_error","enable_and_stop"):
                        raise subprocess.CalledProcessError(1,["/synthetic/systemctl"])
                def off():
                    nonlocal active
                    self.assertEqual(consent.exists(),scenario in ("revoke","revoke_and_stop"))
                    calls.append("disable")
                    if scenario.endswith("_and_stop"):
                        raise guest.Blocked("CLEAN_STOP")
                    if scenario=="cleanup_error":
                        raise guest.Blocked("CLEAN_TIMER")
                    active=False
                def show(unit,*keys):
                    if keys==("LoadState","FragmentPath","DropInPaths"):
                        return {"LoadState":"loaded","FragmentPath":str(guest.UNITS/unit),"DropInPaths":""}
                    if keys==("Unit",):
                        self.assertFalse(active)
                        return {"Unit":service}
                    if keys==("TriggeredBy","Type","Restart"):
                        if active:
                            calls.append("live_reverse_checked")
                            link={"live_blank":"","live_reverse":"other.timer"}.get(scenario,timer)
                        else:
                            link="other.timer" if scenario=="old_reverse" else ""
                        return {"TriggeredBy":link,"Type":"oneshot","Restart":"no"}
                    if keys==("Unit","ActiveState","UnitFileState","SubState"):
                        self.assertTrue(active)
                        self.assertTrue(consent.exists())
                        calls.append("live_target_state_checked")
                        return {"Unit":"other.service" if scenario=="live_forward" else service,
                                "ActiveState":"inactive" if scenario=="live_idle" else "active",
                                "UnitFileState":"disabled" if scenario=="live_disabled" else "enabled",
                                "SubState":{"ok_running":"running","live_elapsed":"elapsed"}.get(scenario,"waiting")}
                    if unit==timer and keys==("ActiveState","UnitFileState"):
                        self.assertFalse(active)
                        return {"ActiveState":"active" if scenario=="old_running" else "inactive",
                                "UnitFileState":"enabled" if scenario=="old_enabled" else "disabled"}
                    self.assertEqual((unit,keys),(service,("ActiveState",)))
                    return {"ActiveState":"active" if scenario=="old_service_active" else "inactive"}
                def add(*args,**kwargs):
                    self.assertEqual(kwargs,{"tz":"UTC","missed":"latest","now":due})
                    self.assertFalse(consent.exists())
                    db.write_bytes(b"synthetic fixture")
                    return {"id":1}
                def wait(m,threshold,previous=0,**kwargs):
                    self.assertIs(m,manager)
                    self.assertEqual(calls[:3],["enable","live_target_state_checked","live_reverse_checked"])
                    self.assertEqual(threshold,12_000_000)
                    self.assertTrue(consent.exists())
                    if scenario=="first_and_stop" or (previous and scenario=="second_and_stop"):
                        raise guest.Blocked("SERVICE_EXIT_MISSING" if previous else "TIMER_EDGE_MISSING")
                    # Synthetic first tick happened during enable/link inspection.
                    if previous:
                        if scenario in ("revoke","revoke_and_stop"):
                            consent.unlink()
                            consent.mkdir()
                        elif scenario=="extra":
                            (root/"extra").touch()
                        elif scenario=="bad_db":
                            db.unlink()
                            db.mkdir()
                    waits.append(previous)
                    return 12_500_000 if not previous else 13_500_000
                manager.show=show
                manager.turn_on,manager.turn_off=on,off
                manager.trigger=lambda:1 if scenario=="old_trigger" else 0
                manager.invocation=lambda:types.SimpleNamespace(start=1 if scenario=="old_invocation" else 0)
                manager.workbench_closed=lambda:None
                def exercise():
                    guest.observe(manager,root,lambda p:types.SimpleNamespace(add=add),receipts.append,
                                  clock=lambda:now[0],utc_now=lambda:wall+guest.timedelta(seconds=now[0]-12),
                                  diagnostic=phases.append)
                with patch.object(guest,"wait_epoch",side_effect=wait), \
                     patch.object(guest,"read_counts",side_effect=[seed,once,once]):
                    if reason is None:
                        exercise()
                    else:
                        with self.assertRaises((guest.Blocked,subprocess.CalledProcessError)) as stopped:
                            exercise()
                        self.assertEqual(guest.quiet_reason(stopped.exception),reason)
                self.assertEqual(consent.exists(),scenario in ("revoke","revoke_and_stop"))
                self.assertEqual(active,scenario=="cleanup_error" or scenario.endswith("_and_stop"))
                first={"enable_and_stop":"ACT","first_and_stop":"FIRST_EPOCH",
                       "second_and_stop":"SECOND_EPOCH"}
                if scenario in first:
                    self.assertEqual(phases[-1],first[scenario])
                    self.assertEqual(guest.quiet_reason(stopped.exception.__cause__),"CLEAN_STOP")
                    self.assertEqual(calls[-1],"disable")
                    self.assertTrue(db.exists())
                    self.assertNotIn("DISABLED_AND_CLEAN",receipts)
                    self.assertEqual(waits,[0] if scenario=="second_and_stop" else [])
                    continue
                failed_cleanup=scenario in ("cleanup_error","revoke","revoke_and_stop","extra","bad_db")
                if failed_cleanup or scenario in ("ok","ok_running"):
                    self.assertEqual(waits,[0,12_500_000])
                else:
                    self.assertFalse(waits)
                if scenario.startswith("old_"):
                    self.assertEqual(phases[-1],"TIMER_ADMISSION")
                    self.assertFalse(calls)
                    self.assertFalse(receipts)
                else:
                    self.assertEqual(calls[-1],"disable")
                    if failed_cleanup or scenario in ("ok","ok_running"):
                        self.assertIn("CLEANUP",phases)
                    else:
                        boundary=("ACT" if scenario=="enable_error" else
                                  "REV" if scenario in ("live_blank","live_reverse") else "FWD")
                        self.assertEqual(phases[-1],boundary)
                if failed_cleanup:
                    self.assertTrue(db.exists())
                    self.assertEqual(phases[-1],"CLEANUP")
                else:
                    self.assertFalse(list(root.iterdir()))
                if scenario in ("ok","ok_running"):
                    self.assertEqual(receipts,["OFF_BY_DEFAULT","SYNTHETIC_SEED_ONLY",
                                              "TIMER_FIRST_POST","TIMER_SECOND_UNIQUE",
                                              "DISABLED_AND_CLEAN"])
                else:
                    self.assertNotIn("DISABLED_AND_CLEAN",receipts)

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

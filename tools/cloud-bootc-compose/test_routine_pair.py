"""No QEMU, disk or provider. Stock verifier + fake VM transport + real fixture."""
import base64
from contextlib import redirect_stdout
import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import boot as stock
import routine_pair as pair
import test_trial_markers as markers


# Test-only seam. The exact locally pinned helper is decoded, then its real
# service boundary is replaced with fixed boot IDs and a fresh private test folder.
CHILD = """
import hashlib, sys
from pathlib import Path
sys.path.insert(0,sys.argv[1])
import routine_pair as pair
state, phase = Path(sys.argv[2]), int(sys.argv[3])
nonce, boot, prior = sys.argv[4:]
guest = sys.stdin.buffer.read()
pair.require(hashlib.sha256(guest).hexdigest() == pair.GUEST_SHA)
src, tail = guest.decode('ascii').rsplit('\\nprint(_checkpoint_in_state(', 1)
exec(compile(src, "<pinned-offline-routine>", "exec"))
store = _pinned_store(Path(sys.argv[1]).parents[1])
def synthetic(nonce, phase, old):
    return _run(store, state, nonce, phase, boot, old)
print(_checkpoint_in_state(state, nonce, phase, boot, prior or None, synthetic))
"""


class PairRegression(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "dusk.1234Abcd"
        self.root.mkdir(mode=0o700)
        self.disk = self.root / "out/dusk/dusk.qcow2"
        self.disk.parent.mkdir(parents=True)
        self.disk.write_bytes(b"QFI\xfb" + (3).to_bytes(4) + bytes(96))  # header fixture only
        self.digest = stock.digest(self.disk)
        self.boot, self.guest, self.sizes = pair.prepare()
        self.boot.OVMF = self.root
        for name in ("OVMF_CODE_4M.fd", "OVMF_VARS_4M.fd"):
            (self.root / name).write_bytes(b"fixture")
        self.boot.secrets = types.SimpleNamespace(token_hex=lambda n: markers.NONCE)
        self.boot.image = self.fake_image
        self.boot.subprocess = types.SimpleNamespace(
            Popen=self.fake_vm, PIPE=subprocess.PIPE, TimeoutExpired=subprocess.TimeoutExpired)
        self.boot.tempfile = types.SimpleNamespace(TemporaryDirectory=self.fake_temp)
        self.calls = []
        self.checks = []
        self.works = []
        self.real_store = False
        self.fault = ""
        self.output = io.StringIO()

    def fake_temp(self, prefix, dir):
        self.assertEqual(dir, "/tmp")
        return tempfile.TemporaryDirectory(prefix=prefix, dir=self.root)

    def fake_image(self, op, *args):
        if op == "info":
            return b'{"format":"qcow2","format-specific":{"data":{}}}'
        if op == "create":
            self.assertEqual(args[-2], self.disk)
            args[-1].write_bytes(b"synthetic-overlay")
        elif op == "check":
            self.checks.append(args[-1].name)
            if self.fault == "overlay" and len(self.checks) == 2:
                raise ValueError("overlay check")
        else:
            self.fail("unexpected image command")
        return b""

    def fake_vm(self, args, *, cwd, stdin, stdout, stderr):
        phase = len(self.calls) + 1
        self.assertIn(phase, (1, 2))
        self.works.append(cwd)
        self.assertTrue((cwd / "overlay.qcow2").is_file())
        expected = stock.vm_args(args[args.index("-accel")+1], markers.NONCE, phase)
        self.assertEqual(len(args), len(expected))
        diff = [i for i, values in enumerate(zip(args, expected)) if values[0] != values[1]]
        self.assertEqual(diff, [args.index("-smbios")+1])
        self.calls.append(phase)
        prefix = "type=11,value=io.systemd.credential.binary:" + pair.UNIT + "="
        self.assertTrue(args[diff[0]].startswith(prefix))
        unit = base64.b64decode(args[diff[0]][len(prefix):], validate=True).decode()
        script = base64.b64decode(unit.split("StandardInputData=")[1].splitlines()[0],
                                  validate=True).decode()
        self.assertEqual(script.count(self.guest), 1)
        stock_script = script.replace(self.guest, "")
        stock_unit = unit
        if phase == 1:
            py = f"\nDUSK-EARLY:{markers.NONCE}:1:PYTHON_ENTRY"
            prefix = "try:\n    print(" + repr(py) + ", flush=True)\nexcept OSError:\n    pass\n"
            native = rf'ExecStartPre=-/usr/bin/printf "\nDUSK-EARLY:{markers.NONCE}:1:UNIT_EXEC\n"' + "\n"
            self.assertTrue(stock_script.startswith(prefix))
            self.assertEqual(stock_unit.count(native), 1)
            stock_script = stock_script.removeprefix(prefix)
            stock_unit = stock_unit.replace(native, "")
        else:
            self.assertNotIn("DUSK-EARLY", script)
            self.assertNotIn("ExecStartPre=", unit)
        self.assertEqual(stock_unit.replace(base64.b64encode(script.encode()).decode(),
                                            base64.b64encode(stock_script.encode()).decode()),
                         stock.probe_unit(markers.NONCE, phase))
        boot_id = markers.PRIOR if phase == 1 else markers.CURRENT
        if self.real_store:
            state = cwd / ("dusk-check-" + markers.NONCE)
            if phase == 1:
                state.mkdir(mode=0o700)
            if phase == 2 and self.fault == "corrupt":
                (state / "routine-check.seal").write_bytes(b"0"*64)
            result = subprocess.run(
                [sys.executable, "-I", "-O", "-B", "-c", CHILD, str(HERE), str(state),
                 str(phase), markers.NONCE, boot_id, "" if phase == 1 else markers.PRIOR],
                input=self.guest.encode(), capture_output=True, timeout=15,
                env={"HOME":"/nonexistent","TZ":"Pacific/Kiritimati"})
            if self.fault == "corrupt" and phase == 2:
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse(result.stdout)
                raise ValueError("corrupt")
            self.assertEqual(result.returncode, 0, result.stderr)
            receipt = result.stdout.decode().strip()
        else:
            stage = "ROUTINE_SEEDED" if phase == 1 else "ROUTINE_DUE_ONCE"
            receipt = pair.LABEL + f"{markers.NONCE}:{phase}:{stage}:{boot_id}:" + "f"*64
        records = markers.serial(markers.FIRST if phase == 1 else markers.SECOND,
                                 phase=phase).splitlines()
        index = next(i for i, line in enumerate(records) if ":BOOT:" in line) + 1
        if phase == 2 and self.fault == "changed":
            receipt = receipt[:-1] + "a"
        if phase == 2 and self.fault == "stale":
            receipt = receipt.replace(markers.CURRENT, markers.PRIOR)
        if phase == 2 and self.fault == "wrong_nonce":
            receipt = receipt.replace(markers.NONCE, "b"*32)
        if phase == 2 and self.fault == "reordered":
            index += 1
        if self.fault != "omit" + str(phase):
            records.insert(index, receipt)
        if self.fault == "duplicate":
            records.insert(index, receipt)
        serial = "\r\n".join(records)
        if self.fault == "no_today":
            serial = serial.replace("TODAY_OFFLINE", "FAIL_TODAY_OFFLINE")
        if self.fault == "same_boot":
            serial = serial.replace(markers.CURRENT, markers.PRIOR)
        if self.fault == "disclosure":
            serial = serial.replace("DUSK-ROUTINE:", "DUSK-ROUTINE:private-fixture:")
        if self.fault == "base_changed":
            self.disk.write_bytes(self.disk.read_bytes() + b"x")
        (cwd / "serial").write_text(serial)
        reason = "host-qmp-quit" if self.fault == "no_shutdown" else "guest-shutdown"
        stdout.write(b'{"QMP":{}}\n' + json.dumps(
            {"event":"SHUTDOWN","data":{"guest":True,"reason":reason}}).encode())
        if self.fault == "stderr":
            stderr.write(b"private-fixture")
        return types.SimpleNamespace(returncode=0, stdin=io.BytesIO(), poll=lambda: 0)

    def run_adapter(self):
        before = self.boot.start, self.boot.vm_args
        try:
            with redirect_stdout(self.output):
                pair.run_pair(self.boot, self.guest, self.disk)
        finally:
            self.assertEqual((self.boot.start, self.boot.vm_args), before)
            self.assertEqual(self.output.getvalue(), "")
            self.assertTrue(all(not work.exists() for work in self.works))

    def test_stock_pair_with_real_store_two_processes(self):
        self.real_store = True
        self.run_adapter()
        self.assertEqual(self.calls, [1, 2])
        self.assertEqual(self.works[0], self.works[1])
        self.assertEqual(self.checks, ["dusk.qcow2", "overlay.qcow2", "overlay.qcow2"])
        self.assertEqual(stock.digest(self.disk), self.digest)

    def test_corrupt_private_seal(self):
        self.real_store, self.fault = True, "corrupt"
        with self.assertRaisesRegex(ValueError, "corrupt"):
            self.run_adapter()

    def test_stock_and_firmware_boundaries(self):
        self.assertEqual(self.sizes, [22190, 56346])
        self.assertEqual(hashlib.sha256(stock.probe_unit(markers.NONCE, 1).encode()).hexdigest(),
                         "f45587483afb2deba693f232e733dbb20f62b5d0ea6aedbb1bca4718d07c653a")
        for phase in (1, 2):
            args = stock.vm_args("tcg", markers.NONCE, phase)
            with self.assertRaises(ValueError):
                pair.candidate_args(stock, self.guest+"\n#"+"x"*25000, args, markers.NONCE, phase)
        self.assertFalse(self.calls)

    def test_early_witnesses_are_exact_nonce_order_and_framing(self):
        nonce = markers.NONCE
        unit = f"DUSK-EARLY:{nonce}:1:UNIT_EXEC"
        python = f"DUSK-EARLY:{nonce}:1:PYTHON_ENTRY"
        classify = lambda transcript: pair.early_checkpoint(transcript, nonce)
        self.assertEqual(classify("\n"+unit+"\n"), "FIRST_DEADLINE_EARLY_UNIT_EXEC")
        self.assertEqual(classify(unit+"\r\n"+python+"\r\n"),
                         "FIRST_DEADLINE_EARLY_PYTHON_ENTRY")
        for bad in ("\n", unit, unit+"\n"+python, python+"\n",
                    python+"\n"+unit+"\n", unit+"\n"+unit+"\n",
                    unit+"\n"+python.replace(":1:",":2:")+"\n",
                    unit.replace(nonce,"f"*32)+"\n", "noise "+unit+"\n",
                    unit+"\0\n", unit+"\r\r\n", unit+"\n"+python+"\npartial",
                    unit+"\n"+("x"*65536)+"\n"):
            with self.subTest(length=len(bad)):
                self.assertIsNone(classify(bad))

    def test_stage_gates(self):
        self.assertEqual(pair.stage_disk(self.root, self.digest), self.disk)
        with self.assertRaises(ValueError):
            pair.stage_disk(self.root, "0")
        self.root.chmod(0o755)
        with self.assertRaises(ValueError):
            pair.stage_disk(self.root, self.digest)
        self.root.chmod(0o700)
        outside = self.disk.rename(self.root / "other")
        self.disk.symlink_to(outside)
        with self.assertRaises(ValueError):
            pair.stage_disk(self.root, self.digest)

    def test_missing_phase_or_changed_nonce(self):
        for case in ("skip", "first_only", "changed_nonce"):
            def broken(_):
                path = self.root
                if case == "skip":
                    return
                self.boot.start(path, "tcg", markers.NONCE, 1, "")
                if case == "changed_nonce":
                    self.boot.start(path, "tcg", "b"*32, 2, markers.PRIOR)
            with self.subTest(case=case), patch.object(self.boot, "verify", broken), \
                 patch.object(self.boot, "start", return_value=markers.PRIOR):
                receipt = f"{pair.LABEL}{markers.NONCE}:1:ROUTINE_SEEDED:{markers.PRIOR}:"+"f"*64
                tag = f"DUSK:{markers.NONCE}:1:"
                (self.root / "serial").write_text("\n".join(
                    [tag+"BOOT:"+markers.PRIOR, receipt, tag+"DISPLAY_MANAGER_ACTIVE"]))
                with self.assertRaises(ValueError):
                    self.run_adapter()

    def test_bad_expected_digest_rejected_before_boot(self):
        # Always block the launch boundary, even in the event of a regression.
        with patch.object(pair, "run_pair") as run, redirect_stdout(self.output):
            with self.assertRaises(ValueError):
                pair.main(["--test-only", str(self.root), "0"*64])
            run.assert_not_called()
            self.assertNotIn("PASS", self.output.getvalue())

    def test_injected_credential_not_substituted(self):
        args = stock.vm_args("tcg", markers.NONCE, 2)
        args[args.index("-smbios") + 1] += "tampered"
        with self.assertRaises(ValueError):
            pair.candidate_args(self.boot, self.guest, args, markers.NONCE, 2)
        self.assertFalse(self.calls)

    def test_commit_pinned_payload_and_no_host_mounts(self):
        for phase in (1, 2):
            original = stock.vm_args("tcg", markers.NONCE, phase)
            args, _ = pair.candidate_args(self.boot, self.guest, original, markers.NONCE, phase)
            self.assertEqual(args[args.index("-nic")+1], "none")
            self.assertNotIn("-virtfs", args)
            self.assertNotIn("-fsdev", args)
            self.assertIn("-no-reboot", args)
            self.assertEqual(original, stock.vm_args("tcg", markers.NONCE, phase))
        self.assertFalse(self.calls)

    def test_source_pin(self):
        with self.assertRaises(ValueError):
            pair.pinned(self.disk, pair.GUEST_SHA)

    def test_no_launch_or_success_by_default(self):
        with patch.object(pair, "run_pair") as run, redirect_stdout(self.output):
            with self.assertRaises(ValueError):
                pair.main([])
            run.assert_not_called()


def failure_case(name):
    def check(self):
        self.fault = name
        with self.assertRaises((ValueError, self.boot.Failure)):
            self.run_adapter()
        if name in ("omit1", "duplicate", "no_shutdown", "overlay", "stderr"):
            self.assertEqual(self.calls, [1])
    return check


for fault in ("omit1","omit2","duplicate","changed","stale","wrong_nonce","reordered",
              "no_today","same_boot","no_shutdown","stderr","overlay","base_changed","disclosure"):
    setattr(PairRegression, "test_reject_"+fault, failure_case(fault))


if __name__ == "__main__":
    unittest.main()

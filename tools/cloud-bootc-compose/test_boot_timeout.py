"""Regression tests for private startup timeout diagnostics, never acceptance."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock

import boot

NONCE = "b" * 32


class Timeout(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.monitor = self.root / "monitor"
        (self.root / "errors").write_bytes(b"")

    def check(self, reason, events=(), serial=""):
        self.monitor.write_bytes(
            b'{"QMP":{}}\n' +
            b"".join(json.dumps({"event": event, "data": "PRIVATE"}).encode()+b"\n"
                     for event in events))
        self.assert_failure(reason, serial)

    def assert_failure(self, reason, serial=""):
        with self.assertRaises(boot.Failure) as got:
            boot.expired_boot(self.root, serial, NONCE, 1, "")
        self.assertEqual(str(got.exception), "no verified START: " + reason)

    def test_no_data_after_resume_vs_not_started(self):
        self.check("NO_RESUME")
        self.check("RESUMED_SERIAL_EMPTY", ["RESUME"])
        self.check("RESUMED_SERIAL_DATA", ["RESUME"], "PRIVATE")
        self.check("RESUMED_SERIAL_DATA", ["RESUME"], "DUSK:" + "a"*32 + ":1:START\n")
        self.check("RESUMED_SERIAL_EMPTY", ["RESUME", "STOP", "RESUME"])

    def test_untrusted_event_text_cannot_escape(self):
        for event in ("STOP","SUSPEND","SHUTDOWN"):
            self.check("STOPPED", ["RESUME", event])
        for event in ("BLOCK_IO_ERROR","BLOCK_IMAGE_CORRUPTED"):
            self.check("DISK_EVENT", ["RESUME", event, "STOP"])
        for event in ("GUEST_PANICKED","WATCHDOG"):
            self.check("GUEST_EVENT", [event])
        self.check("NO_RESUME", ["RESUME PRIVATE"])
        self.monitor.write_bytes(b'{"QMP":{}}\n{"error":"PRIVATE"}\n')
        self.assert_failure("MONITOR_ERROR")
        (self.root / "errors").write_bytes(b"PRIVATE")
        self.check("HOST_DIAGNOSTIC", ["RESUME"])

    def test_malformed_monitor_is_not_success(self):
        self.assert_failure("MONITOR_UNKNOWN")
        for raw in (b"", b'{"QMP":{}}\n{"event":', b'{}', b'"PRIVATE"', b'\xff'):
            self.monitor.write_bytes(raw)
            self.assert_failure("MONITOR_UNKNOWN")
        self.monitor.write_bytes(b"x"*262145)
        self.assert_failure("MONITOR_LIMIT")

    def test_second_phase_preserves_workbench_requirement(self):
        prefix = "DUSK:" + NONCE + ":2:"
        stages = "START NONADMIN UEFI FEDORA_OSTREE ENFORCING INSTALLED_EXT4 PINNED_BUILD DUSK_INTEGRITY APP_LABELS WORKBENCH_CLI".split()
        lines = "".join(prefix + stage + "\n" for stage in stages)
        with self.assertRaisesRegex(boot.Failure, "^no verified WORKBENCH_OFFLINE$"):
            boot.expired_boot(self.root, lines, NONCE, 2, "prior")
        with self.assertRaisesRegex(boot.Failure, "^no verified TRIAL_OFFLINE$"):
            boot.expired_boot(self.root, lines + prefix + "WORKBENCH_OFFLINE\n", NONCE, 2, "prior")
        with self.assertRaisesRegex(boot.Failure, "^no verified TODAY_OFFLINE$"):
            boot.expired_boot(self.root, lines + prefix + "WORKBENCH_OFFLINE\n" +
                              prefix + "TRIAL_OFFLINE\n", NONCE, 2, "prior")
        with self.assertRaisesRegex(boot.Failure, "^no verified RESTORED_MARKER$"):
            boot.expired_boot(self.root, lines + prefix + "WORKBENCH_OFFLINE\n" +
                              prefix + "TRIAL_OFFLINE\n" + prefix + "TODAY_OFFLINE\n", NONCE, 2, "prior")
        self.monitor.write_bytes(b'{"QMP":{}}\n{"event":"RESUME"}\n')
        with self.assertRaisesRegex(boot.Failure, "^no verified START: RESUMED_SERIAL_DATA$"):
            boot.expired_boot(self.root, "DUSK:" + NONCE + ":1:START\n", NONCE, 2, "prior")

    def test_existing_markers_and_post_probe_timeout_are_unchanged(self):
        with self.assertRaisesRegex(boot.Failure, "^no verified NONADMIN$"):
            boot.expired_boot(self.root, "DUSK:"+NONCE+":1:START\n", NONCE, 1, "")
        with mock.patch.object(boot, "validate_markers", return_value=("done","ok")):
            with self.assertRaisesRegex(boot.Failure, "^guest poweroff timeout after probe completion$"):
                boot.expired_boot(self.root, "", NONCE, 1, "")


if __name__ == "__main__":
    unittest.main()

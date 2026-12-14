"""Disposable parser fixtures; these tests never boot a VM or run privileged tools."""
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from tools import build_guest_raw as raw


class RawFallbackTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.tag = "localhost/ai-linux-os:dev-0123456789abcdef"
        self.directory, self.qcow, self.receipt = raw.paths(self.root, self.tag)
        self.directory.mkdir(parents=True)
        self.qcow.parent.mkdir(parents=True)
        self.disk = self.directory / "disk.raw"
        self.disk.write_bytes(bytes(1024 * 1024))
        self.calls = []

    def fake(self, argv, *, check):
        self.assertTrue(check)
        self.calls.append(argv)
        if argv[1] == "convert":
            buf = bytearray(4 * 4096)
            struct.pack_into(">4sIQIIQIIQQIIQ", buf, 0, b"QFI\xfb", 3, 0, 0, 12,
                             1024**2, 0, 1, 4096, 8192, 1, 0, 0)
            struct.pack_into(">II", buf, 96, 4, 112)
            self.qcow.write_bytes(buf)

    def convert(self, runner=None):
        with patch.object(raw.subprocess, "run", side_effect=runner or self.fake):
            with contextlib.redirect_stdout(io.StringIO()):
                return raw.convert(self.root, self.disk, self.qcow, self.receipt)

    def test_plan_uses_pinned_build_with_private_blueprint_and_no_push(self):
        image, disk = raw.commands(self.tag, self.root / "context", self.directory)
        self.assertIn("--network=none", image)
        self.assertEqual(disk[-1], "raw")
        self.assertEqual(disk[disk.index("--bootc-ref") + 1], self.tag)
        self.assertEqual(disk[disk.index("--blueprint") + 1], str(self.root / "vm.toml"))
        self.assertNotIn("push", image + disk)
        proc = subprocess.run([sys.executable, "-I", "-B", raw.__file__, "--plan"],
                              check=True, capture_output=True, text=True)
        self.assertIn("Plan only", proc.stdout)
        self.assertIn("qemu-img compare -f raw -F qcow2", proc.stdout)

    def test_select_rejects_more_than_one_and_misaligned(self):
        self.assertEqual(raw.select_raw(self.directory), self.disk)
        self.disk.write_bytes(b"x")
        with self.assertRaisesRegex(ValueError, "aligned"):
            raw.select_raw(self.directory)
        (self.directory / "other.raw").write_bytes(bytes(512))
        with self.assertRaisesRegex(ValueError, "exactly one"):
            raw.select_raw(self.directory)

    def test_header_and_compare_required_before_launcher_receipt(self):
        record = self.convert()
        self.assertEqual(record, json.loads(self.receipt.read_text()))
        self.assertEqual(record["sha256"], hashlib.sha256(self.qcow.read_bytes()).hexdigest())
        self.assertEqual(record["artifact"], "out/dev-0123456789abcdef-qcow2/from-raw/ai-linux-os.qcow2")
        self.assertEqual([a[1] for a in self.calls], ["convert", "check", "compare"])
        self.assertTrue(all(a[0] == "qemu-img" for a in self.calls))
        self.assertFalse(raw.evidence.verify_vm_artifact(self.root)["boot_verified"])

    def test_comparison_failure_leaves_no_receipt(self):
        def mismatch(argv, *, check):
            if argv[1] == "compare":
                raise subprocess.CalledProcessError(1, argv)
            self.fake(argv, check=check)
        with self.assertRaises(subprocess.CalledProcessError):
            self.convert(mismatch)
        self.assertFalse(self.receipt.exists())

    def test_size_mismatch_leaves_no_receipt(self):
        self.disk.write_bytes(bytes(512))
        with self.assertRaisesRegex(ValueError, "virtual size"):
            self.convert()
        self.assertFalse(self.receipt.exists())

    def test_existing_receipt_or_disk_cannot_be_replaced(self):
        for p in (self.qcow, self.receipt):
            p.write_bytes(b"keep")
            with self.assertRaises(ValueError):
                self.convert()
            self.assertEqual(p.read_bytes(), b"keep")
            p.unlink()
        self.assertFalse(self.calls)

    def test_hardlinked_input_refused(self):
        os.link(self.disk, self.root / "other")
        with self.assertRaises(ValueError):
            self.convert()
        self.assertFalse(self.calls)


if __name__ == "__main__":
    unittest.main()

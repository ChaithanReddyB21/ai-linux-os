"""Offline synthetic fixtures only; no VM image, host changes, or network required."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from tools import verify_download as verify


def sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


class DiskDownload(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.src = self.root / "raw parts"
        self.dest = self.root / "verified files"
        self.src.mkdir()
        self.dest.mkdir()
        self.manifest = self.src / verify.MANIFEST
        self.first = self.src / "Dusk.part001"
        self.final = self.dest / "Dusk.qcow2"
        self.chunks = [b"QFI\xfb\x00\r\n", b"\xff\x00abc\n\x1a", b"end"]
        self.disk = b"".join(self.chunks)
        self.data = {
            "schema": "dusk-disk-parts-v1",
            "file": self.final.name,
            "sha256": sha(self.disk),
            "bytes": len(self.disk),
            "parts": [],
        }
        for i, block in enumerate(self.chunks, 1):
            path = self.src / f"Dusk.part{i:03d}"
            path.write_bytes(block)
            self.data["parts"].append({"name": path.name, "bytes": len(block), "sha256": sha(block)})
        self.pin = self.write_manifest()

    def write_manifest(self, raw=None):
        if raw is None:
            raw = json.dumps(self.data).encode("utf-8")
        self.manifest.write_bytes(raw)
        return sha(raw)

    def cli(self, *args):
        return subprocess.run([sys.executable, "-I", "-B", verify.__file__,
                               self.src, self.dest, *args], capture_output=True,
                              text=True, timeout=15, check=False)

    def refuse(self, pin=None):
        with self.assertRaises((ValueError, OSError)):
            verify.assemble(self.src, self.dest, self.pin if pin is None else pin)
        self.assertEqual(list(self.dest.iterdir()), [])

    def test_cli_round_trip_and_no_clobber(self):
        cp = self.cli("--manifest-sha256", self.pin)
        self.assertEqual(cp.returncode, 0, cp.stderr)
        self.assertIn("Bootability was not tested", cp.stdout)
        self.assertEqual(self.final.read_bytes(), self.disk)
        if os.name != "nt":
            self.assertEqual(stat.S_IMODE(self.final.stat().st_mode) & 0o077, 0)
        self.final.write_bytes(b"keep this")
        cp = self.cli("--manifest-sha256", self.pin)
        self.assertNotEqual(cp.returncode, 0)
        self.assertIn("Refusing to overwrite", cp.stderr)
        self.assertEqual(self.final.read_bytes(), b"keep this")
        self.assertEqual(list(self.dest.iterdir()), [self.final])

    def test_multiblock_vmdk_and_one_part(self):
        self.data["file"] = "Dusk.vmdk"
        self.data["parts"] = self.data["parts"][:1]
        for name in ("Dusk.part002", "Dusk.part003"):
            (self.src / name).unlink()
        expanded = self.disk * (verify.BLOCK // len(self.disk) + 2)
        self.first.write_bytes(expanded)
        self.data["parts"][0].update(bytes=len(expanded), sha256=sha(expanded))
        self.data.update(bytes=len(expanded), sha256=sha(expanded))
        result = verify.assemble(self.src, self.dest, self.write_manifest())
        self.assertEqual(result, self.dest / "Dusk.vmdk")
        self.assertEqual(result.read_bytes(), expanded)

    def test_cli_requires_pin(self):
        self.assertNotEqual(self.cli().returncode, 0)
        self.assertEqual(list(self.dest.iterdir()), [])

    def test_wrong_pin_or_changed_manifest_bytes(self):
        for pin in ("", "0" * 64, self.pin.upper(), self.pin + "\n"):
            self.refuse(pin)
        self.manifest.write_bytes(self.manifest.read_bytes() + b"\n")
        self.refuse()

    def test_unexpected_or_missing_file(self):
        extra = self.src / "Dusk.part999"
        extra.write_bytes(b"extra")
        self.refuse()
        extra.unlink()
        self.first.unlink()
        self.refuse()

    def test_renamed_or_reordered_parts(self):
        for name in ("../Dusk.part001", "Dusk.part002", "Dusk.part000", r"C:\temp\x", "x:stream"):
            with self.subTest(name=name):
                self.data["parts"][0]["name"] = name
                self.refuse(self.write_manifest())
        self.data["parts"][0]["name"] = "Dusk.part001"
        self.data["parts"].reverse()
        self.refuse(self.write_manifest())

    def test_tamper_truncation_and_extension(self):
        for raw in (b"x" * len(self.chunks[0]), self.chunks[0][:-1], self.chunks[0] + b"x"):
            self.first.write_bytes(raw)
            self.refuse()

    def test_wrong_part_digest_despite_correct_disk_hash(self):
        self.data["parts"][-1]["sha256"] = "f" * 64
        self.refuse(self.write_manifest())

    def test_wrong_full_digest_despite_correct_parts(self):
        self.data["sha256"] = "f" * 64
        self.refuse(self.write_manifest())

    def test_reject_duplicate_keys_invalid_json_and_oversized_manifest(self):
        for raw in (b"{}", b"\xff", b"[", b" " * (verify.BLOCK + 1),
                    b'{"bytes":0,' + json.dumps(self.data).encode()[1:]):
            self.refuse(self.write_manifest(raw))

    def test_invalid_disk_metadata(self):
        for change in ({"file": "../out"}, {"file": "Dusk.exe"}, {"extra": True},
                       {"schema": "other"}, {"bytes": True}, {"bytes": len(self.disk) + 1},
                       {"sha256": "0"}, {"parts": []}, {"parts": [None] * 1000}):
            self.refuse(self.write_manifest(json.dumps({**self.data, **change}).encode()))

    def test_invalid_part_sizes(self):
        self.assertEqual(verify.MAX_PART, 1800 * 1024**2)
        for bad in (True, -1, 0, 1.0, "7", verify.MAX_PART + 1):
            self.data["parts"][0]["bytes"] = bad
            self.refuse(self.write_manifest())

    def test_symlink_rejected(self):
        other = self.root / "outside"
        self.first.rename(other)
        try:
            self.first.symlink_to(other)
        except OSError:
            self.skipTest("Symlinks unavailable")
        self.refuse()
        self.assertEqual(other.read_bytes(), self.chunks[0])

    def test_simulated_reparse_point_rejected(self):
        with mock.patch.object(Path, "lstat", return_value=mock.Mock(
                st_mode=stat.S_IFREG, st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT)):
            with self.assertRaises(ValueError):
                verify.check_entry(self.first)

    def test_same_folder_rejected(self):
        with self.assertRaises(ValueError):
            verify.assemble(self.src, self.src, self.pin)
        self.assertFalse((self.src / self.final.name).exists())

    def test_fsync_failure_cleans_up(self):
        with mock.patch.object(os, "fsync", side_effect=OSError("disk full")):
            self.refuse()

    def test_corrupt_persisted_bytes_never_become_final(self):
        real_open = verify.open_file

        def intervene(path, size):
            if path.name.endswith(".partial"):
                with path.open("r+b") as stream:
                    stream.write(b"\x00")
            return real_open(path, size)

        with mock.patch.object(verify, "open_file", side_effect=intervene):
            with self.assertRaisesRegex(ValueError, "Reassembled disk SHA-256 mismatch"):
                verify.assemble(self.src, self.dest, self.pin)
        self.assertEqual(list(self.dest.iterdir()), [])

    def test_destination_created_during_assembly_is_preserved(self):
        real_fsync = os.fsync

        def intervene(fd):
            real_fsync(fd)
            self.final.write_bytes(b"another writer")

        with mock.patch.object(os, "fsync", side_effect=intervene):
            with self.assertRaises(FileExistsError):
                verify.assemble(self.src, self.dest, self.pin)
        self.assertEqual(list(self.dest.iterdir()), [self.final])
        self.assertEqual(self.final.read_bytes(), b"another writer")


if __name__ == "__main__":
    unittest.main()

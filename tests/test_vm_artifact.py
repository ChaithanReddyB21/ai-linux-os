"""Parser fixtures only: these private temporary bytes are not images or boot tests."""
import hashlib
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from tools import verify_vm_artifact as vm


def _qcow_header(version=3):
    buf = bytearray(4 * 4096)
    struct.pack_into(">4sIQIIQIIQQIIQ", buf, 0, b"QFI\xfb", version, 0, 0, 12, 1024**2,
                     0, 1, 4096, 8192, 1, 0, 0)
    if version == 3:
        struct.pack_into(">II", buf, 96, 4, 112)
    return buf


def _iso_descriptors():
    sectors = 23
    buf = bytearray(sectors * 2048)
    pvd, boot, end, table = (index * 2048 for index in (16, 17, 18, 19))
    buf[pvd:pvd + 7] = b"\x01CD001\x01"
    struct.pack_into("<I", buf, pvd + 80, sectors)
    struct.pack_into(">I", buf, pvd + 84, sectors)
    buf[pvd + 128:pvd + 132] = b"\0\x08\x08\0"
    buf[boot:boot + 7] = b"\x00CD001\x01"
    buf[boot + 7:boot + 30] = b"EL TORITO SPECIFICATION"
    struct.pack_into("<I", buf, boot + 71, 19)
    buf[end:end + 7] = b"\xffCD001\x01"
    buf[table] = 1
    buf[table + 30:table + 32] = b"\x55\xaa"
    checksum = -sum(struct.unpack_from("<16H", buf, table)) % 65536
    struct.pack_into("<H", buf, table + 28, checksum)
    struct.pack_into("<BBH", buf, table + 64, 0x91, 0xEF, 1)
    buf[table + 96] = 0x88
    struct.pack_into("<I", buf, table + 104, 20)
    return buf


class EvidenceTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.out = self.root / "out"
        self.out.mkdir()
        self.manifest = self.root / vm.DEFAULT_MANIFEST

    def stage(self, content=None, kind="qcow2", **changes):
        if content is None:
            content = _qcow_header()
        self.disk = self.out / ("header-fixture." + kind)
        self.disk.write_bytes(content)
        data = dict(version=1, kind=kind, artifact="out/" + self.disk.name, bytes=len(content),
                    sha256=hashlib.sha256(content).hexdigest(), architecture="x86_64")
        data.update(changes)
        self.manifest.write_text(json.dumps(data), encoding="utf-8")
        return data

    def verify(self, status):
        result = vm.verify_vm_artifact(self.root)
        self.assertEqual(result["status"], status)
        self.assertEqual(result["ok"], status == "header_verified")
        for flag in ("boot_verified", "installer_verified", "architecture_verified"):
            self.assertFalse(result[flag])
        return result

    def test_missing_is_failure_even_if_an_oci_proof_exists(self):
        (self.out / "index.json").write_text('{"schemaVersion":2}', encoding="utf-8")
        self.verify("manifest_missing")
        self.stage()
        self.disk.rename(self.out / "ignored.qcow2")
        self.verify("artifact_missing")

    def test_digest_and_exact_size_precede_header_parsing(self):
        with patch.object(vm, "_qcow", side_effect=AssertionError("untrusted parse")):
            self.stage(sha256="f" * 64)
            self.assertFalse(self.verify("sha256_mismatch")["sha256_verified"])
            self.stage(bytes=12)
            self.verify("size_mismatch")
            self.stage(bytes=vm.MAX_BYTES + 1)
            self.verify("manifest_invalid")

    def test_versions_and_feature_names(self):
        for version in (2, 3):
            buf = _qcow_header(version)
            struct.pack_into(">II", buf, 72 if version == 2 else 112, 0x6803F857, 48)
            data = self.stage(buf)
            result = self.verify("header_verified")
            self.assertTrue(result["sha256_verified"])
            self.assertEqual(result["sha256"], data["sha256"])
            self.assertEqual(result["virtual_bytes"], 1024**2)
            self.assertEqual(result["qcow_version"], version)
            self.assertEqual(self.disk.read_bytes(), buf)

    def test_rejects_backing_encryption_external_snapshots_and_bad_layout(self):
        for pos, fmt, value, status in (
            (8, "Q", 128, "backing_rejected"), (16, "I", 8, "backing_rejected"),
            (32, "I", 2, "encryption_rejected"), (20, "I", 63, "cluster_invalid"),
            (24, "Q", vm.MAX_BYTES + 512, "virtual_size_invalid"),
            (60, "I", 1, "snapshots_rejected"), (72, "Q", 4, "features_rejected"),
            (72, "Q", 1, "features_rejected"), (88, "Q", 2, "features_rejected"),
            (40, "Q", 8192, "metadata_invalid"), (48, "Q", 65536, "metadata_invalid"),
            (112, "I", 0x44415441, "extension_rejected"), (100, "I", 105, "header_invalid"),
        ):
            with self.subTest(field=pos, value=value):
                buf = _qcow_header()
                struct.pack_into(">" + fmt, buf, pos, value)
                self.stage(buf)
                self.verify(status)

    def test_descriptor_catalog_and_efi_checks(self):
        self.stage(_iso_descriptors(), "iso")
        self.assertTrue(self.verify("header_verified")["efi_entry"])
        for offset, value, status in (
            (16 * 2048 + 40, b"AARCH64", "architecture_conflict"),
            (16 * 2048 + 84, b"\x80", "iso_geometry_invalid"),
            (17 * 2048 + 7, b"X", "boot_record_missing"),
            (19 * 2048 + 30, b"X", "catalog_invalid"),
            (19 * 2048 + 65, b"\x00", "efi_entry_missing"),
        ):
            buf = _iso_descriptors()
            buf[offset:offset + len(value)] = value
            self.stage(buf, "iso")
            self.verify(status)


    def test_renaming_other_content_is_insufficient(self):
        self.stage(b"QFI\xfb")
        self.verify("header_truncated")
        self.stage(_iso_descriptors(), "qcow2")
        self.verify("header_invalid")
        self.stage(_qcow_header(), "iso")
        self.verify("header_invalid")
        self.stage(b'{"schemaVersion":2}'.ljust(4096, b" "))
        self.verify("header_invalid")

    def test_bounded_strict_manifest_and_architecture(self):
        for bad in ({"bytes": True}, {"version": 1.0}, {"extra": False},
                    {"sha256": "0" * 63}, {"sha256": None}):
            self.stage(**bad)
            self.verify("manifest_invalid")
        self.stage(architecture="aarch64")
        self.verify("architecture_unsupported")
        for malformed in (b"{", b"", b"x" * 4097, b"\xff", b'{"kind":1,"kind":2}'):
            self.manifest.write_bytes(malformed)
            self.verify("manifest_invalid")

    def test_named_project_paths_only(self):
        for name in ("../secret.qcow2", "out//disk.qcow2", "out/../disk.qcow2", "out/NUL.qcow2",
                     "out/disk:stream.qcow2", r"out\disk.qcow2", "C:/disk.qcow2", "/x.qcow2",
                     "out/a./disk.qcow2", "out/disk.iso", "out/*.qcow2"):
            self.stage(artifact=name)
            self.verify("unsafe_path")
        for manifest in ("other/file.json", "out/nested/a.json", "../out/a.json"):
            self.assertEqual(vm.verify_vm_artifact(self.root, manifest)["status"], "unsafe_path")

    def test_hard_links_blocked(self):
        self.stage()
        os.link(self.disk, self.root / "elsewhere")
        self.verify("unsafe_file")

    def test_directory_alias_not_followed(self):
        self.stage(artifact="out/alias/header-fixture.qcow2")
        actual = self.root / "elsewhere"
        actual.mkdir()
        self.disk.rename(actual / self.disk.name)
        alias = self.out / "alias"
        if os.name == "nt":
            import _winapi
            _winapi.CreateJunction(str(actual), str(alias))
        else:
            alias.symlink_to(actual, target_is_directory=True)
        with patch.object(vm, "_digest", side_effect=AssertionError("alias followed")):
            self.assertFalse(vm.verify_vm_artifact(self.root)["ok"])

    @unittest.skipUnless(os.name == "posix", "POSIX FIFO")
    def test_special_file_not_opened(self):
        self.stage()
        self.disk.rename(self.out / "old")
        os.mkfifo(self.disk)
        self.verify("unsafe_file")

    def test_standalone_cli_emits_single_json_value_and_meaningful_exit_code(self):
        local = self.root / "tools" / "verify_vm_artifact.py"
        local.parent.mkdir()
        with Path(vm.__file__).open("rb") as f:
            local.write_bytes(f.read(65536))
        for code, status in ((1, "manifest_missing"), (0, "header_verified")):
            if code == 0:
                self.stage()
            proc = subprocess.run([sys.executable, "-I", "-B", str(local),
                                   "--manifest", vm.DEFAULT_MANIFEST], cwd=self.root,
                                  capture_output=True, timeout=15)
            self.assertEqual(proc.returncode, code, proc.stderr)
            self.assertEqual(json.loads(proc.stdout)["status"], status)


if __name__ == "__main__":
    unittest.main()

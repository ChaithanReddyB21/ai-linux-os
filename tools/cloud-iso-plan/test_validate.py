"""Synthetic contract only. Does not run Podman, osbuild, an installer or a VM."""
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SPEC = importlib.util.spec_from_file_location("dusk_iso_plan", HERE / "validate.py")
gate = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(gate)
FIXTURE = HERE / "synthetic-plan.json"
RAW = FIXTURE.read_bytes()
A = "sha256:" + "a" * 64
B = "sha256:" + "b" * 64


def edits(value):
    """Systematically delete each field and sequence element, including defaults."""
    if isinstance(value, dict):
        for key, child in value.items():
            yield {k: v for k, v in value.items() if k != key}
            for edit in edits(child):
                yield {**value, key: edit}
    elif isinstance(value, list):
        for i, child in enumerate(value):
            yield value[:i] + value[i+1:]
            for edit in edits(child):
                yield value[:i] + [edit] + value[i+1:]


class Plan(unittest.TestCase):
    def reject(self, raw, a=A, b=B):
        with self.assertRaises((ValueError, RecursionError)):
            gate.validate(raw, a, b)

    def test_contract(self):
        gate.validate(RAW, A, B)
        gate.validate(RAW.replace(b"23AF4960", b"fedc9501"), A, B)

    def test_two_local_images(self):
        for a, b in ((A, A), (B, A), (A, "a"), ("sha256:" + "A"*64, B),
                     (A, B + "\n"), (None, B), (A, "sha256:" + "c"*64)):
            self.reject(RAW, a, b)

    def test_delete_every_part(self):
        for i, doc in enumerate(edits(json.loads(RAW))):
            with self.subTest(deletion=i):
                self.reject(json.dumps(doc).encode())
        self.assertGreater(i, 150)

    def test_protocol(self):
        for raw in (b"", b"\xff", b"null", b"[]", b"[" * 2000, RAW + b"{}",
                    RAW + b" " * gate.LIMIT, RAW.replace(b'"version": "2"', b'"version":"2","version":"2"'),
                    RAW.replace(b'"timeout":5', b'"timeout":5,"timeout":5'),
                    RAW.replace(b'"timeout":5', b'"timeout":NaN'),
                    RAW.replace(b'"timeout":5', b'"timeout":5.0')):
            self.reject(raw)

    def test_source_and_outputs(self):
        for old, new in (
            ("fedora45-v1", "latest"), ("dev-121b2bc29264ef4a", "latest"),
            ("org.osbuild.containers-storage", "org.osbuild.containers"),
            ('"destination":{"type":"containers-storage"}', '"destination":{"type":"oci"}'),
            ("org.osbuild.skopeo", "org.osbuild.users"),
            ("org.osbuild.selinux", "org.osbuild.copy"), ('"test":false', '"test":0'),
            ("23AF4960", "0011"), ("7.3.8-300.fc45", "7.3.9-300.fc45"),
            ("usr/lib/sysimage/rpm/.*", "var/lib/containers/.*"),
            ("name:efiboot-tree", "name:os-tree"), ("images/efiboot.img", "/dev/sda"),
            ('"lock":true', '"lock":1'), ('"size":40960', '"size":40961'),
            ('"name":"os-tree"', '"name":"build"'), ("install.iso", "../install.iso"),
            ("x86_64", "aarch64"), ("name:bootiso-tree", "name:os-tree"),
        ):
            with self.subTest(change=new):
                self.assertIn(old.encode(), RAW)
                self.reject(RAW.replace(old.encode(), new.encode(), 1))

    def test_both_boot_menus(self):
        for pipe, index in ((2, 0), (3, 4)):
            for flag in ("test", "fips", "install", "troubleshooting"):
                doc = json.loads(RAW)
                doc["pipelines"][pipe]["stages"][index]["options"][flag] = True
                self.reject(json.dumps(doc).encode())
            for arg in ("enforcing=0", "selinux=0", "inst.ks=https://example.invalid",
                        "$" + "{root}", "init=/bin/sh", "\n", "inst.webui.remote"):
                doc = json.loads(RAW)
                menu = doc["pipelines"][pipe]["stages"][index]["options"]["custom"]
                menu[0]["linux"] += " " + arg
                self.reject(json.dumps(doc).encode())

    def test_unexpected_properties(self):
        for path, key, value in [
            ((), "additional", 1), (("sources",), "org.osbuild.curl", {}),
            (("pipelines", 2), "runner", "extra"),
            (("pipelines", 1, "stages", 1), "devices", {}),
            (("pipelines", 1, "stages", 1, "options", "destination"), "storage-path", "/tmp"),
        ]:
            doc = json.loads(RAW)
            obj = doc
            for part in path:
                obj = obj[part]
            obj[key] = value
            self.reject(json.dumps(doc).encode())

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux file handling")
    def test_cli(self):
        def invoke(path, *ids):
            return subprocess.run([sys.executable, "-I", "-B", str(HERE / "validate.py"),
                                   str(path), *ids], timeout=4, capture_output=True)
        passed = invoke(FIXTURE, A, B)
        self.assertEqual(passed.returncode, 0, passed.stderr)
        self.assertIn(b"PLAN_ONLY_NO_MEDIA_OR_BOOT", passed.stdout)
        with tempfile.TemporaryDirectory() as td:
            folder = Path(td)
            (folder / "link").symlink_to(FIXTURE)
            os.mkfifo(folder / "pipe")
            (folder / "bad").write_bytes(b"DO_NOT_ECHO_THIS")
            for path in (folder / "bad", folder / "link", folder / "pipe", folder, folder / "missing"):
                result = invoke(path, A, B)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(result.stderr.strip(), b"BLOCKED ISO_PLAN_VALIDATION")
                self.assertFalse(result.stdout)
        self.assertNotEqual(invoke(FIXTURE, A).returncode, 0)


if __name__ == "__main__":
    unittest.main()


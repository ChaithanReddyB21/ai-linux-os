"""Offline NoCloud checks; synthetic public bytes only, no guest or mount."""
import base64
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


SCRIPT = Path(__file__).resolve().parents[1] / "os/prepare_builder_seed.py"
spec = importlib.util.spec_from_file_location("builder_seed", SCRIPT)
seed = importlib.util.module_from_spec(spec)
spec.loader.exec_module(seed)

WIRE = struct.pack(">I11sI32s", 11, b"ssh-ed25519", 32, bytes(range(32)))
KEY = b"ssh-ed25519 " + base64.b64encode(WIRE)
BLOCK = 2048


class BuilderSeedTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name).resolve()
        self.pub = self.tmp / "sample.pub"
        self.out = self.tmp / "seed.iso"
        self.pub.write_bytes(KEY + b" drop-this-comment: # no YAML\r\n")

    def read_iso(self):
        """Independently traverse the Joliet tree rather than reuse writer offsets."""
        raw = self.out.read_bytes()
        self.assertEqual(len(raw) % BLOCK, 0)
        self.assertEqual(raw[:16 * BLOCK], bytes(16 * BLOCK))
        primary = raw[16 * BLOCK:17 * BLOCK]
        joliet = raw[17 * BLOCK:18 * BLOCK]
        self.assertEqual(primary[:7], b"\x01CD001\x01")
        self.assertEqual(primary[40:72].rstrip(), b"CIDATA")
        self.assertEqual(joliet[:7], b"\x02CD001\x01")
        self.assertEqual(joliet[40:72].decode("utf-16-be").rstrip(), "CIDATA")
        self.assertEqual(joliet[88:91], b"%/E")
        self.assertEqual(raw[18 * BLOCK:18 * BLOCK + 7], b"\xffCD001\x01")
        for volume in (primary, joliet):
            blocks = len(raw) // BLOCK
            self.assertEqual(volume[80:88], struct.pack("<I", blocks) + struct.pack(">I", blocks))
            self.assertEqual(volume[128:132], b"\0\x08\x08\0")
            root = int.from_bytes(volume[158:162], "little")
            for start, order in ((140, "little"), (148, "big")):
                table = int.from_bytes(volume[start:start + 4], order) * BLOCK
                self.assertEqual(raw[table:table + 2], b"\x01\0")
                self.assertEqual(int.from_bytes(raw[table + 2:table + 6], order), root)

        directory = int.from_bytes(joliet[158:162], "little") * BLOCK
        position = directory
        found = {}
        while position < directory + BLOCK and raw[position]:
            length = raw[position]
            self.assertGreaterEqual(length, 34)
            record = raw[position:position + length]
            position += length
            if record[25] & 2:
                self.assertIn(record[33:34], (b"\0", b"\x01"))
                continue
            name = record[33:33 + record[32]].decode("utf-16-be")
            offset = int.from_bytes(record[2:6], "little") * BLOCK
            size = int.from_bytes(record[10:14], "little")
            self.assertLessEqual(offset + size, len(raw))
            self.assertNotIn(name, found)
            found[name] = raw[offset:offset + size]
        self.assertSetEqual(set(found), {"meta-data", "user-data"})
        self.assertNotIn(b"drop-this-comment", raw)
        header, content = found["user-data"].split(b"\n", 1)
        self.assertEqual(header, b"#cloud-config")
        return json.loads(found["meta-data"]), json.loads(content)

    def test_private_publickey_only_seed(self):
        result = seed.prepare(self.pub, self.out)
        meta, user = self.read_iso()
        self.assertEqual(meta["local-hostname"], "aios-builder")
        self.assertRegex(meta["instance-id"], r"^aios-builder-[0-9a-f]{32}$")
        self.assertEqual(result["instance_id"], meta["instance-id"])
        self.assertEqual(result["sha256"], hashlib.sha256(self.out.read_bytes()).hexdigest())
        self.assertFalse(result["boot_verified"])
        self.assertFalse(result["guest_admin"])
        self.assertEqual(user["users"], [{"name": "builder", "shell": "/bin/bash",
                                          "lock_passwd": True, "ssh_authorized_keys": [KEY.decode()]}])
        self.assertTrue(user["disable_root"])
        self.assertFalse(user["ssh_pwauth"])
        self.assertFalse(user["allow_public_ssh_keys"])
        self.assertTrue(user["ssh_deletekeys"])
        self.assertSetEqual(set(user), {"users", "disable_root", "ssh_pwauth", "ssh_deletekeys",
                                        "allow_public_ssh_keys", "write_files"})
        policy, = user["write_files"]
        self.assertEqual(policy["path"], "/etc/ssh/sshd_config.d/00-aios-builder.conf")
        self.assertEqual(policy["permissions"], "0600")
        for rule in ("AllowUsers builder", "PermitRootLogin no", "PasswordAuthentication no",
                     "KbdInteractiveAuthentication no", "AuthenticationMethods publickey",
                     "PermitEmptyPasswords no", "DisableForwarding yes"):
            self.assertIn(rule, policy["content"].splitlines())
        if os.name == "posix":
            self.assertEqual(self.out.stat().st_mode & 0o777, 0o600)

    def test_guest_admin_is_explicit_and_new_instance_per_run(self):
        normal = seed.prepare(self.pub, self.tmp / "normal.iso")
        result = subprocess.run([sys.executable, "-B", str(SCRIPT), "--public-key", str(self.pub),
                                 "--output", str(self.out), "--guest-admin"],
                                check=True, capture_output=True, text=True, timeout=10)
        info = json.loads(result.stdout)
        meta, user = self.read_iso()
        self.assertNotIn(KEY.decode(), result.stdout)
        self.assertTrue(info["guest_admin"])
        self.assertNotEqual(normal["instance_id"], meta["instance-id"])
        self.assertEqual(normal["key_fingerprint"], info["key_fingerprint"])
        account, = user["users"]
        self.assertEqual(account["name"], "builder")
        self.assertEqual(account["sudo"], ["ALL=(ALL) NOPASSWD:ALL"])
        self.assertTrue(account["lock_passwd"])
        self.assertFalse(user["ssh_pwauth"])

    def test_reject_bad_or_multiple_keys_without_writing(self):
        bad = [b"-----BEGIN OPENSSH PRIVATE KEY-----", b"", KEY + b"\n" + KEY,
               b"command=test " + KEY, b"ssh-ed25519 not!base64", KEY + b"\nusers: []",
               KEY + b"\0", KEY + b" " * 5000, b"ssh-rsa " + base64.b64encode(WIRE)]
        for blob in (WIRE[:-1], WIRE + b"x", WIRE.replace(b"ed25519", b"ed25518"),
                     WIRE[:-32] + bytes(32)):
            bad.append(b"ssh-ed25519 " + base64.b64encode(blob))
        for i, payload in enumerate(bad):
            with self.subTest(case=i):
                self.pub.write_bytes(payload)
                with self.assertRaises(ValueError):
                    seed.prepare(self.pub, self.out, True)
                self.assertFalse(self.out.exists())

    def test_preserve_existing_output_and_reject_checkout(self):
        self.out.write_bytes(b"original")
        with self.assertRaises(ValueError):
            seed.prepare(self.pub, self.out)
        self.assertEqual(self.out.read_bytes(), b"original")
        with patch.object(seed, "ROOT", self.tmp):
            with self.assertRaises(ValueError):
                seed.prepare(self.pub, self.tmp / "checked-in.iso")
            (self.tmp / ".state").mkdir()
            seed.prepare(self.pub, self.tmp / ".state" / "ignored.iso")
        with self.assertRaises(ValueError):
            seed.prepare(self.pub, self.tmp / "not-an-iso.txt")
        with self.assertRaises(ValueError):
            seed.seed_iso(b"x", b"y" * (BLOCK + 1))

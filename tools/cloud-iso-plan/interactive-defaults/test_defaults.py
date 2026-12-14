"""Offline-bound safety contract, not an installer or disk-writing test."""
import importlib.util
import os
from pathlib import Path
import tempfile
import unittest

spec = importlib.util.spec_from_file_location("dusk_defaults", Path(__file__).with_name("check_defaults.py"))
d = importlib.util.module_from_spec(spec)
spec.loader.exec_module(d)


class Policy(unittest.TestCase):
    def test_canonical_file(self):
        data = d.read_defaults(Path(__file__).resolve().parent, False)
        d.check(data)
        self.assertEqual(data, d.EXPECTED)
        self.assertEqual(data.count(b"\n"), 1)

    def test_rejects_mutations(self):
        s = d.EXPECTED
        for variant in (None, b"", s[:-1], s[:-1] + b"\r\n", s + b"\n", b"\xef\xbb\xbf" + s,
                        s + b"\0", s + s, s.decode(), s.replace(b" ", b"\t"),
                        s.replace(b"containers-storage:", b"registry:"), s.replace(b"containers-storage:", b""),
                        s.replace(b"localhost/", b"example.net/"), s.replace(b"dev-121b2bc29264ef4a", b"latest", 1),
                        s.replace(b"--target-imgref ", b"--target-imgref registry:"),
                        s.replace(b"--target-imgref ", b"--target-imgref mirror/"),
                        s[:-1] + b" --composefs\n", s[:-1] + b" --bootloader=none\n",
                        s.replace(b"\n", b"\\\nother\n"), b" " * 4096 + s):
            with self.subTest(kind=type(variant), length=len(variant) if variant is not None else None):
                with self.assertRaises(d.Rejected):
                    d.check(variant)

    def test_rejects_automation_and_includes_before_parser(self):
        for line in (b"clearpart --all --initlabel", b"zerombr", b"autopart", b"ignoredisk --only-use=vda",
                     b"part / --grow", b"reqpart", b"rootpw --lock", b"user --name=test",
                     b"cmdline", b"graphical --non-interactive", b"reboot", b"network --bootproto=dhcp",
                     b"%include /etc/other.ks", b"%ksappend https://example.invalid/other",
                     b"%pre\ntrue\n%end", b"%post\ntrue\n%end", b"%packages\n%end", b"# comment"):
            for data in (line + b"\n" + d.EXPECTED, d.EXPECTED + line + b"\n"):
                with self.subTest(line=line):
                    with self.assertRaisesRegex(d.Rejected, "^UNREVIEWED_DEFAULTS$"):
                        d.check_f45(data)

    def test_extracted_tree(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root.joinpath(*d.IN_TREE)
            target.parent.mkdir(parents=True)
            target.write_bytes(d.EXPECTED)
            target.chmod(0o644)
            d.check(d.read_defaults(root, True))
            for mode in (0o666, 0o664, 0o755, 0o4644):
                target.chmod(mode)
                with self.assertRaises(d.Rejected):
                    d.read_defaults(root, True)
            target.chmod(0o644)
            other = root / "other"
            os.link(target, other)
            with self.assertRaises(d.Rejected):
                d.read_defaults(root, True)
            target.unlink()
            target.symlink_to(other)
            with self.assertRaises(d.Rejected):
                d.read_defaults(root, True)
            target.unlink()
            os.mkfifo(target)
            with self.assertRaises(d.Rejected):
                d.read_defaults(root, True)

    def test_automated_overrides(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root.joinpath(*d.IN_TREE)
            target.parent.mkdir(parents=True)
            target.write_bytes(d.EXPECTED)
            for other in (root / "ks.cfg", root / "run/install/ks.cfg"):
                other.parent.mkdir(exist_ok=True, parents=True)
                for symlink in (False, True):
                    if symlink:
                        other.symlink_to(root / "not-there")
                    else:
                        other.write_bytes(b"")
                    with self.assertRaisesRegex(d.Rejected, "^AUTOMATED_OVERRIDE$"):
                        d.read_defaults(root, True)
                    other.unlink()
            d.check(d.read_defaults(root, True))

    def test_parent_symlink(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            other = root / "other"
            other.mkdir()
            (other / d.NAME).write_bytes(d.EXPECTED)
            (root / "usr/share").mkdir(parents=True)
            (root / "usr/share/anaconda").symlink_to(other, target_is_directory=True)
            with self.assertRaises(OSError):
                d.read_defaults(root, True)

    def test_parser_if_present(self):
        if importlib.util.find_spec("pykickstart") is None:
            self.skipTest("pykickstart is not installed; use --f45 to require syntax validation")
        d.check_f45(d.EXPECTED)


if __name__ == "__main__":
    unittest.main()

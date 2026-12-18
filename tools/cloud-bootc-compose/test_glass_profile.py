"""Offline fixture, integrity and receipt contracts. No real VM or blur claim."""
import hashlib
from contextlib import redirect_stdout
import io
import os
from pathlib import Path
import stat
import tempfile
from types import SimpleNamespace
import textwrap
import unittest
from unittest.mock import patch

import glass_profile as g
import plasma as stock


class GlassProfile(unittest.TestCase):
    def setUp(self):
        self.p = g.build_profile()

    def test_pins_and_fails_closed_before_loading(self):
        raw = Path(stock.__file__).read_bytes()
        self.assertEqual(hashlib.sha256(raw).hexdigest(), g.PLASMA_SHA)
        for bad in (raw + b"\n", raw.replace(b"PrivateNetwork=yes", b"PrivateNetwork=no")):
            with self.assertRaisesRegex(ValueError, "PINNED_PLASMA_PROFILE"):
                g.profile_source(bad)

    def test_disposable_config_only_and_authentic_observer(self):
        self.assertIn(r'file(cfg / "plasmarc", b"[Theme]\nname=dusk-glass\n")', self.p.SETUP)
        self.assertIn(r'file(cfg / "plasmarc", b"[Theme]\nname=breeze-dark\n")', stock.SETUP)
        self.assertEqual(self.p.OBSERVE.replace('theme === "dusk-glass"', 'theme === "breeze-dark"')
                         .replace(g.GLASS, g.STOCK), stock.OBSERVE)
        self.assertEqual(tuple(g.STOCK if x == g.GLASS else x for x in self.p.STAGES), stock.STAGES)
        self.assertEqual(self.p.PROBES, stock.PROBES)
        for s in (self.p.SETUP, self.p.OBSERVE):
            compile(s, "<unexecuted-guest-fixture>", "exec")

    def test_shell_and_host_contracts_remain_intact(self):
        nonce = "d" * 32
        for setup in (True, False):
            a, b = (m.make_unit(nonce, setup) for m in (self.p, stock))
            def bounds(u):
                return [line for line in u.splitlines() if not line.startswith("StandardInputData=")]
            self.assertEqual(bounds(a), bounds(b))
        # Both profiles must fit the *original* SMBIOS ceiling without launching.
        for accel in ("tcg", "kvm"):
            args = self.p.arguments(accel, nonce)
            self.assertEqual(len([v for v in args if v == "-smbios"]), 3)

    def test_graphite_is_not_glass_and_incomplete_is_not_pass(self):
        n = "d" * 32
        def raw(stages):
            return "".join("DUSKDESK:" + n + ":" + s + "\n" for s in stages).encode()
        self.assertEqual(tuple(self.p.markers(raw(self.p.STAGES), n, True)), self.p.STAGES)
        for stages in (stock.STAGES, self.p.STAGES[:-1], (g.GLASS,), ()):
            with self.assertRaises(self.p.Failure):
                self.p.markers(raw(stages), n, True)
        with self.assertRaises(stock.Failure):
            stock.markers(raw(self.p.STAGES), n, True)

    def test_real_files_or_fail_closed(self):
        # Remap paths in a temp root but run the same guard as the guest. Use
        # synthetic bytes & pins solely for these controlled failure conditions.
        for case in ("good", "mutation", "missing", "file_link", "dir_link", "mode",
                     "bad_owner", "user_shadow", "local_shadow"):
            with self.subTest(case=case), tempfile.TemporaryDirectory() as t:
                root = Path(t)
                home = root / "home/session"
                home.mkdir(parents=True)
                P = lambda s: root / s.lstrip("/")
                style = P("/usr/share/plasma/desktoptheme/dusk-glass")
                old = Path.stat
                def fake_stat(p, *args, **kwargs):
                    st = old(p, *args, **kwargs)
                    if p.is_relative_to(root) or p in root.parents:
                        values = list(st)
                        # Synthetic root ancestors represent the guest root, not /tmp.
                        if p == root or p in root.parents:
                            values[0] = stat.S_IFDIR | 0o755
                        values[4] = 1001 if case == "bad_owner" and p == style else 0
                        return os.stat_result(values)
                    return st
                src = g.VERIFY
                for name, sha in g.ASSETS:
                    f = style / name
                    f.parent.mkdir(parents=True, exist_ok=True)
                    # Identical SVG pins intentionally share bytes.
                    payload = sha.encode()
                    f.write_bytes(payload)
                    src = src.replace(sha, hashlib.sha256(payload).hexdigest())
                f = style / "widgets/panel-background.svg"
                if case == "mutation": f.write_text("different")
                if case == "missing": f.unlink()
                if case == "file_link":
                    twin = f.rename(f.with_name("other.svg")); f.symlink_to(twin)
                if case == "dir_link":
                    d = f.parent; twin = d.rename(d.with_name("other")); d.symlink_to(twin)
                if case == "mode": f.chmod(0o666)
                if case in ("user_shadow", "local_shadow"):
                    d = (home / ".local/share" if case == "user_shadow" else P("/usr/local/share"))
                    (d / "plasma/desktoptheme/dusk-glass").mkdir(parents=True)
                def guard(ok):
                    if not ok: raise ValueError("refused")
                ns = dict(home=home, P=P, style=style, os=os, stat=stat, hashlib=hashlib, guard=guard)
                with patch.object(Path, "stat", fake_stat):
                    if case == "good":
                        exec(textwrap.dedent(src), ns)
                    else:
                        with self.assertRaises((ValueError, OSError)): exec(textwrap.dedent(src), ns)


    def test_receipt_is_exact_and_has_no_public_frame_data(self):
        frame = "PASS QMP_FRAME 1440x900 SHA256 " + "b" * 64
        good = "\n".join((*g.FIXED, frame, ""))
        g.admit_receipt(good)
        for bad in (good.replace(g.GLASS, g.STOCK), good[:-1], good + "\n",
                    good.replace("1440x900", "799x900"), good.replace("1440x900", "1440x2561"),
                    good.replace(frame, "private output"), good.replace("\n", "\r\n")):
            with self.assertRaisesRegex(ValueError, "GLASS_RECEIPT"):
                g.admit_receipt(bad)
        with tempfile.TemporaryDirectory() as tmp:
            stage = Path(tmp) / "dusk.1234Abcd"
            stage.mkdir(mode=0o700)
            disk = stage / "out/dusk/dusk.qcow2"
            disk.parent.mkdir(parents=True)
            disk.write_bytes(b"fake: should never reach QEMU")
            def fake_run(*argv):
                self.assertEqual(argv, (disk,))  # no optional output frame
                print(good, end="")
            output = io.StringIO()
            with redirect_stdout(output):
                g.verify_private(SimpleNamespace(verify=fake_run), stage)
            self.assertEqual(output.getvalue(), "")
            with self.assertRaisesRegex(ValueError, "GLASS_RECEIPT"):
                g.verify_private(SimpleNamespace(verify=lambda _: print("private anomaly")), stage)
            actual = disk.rename(disk.with_name("elsewhere.qcow2"))
            disk.symlink_to(actual)
            with self.assertRaisesRegex(ValueError, "GLASS_DISK"):
                g.verify_private(SimpleNamespace(verify=fake_run), stage)


    def test_guest_failure_output_is_typed_only(self):
        for msg, expected in (("SETUP_DUSK_LAYOUT", "SETUP"), ("NOT_READY_DUSK_THEME", "THEME"),
                              ("BLANK_FRAME_SEAT_YES_DRM_ON", "FRAME"),
                              ("SECRET_NOT_READY_DUSK_THEME", "HOST"), ("GUEST_TIMEOUT", "DEADLINE")):
            self.assertEqual(g.issue(self.p.Failure(msg), self.p), expected)
        self.assertEqual(g.issue(RuntimeError("NOT_READY_DUSK_THEME"), self.p), "HOST")


if __name__ == "__main__":
    unittest.main()

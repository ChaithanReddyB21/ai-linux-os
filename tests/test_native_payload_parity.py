"""Recipe/file closure, opt-in base checks and negative archive fixtures."""
import importlib.util
import io
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
CHECK = ROOT / "tools/check_native_payload.py"
spec = importlib.util.spec_from_file_location("native_payload", CHECK)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


class NativePayloadParity(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.layer = Path(cls.tmp.name) / "app.tar"
        subprocess.run([sys.executable, "-B", str(ROOT / "os/export_layer.py"), str(cls.layer)],
                       check=True, capture_output=True, timeout=20)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def check_cli(self, *args):
        return subprocess.run([sys.executable, "-IB", str(CHECK), "--layer", str(self.layer),
                               *map(str, args)], capture_output=True, text=True, timeout=20)

    def add_exe(self, name):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"not executed\n")
        path.chmod(0o755)
        return path

    def test_real_export_and_source_parity_without_vm(self):
        run = self.check_cli()
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn("NOT checked", run.stdout)
        self.assertIn("VM boot: NOT verified", run.stdout)

    def test_quick_add_required_but_chooser_optional_unless_requested(self):
        for name in mod.BASE_TOOLS:
            if name != "usr/bin/kdialog":
                self.add_exe(name)
        def run(*args):
            return self.check_cli("--base-root", self.root, *args)
        self.assertIn("usr/bin/kdialog", run().stderr)
        kd = self.add_exe("usr/bin/kdialog")
        self.assertEqual(run().returncode, 0)
        kd.chmod(0o644)
        self.assertIn("usr/bin/kdialog", run().stderr)
        kd.chmod(0o755)
        self.assertIn("style chooser", run("--require-style").stderr)
        for tool in mod.STYLE_TOOLS:
            exe = self.add_exe(tool)
            self.assertEqual(run("--require-style").returncode, 0)
            exe.unlink()
        recipe = (ROOT / "os/Containerfile").read_text()
        self.assertIn("test -f /usr/bin/kdialog && test -x /usr/bin/kdialog &&", recipe)
        self.assertIn("TryExec=/usr/bin/kdialog",
                      (ROOT / "desktop/plasma/ai-linux-os-add-today.desktop").read_text())

    def test_malformed_quick_add_dependency_never_passes_cli(self):
        # The foreign executable must never be run, and a symlink outside the
        # proposed image must never satisfy it, even if that target exists.
        for name in mod.BASE_TOOLS:
            if name != "usr/bin/kdialog":
                self.add_exe(name)
        kd = self.root / "usr/bin/kdialog"
        for target in ("kdialog", "missing", "/bin/sh", "../../../bin/sh", "../"):
            with self.subTest(target=target):
                kd.symlink_to(target)
                run = self.check_cli("--base-root", self.root)
                self.assertNotEqual(run.returncode, 0)
                self.assertIn("base lacks required executable: usr/bin/kdialog", run.stderr)
                kd.unlink()
        self.add_exe("usr/libexec/real-kdialog")
        kd.symlink_to("/usr/libexec/real-kdialog")
        self.assertEqual(self.check_cli("--base-root", self.root).returncode, 0)

    def test_uninstalled_staged_source_and_file_parent_fail_even_if_tar_matches(self):
        files = {"Containerfile": b"COPY payload/a /usr/lib/dusk/a\n",
                 "payload/a": b"A", "desktop/routines.desktop": b"R"}
        with self.assertRaisesRegex(ValueError, "uninstalled"):
            mod.expected(files)
        files["Containerfile"] += b"COPY desktop/routines.desktop /usr/lib/dusk/a/desktop\n"
        with self.assertRaisesRegex(ValueError, "directory"):
            mod.expected(files)

    def test_no_implicit_host_fallback(self):
        self.assertNotEqual(self.check_cli("--require-style").returncode, 0)
        self.assertNotEqual(self.check_cli("--base-root", "/").returncode, 0)

    def test_executable_resolution_stays_within_offline_root(self):
        target = self.add_exe("usr/libexec/demo")
        app = self.root / "usr/bin/test"
        app.parent.mkdir(parents=True)
        for value, want in (("../libexec/demo", True), ("/usr/libexec/demo", True),
                            ("/bin/sh", False), ("../../../../outside", False),
                            ("test", False), ("../libexec", False)):
            app.symlink_to(value)
            self.assertEqual(mod.executable(self.root, "usr/bin/test"), want, value)
            app.unlink()
        target.write_bytes(b"")
        self.assertFalse(mod.executable(self.root, "usr/libexec/demo"))

    def test_missing_ambiguous_or_shadowed_copy_rejected(self):
        base = {"Containerfile": b"COPY payload/ /usr/lib/dusk/\n", "payload/a": b"A"}
        for extra in (b"COPY payload/z /usr/bin/missing\n",
                      b"COPY payload/a /usr/lib/dusk/a\n",
                      b"COPY payload/a /usr/bin/kdialog\n",
                      b"COPY payload/a /usr/bin/kcmshell6\n",
                      b"COPY payload/a /usr/share/../bin/dusk\n",
                      b"ADD payload/a /usr/bin/unexpected\n"):
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                mod.expected({**base, "Containerfile": base["Containerfile"] + extra})

    def test_wrong_byte_mode_destination_missing_duplicate_and_link_fail(self):
        original = ("usr/lib/dusk/a", 0o644, b"A", tarfile.REGTYPE)
        entries = {original[0]: (original[2], original[1])}
        variants = ([("usr/lib/dusk/a", 0o644, b"B", tarfile.REGTYPE)],
                    [("usr/lib/dusk/a", 0o755, b"A", tarfile.REGTYPE)], [],
                    [original, original], [("usr/bin/surprise", 0o644, b"A", tarfile.REGTYPE)],
                    [("usr/lib/dusk/a", 0o644, b"", tarfile.SYMTYPE)])
        for i, variant in enumerate(variants):
            path = self.root / f"{i}.tar"
            with tarfile.open(path, "w") as tar:
                for name, mode, data, kind in variant:
                    member = tarfile.TarInfo(name)
                    member.mode, member.size, member.type = mode, len(data), kind
                    tar.addfile(member, io.BytesIO(data))
            with self.subTest(i=i), self.assertRaises(ValueError):
                mod.inspect(path, entries)

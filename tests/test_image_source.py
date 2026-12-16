"""Offline packaging gates. No sudo, container engine, network or guest required."""
from contextlib import redirect_stdout
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


# Do not put os/ on sys.path: that name is also the standard library's os.
ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("image_build", ROOT / "os/build.py")
build = importlib.util.module_from_spec(spec)
spec.loader.exec_module(build)


class ImageSourceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name).resolve()

    def checkout(self):
        """Copy only reviewed inputs, so negative tests never edit a real checkout."""
        checkout = self.tmp / "source"
        paths = list(build.APP) + list(build.EXTRAS) + ["os/" + p for p in (
            *build.RECIPE, "installer.toml", "vm.toml"
        )]
        for name in paths:
            target = checkout / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(build.read_source(name))
        self.enterContext(patch.object(build, "ROOT", checkout))
        return checkout

    def test_runtime_coverage(self):
        # LocalService can silently omit optional components. A passing --help
        # alone doesn't prove we shipped those modules and the browser assets.
        runtime = {p.relative_to(ROOT).as_posix()
                   for p in (ROOT / "aios").rglob("*.py")}
        runtime.update(p.relative_to(ROOT).as_posix()
                       for p in (ROOT / "ui").rglob("*")
                       if p.suffix in {".html", ".js", ".css", ".svg"})
        self.assertSetEqual(set(build.APP), runtime)
        self.assertEqual(len(build.APP), len(runtime))
        self.assertEqual(set(build.RECIPE),
                         {"Containerfile", "ai-linux-os", "ai-linux-os.desktop"})

    def test_fresh_context_exact_files_manifest_and_permissions(self):
        checkout = self.checkout()
        for name in (".env", ".git/config", "aios/private_key", "aios/__pycache__/x.pyc",
                     "ui/keys.json", "os/vm-local.toml", ".state/usage.sqlite3",
                     "desktop/plasma/local.desktop", "desktop/plasma/Dusk.svg"):
            file = checkout / name
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text("never-stage-this", encoding="utf-8")
        files, tag = build.sources()
        context = self.tmp / "stage"
        build.stage(context, files)
        expected = {"payload/" + p: (checkout / p).read_bytes() for p in build.APP}
        expected.update({p: (checkout / "os" / p).read_bytes() for p in build.RECIPE})
        expected.update({p: (checkout / p).read_bytes() for p in build.EXTRAS})
        manifest = (context / "payload/BUILD-INFO.json").read_bytes()
        hashes = {p: hashlib.sha256(data).hexdigest() for p, data in expected.items()}
        base = next(line[5:] for line in expected["Containerfile"].decode().splitlines()
                    if line.startswith("FROM "))
        self.assertEqual(json.loads(manifest), {"base": base, "sources": hashes})
        self.assertEqual(tag, "localhost/ai-linux-os:dev-" + hashlib.sha256(manifest).hexdigest()[:16])
        expected["payload/BUILD-INFO.json"] = manifest
        staged = {p.relative_to(context).as_posix(): p.read_bytes()
                  for p in context.rglob("*") if p.is_file()}
        self.assertEqual(staged, expected)
        self.assertNotIn(b"never-stage-this", b"".join(staged.values()))
        self.assertNotIn(build.MARKER.encode(), b"".join(staged.values()))
        if os.name == "posix":
            for path in context.rglob("*"):
                mode = 0o755 if path.is_dir() or path.name == "ai-linux-os" else 0o644
                self.assertEqual(path.stat().st_mode & 0o777, mode, str(path))

    def test_windows_checkout_same_tag_but_content_change_retages(self):
        checkout = self.checkout()
        original = build.sources()
        for path in checkout.rglob("*"):
            if path.is_file() and path != checkout / build.WALLPAPER:
                path.write_bytes(b"\xef\xbb\xbf" + path.read_bytes().replace(b"\n", b"\r\n"))
        self.assertEqual(build.sources(), original)
        css = checkout / "ui/styles.css"
        css.write_bytes(css.read_bytes() + b"\r\n/* new design */\r\n")
        files, tag = build.sources()
        self.assertNotEqual(tag, original[1])
        changed = {p for p in files if files[p] != original[0][p]}
        self.assertSetEqual(changed, {"payload/ui/styles.css", "payload/BUILD-INFO.json"})

    def test_dusk_requires_reviewed_binary_preview_and_matching_launchers(self):
        checkout = self.checkout()
        for name, old, new, error in (
            (build.WALLPAPER, b"PNG", b"JPG", "wallpaper digest"),
            ("desktop/plasma/layout.js", b'})("preview");', b'})("apply");', "default to preview"),
            (build.DESK_ENTRY, b"--open-agent-desk", b"--open", "Agent Desk launchers"),
            (build.COMMAND_ENTRY, b"--open-command-center", b"--open %u", "Command Center launcher"),
            (build.COMMAND_ENTRY, b"Terminal=false", b"Terminal=true", "Command Center launcher"),
            ("os/ai-linux-os.desktop", b"--open-agent-desk", b"--open", "Agent Desk launchers"),
        ):
            with self.subTest(name=name):
                target = checkout / name
                original = target.read_bytes()
                target.write_bytes(original.replace(old, new, 1))
                with self.assertRaisesRegex(ValueError, error):
                    build.sources()
                target.write_bytes(original)

    @unittest.skipUnless(os.name == "posix", "requires unprivileged symlinks")
    def test_dusk_rejects_link_even_to_correct_wallpaper(self):
        checkout = self.checkout()
        target = checkout / build.WALLPAPER
        saved = target.rename(self.tmp / "correct.png")
        target.symlink_to(saved)
        with self.assertRaisesRegex(ValueError, "not a link"):
            build.sources()

    def test_invalid_inputs_fail_before_staging(self):
        checkout = self.checkout()
        for name, bad, error in (
            ("os/Containerfile", b"FROM quay.io/fedora/fedora-kinoite:latest\n", ValueError),
            ("os/ai-linux-os.desktop", b"[Desktop Entry]\nExec=/bin/sh\nIcon=no\n", ValueError),
            ("os/vm.toml", b'[[customizations.user]]\nname="tester"\npassword="literal"\n', ValueError),
            ("os/installer.toml", b'name="iso"\nversion="1"\ndescription="x"\n[customizations]\n', ValueError),
            ("aios/service.py", b"def bad(:\n", SyntaxError),
            ("ui/app.js", b"a\0b", ValueError),
            ("ui/index.html", b" \n", ValueError),
        ):
            with self.subTest(name=name):
                target = checkout / name
                original = target.read_bytes()
                target.write_bytes(bad)
                with self.assertRaises(error):
                    build.sources()
                target.write_bytes(original)

    def test_staged_status_and_persistence_without_development_paths(self):
        context = self.tmp / "stage"
        build.stage(context, build.sources()[0])
        state = self.tmp / "disposable"
        def cli(*args):
            return json.loads(subprocess.check_output(
                [sys.executable, "-B", "-Es", "-m", "aios", "--state-dir", str(state), *args],
                cwd=context / "payload", timeout=20, text=True,
            ))
        first = cli("status")
        self.assertTrue(first["routines_available"])
        self.assertTrue(first["usage"]["available"])
        self.assertFalse(first["usage"]["api_enabled"])
        self.assertFalse(first["agent"]["available"])
        self.assertEqual(first["today"], [])
        cli("add-today", "Packaging check")
        self.assertEqual([entry["title"] for entry in cli("status")["today"]], ["Packaging check"])
        self.assertFalse(list(context.rglob("*.sqlite3")))
        self.assertFalse(list(context.rglob("__pycache__")))

    def test_qcow2_plan_keeps_blueprint_private(self):
        context = self.tmp / "context"
        tag = build.sources()[1]
        image, disk = build.commands("qcow2", tag, context, self.tmp / "output")
        self.assertIn("--network=none", image)
        self.assertEqual(image[image.index("--tag") + 1], tag)
        self.assertEqual(image[-1], str(context))
        self.assertEqual(disk, [
            "sudo", "image-builder", "build", "--bootc-ref", tag, "--bootc-default-fs",
            "ext4", "--blueprint", str(self.tmp / "vm.toml"),
            "--output-dir", str(self.tmp / "output"), "qcow2",
        ])
        self.assertNotIn("password", " ".join(image + disk).lower())

    def test_iso_is_blocked_before_staging_preflight_or_subprocess(self):
        for flags in ([], ["--dry-run"]):
            with self.subTest(flags=flags), \
                    patch.object(sys, "argv", ["build.py", "iso", *flags]), \
                    patch.object(build, "sources") as sources, \
                    patch.object(build, "preflight") as preflight, \
                    patch.object(build, "stage") as stage, \
                    patch.object(subprocess, "run") as run:
                with self.assertRaisesRegex(RuntimeError, "ISO creation is disabled.*qcow2"):
                    build.main()
                for call in (sources, preflight, stage, run):
                    call.assert_not_called()

    def test_iso_helpers_do_not_expose_an_alternate_build_path(self):
        with self.assertRaisesRegex(RuntimeError, "ISO creation is disabled"):
            build.commands("iso", "tag", self.tmp, self.tmp)
        with self.assertRaisesRegex(RuntimeError, "ISO creation is disabled"):
            build.preflight("iso")
        with self.assertRaisesRegex(RuntimeError, "ISO creation is disabled"):
            build.blueprint("iso", self.tmp)
        self.assertEqual(list(self.tmp.iterdir()), [])

    def test_cli_iso_error_and_plan(self):
        command = [sys.executable, "-I", "-B", str(ROOT / "os/build.py")]
        blocked = subprocess.run(command + ["iso", "--dry-run"], capture_output=True,
                                 text=True, timeout=20)
        self.assertEqual(blocked.returncode, 1)
        self.assertIn("ISO creation is disabled", blocked.stderr)
        self.assertIn("qcow2 --dry-run", blocked.stderr)
        self.assertEqual(blocked.stdout, "")
        plan = subprocess.check_output(command + ["plan"], text=True, timeout=20)
        self.assertIn("ISO creation is disabled", plan)
        self.assertNotIn("anaconda-iso", plan)
        self.assertNotIn("bootc-installer", plan)
        self.assertEqual(plan.count("sudo image-builder build"), 1)
        self.assertIn(" qcow2\n", plan)

    def test_dry_run_rejects_unsupported_builder_without_invoking_tools(self):
        with patch.object(build.platform, "system", return_value="Windows"), \
                patch.object(build.shutil, "which", return_value=None), \
                patch.object(sys, "argv", ["build.py", "qcow2", "--dry-run"]), \
                patch.object(subprocess, "run") as run, redirect_stdout(io.StringIO()):
            with self.assertRaisesRegex(RuntimeError, "No image build started"):
                build.main()
            run.assert_not_called()

    def simulate_disk(self, target, outputs):
        """Mock only privileged/external steps; exercise the real output checks."""
        def fake_run(argv, *, check):
            self.assertTrue(check)
            if "--output-dir" in argv:
                out = Path(argv[argv.index("--output-dir") + 1])
                for i, data in enumerate(outputs):
                    (out / f"disk{i}.{target}").write_bytes(data)
        log = io.StringIO()
        with patch.object(sys, "argv", ["build.py", target]), \
                patch.object(build, "preflight"), patch.object(build, "blueprint"), \
                patch.object(subprocess, "run", side_effect=fake_run), redirect_stdout(log):
            build.main()
        return log.getvalue()

    def test_disk_signature_and_digest_do_not_claim_boot(self):
        self.checkout()
        data = b"QFI\xfbtest"
        output = self.simulate_disk("qcow2", [data])
        self.assertIn(hashlib.sha256(data).hexdigest(), output)
        self.assertIn("NOT verified", output)
        with self.assertRaisesRegex(ValueError, "fresh local output"):
            self.simulate_disk("qcow2", [data])

    def test_disk_format_fails_closed(self):
        self.checkout()
        with self.assertRaisesRegex(ValueError, "signature mismatch"):
            self.simulate_disk("qcow2", [b"not a disk"])

    def test_ambiguous_output_fails_closed(self):
        self.checkout()
        with self.assertRaisesRegex(RuntimeError, "exactly one"):
            self.simulate_disk("qcow2", [b"first", b"second"])

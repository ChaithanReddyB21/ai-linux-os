"""Exercise opt-in failure plumbing through the real verifier with a fake VM."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock

import boot
import routine_pair as pair

NONCE = "b" * 32


class PrivateConsoleIntegration(unittest.TestCase):
    def test_private_console_only_after_admitted_failure(self):
        for uart1, event, detail, calls, expected in (
            (b"", "RESUME", "INITRD_CONSOLE", 1, "FIRST_DEADLINE_RESUMED_SERIAL_EMPTY"),
            (b"noise\n", "RESUME", RuntimeError("never expose"), 1,
             "FIRST_DEADLINE_RESUMED_SERIAL_DATA"),
            (b"noise\n", "STOP", "INITRD_CONSOLE", 0, "FIRST_DEADLINE_STOPPED"),
            ((pair.early_lines(NONCE)[0] + "\n").encode(), "RESUME", "INITRD_CONSOLE", 0,
             "FIRST_DEADLINE_EARLY_UNIT_EXEC"),
        ):
            with self.subTest(expected=expected), tempfile.TemporaryDirectory() as work:
                root = Path(work)
                module, guest, _ = pair.prepare()
                module.verify = lambda _: module.start(root, "tcg", NONCE, 1, "")
                module.time = mock.Mock()
                module.time.monotonic.side_effect = (0, 721)
                observer = mock.MagicMock()
                observer.__enter__.return_value = observer
                observer.pass_fds = (72,)
                observer.augment_args.side_effect = lambda args: args + ["synthetic-observer"]
                if isinstance(detail, RuntimeError):
                    observer.read_failed_console.side_effect = detail
                else:
                    observer.read_failed_console.return_value = detail

                def fake_vm(args, *, cwd, stdin, stdout, stderr, pass_fds):
                    self.assertEqual(args[-1], "synthetic-observer")
                    self.assertEqual(pass_fds, (72,))
                    self.assertEqual(args[args.index("-serial") + 3], "file:serial")
                    stdout.write(b'{"QMP":{}}\n' + json.dumps({"event": event}).encode() + b"\n")
                    stdout.flush()
                    (cwd / "serial").write_bytes(uart1)
                    proc = mock.Mock()
                    proc.poll.return_value = None
                    return proc

                progress = {"uart0": "SWITCH_ROOT_REQUESTED"}
                with mock.patch.object(module.subprocess, "Popen", fake_vm), self.assertRaises(module.Failure):
                    pair.run_pair(module, guest, None, progress, diagnostic_factory=lambda: observer)
                observer.parent_after_launch.assert_called_once_with()
                observer.__exit__.assert_called_once()
                self.assertEqual(observer.read_failed_console.call_count, calls)
                base = "BLOCKED ROUTINE_" + expected
                self.assertEqual(pair.failure_lines(progress), (base,))
                suffix = ("OBSERVED ROUTINE_UART0_INITRD_CONSOLE",) if calls and isinstance(detail, str) else ()
                self.assertEqual(pair.failure_lines(progress, enabled=True), (base,) + suffix)

    def test_second_boot_rejects_console_before_launch(self):
        with tempfile.TemporaryDirectory() as work, mock.patch.object(boot.subprocess, "Popen") as proc:
            with self.assertRaises(boot.Failure):
                boot.start(Path(work), "tcg", NONCE, 2, "prior", diagnostic=object())
            proc.assert_not_called()

    def test_opt_in_helpers_loaded_by_exact_hash(self):
        monitor = pair.private_console_factory()()
        self.assertEqual(type(monitor).__name__, "ConsoleMonitor")
        self.assertTrue(pair.wants_console(["--test-only", "--diagnose-uart0", "/stage", "sha"]))
        self.assertFalse(pair.wants_console(["--test-only", "/stage", "sha"]))

    def test_invalid_disk_digest_cannot_load_the_side_monitor(self):
        fake_boot = mock.Mock()
        fake_boot.digest.return_value = "b" * 64
        with mock.patch.object(pair.os, "geteuid", return_value=1000), \
             mock.patch.object(pair.shutil, "disk_usage", return_value=mock.Mock(free=10 * 1024**3)), \
             mock.patch.object(pair, "prepare", return_value=(fake_boot, None, ())), \
             mock.patch.object(pair, "stage_disk", return_value=Path("/fake/disk")), \
             mock.patch.object(pair, "private_console_factory") as factory:
            with self.assertRaises(ValueError):
                pair.main(["--test-only", "--diagnose-uart0", "/fake/stage", "a" * 64])
            factory.assert_not_called()

    def test_unavailable_setup_receipt_does_not_replace_primary(self):
        progress = {"stage": "SETUP", "uart0_setup_unavailable": True}
        base = ("BLOCKED ROUTINE_SETUP",)
        self.assertEqual(pair.failure_lines(progress), base)
        self.assertEqual(pair.failure_lines(progress, enabled=True),
                         base + ("OBSERVED ROUTINE_UART0_UNAVAILABLE",))


if __name__ == "__main__":
    unittest.main()

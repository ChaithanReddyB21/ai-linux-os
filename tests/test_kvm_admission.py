"""Linux admission checks; a real non-KVM character device and simulated ABI replies."""
import errno
import os
import stat
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from aios import guest_supervisor as gs


@unittest.skipUnless(sys.platform == "linux", "Linux-only KVM admission")
class KvmAdmissionTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(gs.platform, "machine", return_value="x86_64"))
        for getter in ("getuid", "geteuid", "getgid", "getegid"):
            self.enterContext(patch.object(os, getter, return_value=1000))
        qemu = self.enterContext(patch.object(gs, "_QEMU"))
        executable = qemu.resolve.return_value
        executable.stat.return_value.st_mode = stat.S_IFREG | 0o755
        executable.stat.return_value.st_uid = 0
        self.enterContext(patch.object(os, "access", return_value=True))
        scratch = self.enterContext(patch.object(gs, "_SCRATCH"))
        scratch.lstat.return_value.st_uid = 0
        scratch.lstat.return_value.st_mode = stat.S_IFDIR | stat.S_ISVTX | 0o777

    def open_fixture(self):
        # Transfer an actual harmless fd to the code; verify closure on every path.
        fd = os.open(os.devnull, os.O_RDWR)
        def check_closed():
            try:
                os.fstat(fd)
            except OSError as exc:
                self.assertEqual(exc.errno, errno.EBADF)
            else:
                os.close(fd)
                self.fail("KVM probe leaked a descriptor")
        self.addCleanup(check_closed)
        opened = self.enterContext(patch.object(os, "open", return_value=fd))
        return fd, opened

    def test_wrong_character_device_rejected_before_any_disk_or_process(self):
        _, opened = self.open_fixture()
        with (patch.object(gs.tempfile, "mkdtemp") as temp,
              patch.object(gs, "_copy") as copy,
              patch.object(gs, "_spawn") as spawn):
            pin = gs.PinnedFile(Path("/never-read"), "0" * 64)
            guest = gs.GuestSupervisor(gs.GuestConfig(pin, pin, pin))
            try:
                with self.assertRaisesRegex(gs.GuestError, "query the KVM API"):
                    guest.start(timeout_s=5)
            finally:
                self.assertTrue(guest.stop())
            opened.assert_called_once_with("/dev/kvm", os.O_RDWR | os.O_CLOEXEC | os.O_NOFOLLOW)
            temp.assert_not_called()
            copy.assert_not_called()
            spawn.assert_not_called()

    def test_no_kvm_is_not_admitted(self):
        with (patch.object(os, "open", side_effect=FileNotFoundError),
              patch("fcntl.ioctl") as query):
            with self.assertRaisesRegex(gs.GuestError, "access to KVM"):
                gs._require_host()
            query.assert_not_called()

    def test_unsupported_abi_closes_fd(self):
        fd, _ = self.open_fixture()
        with patch("fcntl.ioctl", return_value=13) as query:
            with self.assertRaisesRegex(gs.GuestError, "Unsupported KVM API"):
                gs._require_host()
            query.assert_called_once_with(fd, 0xAE00)

    def test_simulated_abi_acceptance_is_only_a_prerequisite(self):
        fd, _ = self.open_fixture()
        with (patch("fcntl.ioctl", return_value=12) as query,
              patch.object(gs, "_spawn") as spawn):
            self.assertIsNone(gs._require_host())
            query.assert_called_once_with(fd, 0xAE00)
            spawn.assert_not_called()

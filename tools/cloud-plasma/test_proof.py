"""Offline parser tests; no screenshots and no boot or success claims."""
import unittest
from pathlib import Path
from capture import Failure, GUEST_CMDLINE, failure_flags, proof


class ProbeContract(unittest.TestCase):
    payload = "b" * 64
    root = b"AIOS_ROOT_MOUNTED\n"
    ready = root + f"AIOS_APP_READY {payload}\r\n".encode()

    def sample(self, n, pid=123):
        return f"AIOS_PLASMA_ACTIVE {self.payload} {pid} 211 {n}\n".encode()

    def test_only_guest_is_permissive(self):
        fields = GUEST_CMDLINE.split()
        self.assertEqual([x for x in fields if x.startswith(("selinux=", "enforcing="))],
                         ["enforcing=0"])
        self.assertIn("aios.preview=1", fields)
        here = Path(__file__).resolve().parent
        unit = (here / "aios-check.service").read_text()
        self.assertIn("ConditionKernelCommandLine=enforcing=0", unit)
        for file in ("verify.sh", "session.sh", "init", "aios-check.service"):
            body = (here / file).read_text()
            self.assertNotIn("setenforce", body)
            self.assertNotIn("selinux=0", body)
            if file != "aios-check.service":
                self.assertNotIn("enforcing=0", body)

    def test_automatic_graphics_backends(self):
        here = Path(__file__).resolve().parent
        for file in ("session.sh", "aios-check.service"):
            body = (here / file).read_text()
            for flag in ("KWIN_COMPOSE=", "QT_QUICK_BACKEND=", "LIBGL_ALWAYS_SOFTWARE="):
                self.assertNotIn(flag, body)

    def test_private_evidence_is_not_output(self):
        serial = (b"CI_STAGE SESSION_EXEC\r\nCI_STAGE CLI_START\n"
                  b"CI_STAGE SECRET\nCI_STAGE UID_OK /home/private\n::error::data\n")
        boot = (b"\x1b[0;32mStarted systemd-logind.service\x1b[0m\n"
                b"aios-check.service: Failed at step PAM /home/private?token=SECRET\n")
        self.assertEqual(failure_flags(serial, boot),
                         "Stages: SESSION_EXEC,CLI_START; boot hints: LOGIND,UNIT_FAILED,UNIT_PAM")
        self.assertEqual(failure_flags(b"sddm", b""), "Stages: none; boot hints: none")

    def test_diagnostics_never_count_as_proof(self):
        self.assertEqual(proof(self.root + b"CI_STAGE SHELL_API\n", self.payload), (1, None))
        with self.assertRaisesRegex(Failure, "session preflight"):
            proof(self.root + b"CI_STAGE SESSION_FAILED\r\n", self.payload)
        self.assertIn("console=ttyS1,115200n8", GUEST_CMDLINE.split())
        self.assertNotIn("console=ttyS0", GUEST_CMDLINE)

    def test_early_mount_failure(self):
        text = (b"Successfully loaded SELinux policy\n"
                b"Failed to set SELinux security context ... private\n"
                b"Failed to mount API filesystems.\nFreezing execution.")
        self.assertEqual(failure_flags(b"", text),
                         "Stages: none; boot hints: LABEL_ERROR,MOUNT_ERROR,FROZEN")

    def test_bounded_hints(self):
        self.assertEqual(failure_flags(b"\n" * 1048576 + b"CI_STAGE UID_OK\n",
                                       b"x" * 2097152 + b"Kernel panic"),
                         "Stages: none; boot hints: none")

    def test_no_session(self):
        for data in (b"", b"sddm\n", self.root, self.ready, self.ready + self.sample(5)):
            self.assertIsNone(proof(data, self.payload)[1])

    def test_two_samples(self):
        log = self.ready + self.sample(5) + self.sample(6)
        self.assertEqual(proof(log, self.payload), (2, (123, 211, 6)))

    def test_partial_line(self):
        log = self.ready + self.sample(5) + self.sample(6)[:-1]
        self.assertIsNone(proof(log, self.payload)[1])

    def test_bad_input(self):
        for log in (b"AIOS_INIT_FAILED\n", self.ready.replace(b"b", b"0"),
                    self.sample(5), self.ready + self.sample(2),
                    self.ready + self.sample(5, 211), self.ready + self.root,
                    self.ready + self.sample(5) + self.sample(7),
                    self.ready + self.sample(5) + self.sample(6, 130),
                    self.ready + self.sample(5) + self.sample(5),
                    b"x" * (1024 * 1024 + 1)):
            with self.assertRaises(Failure):
                proof(log, self.payload)


if __name__ == "__main__":
    unittest.main()

"""Run the offline Linux boot regressions in normal unit-test discovery."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


HELPERS = Path(__file__).resolve().parents[1] / "tools/cloud-bootc-compose"


@unittest.skipUnless(sys.platform == "linux", "Linux guest fixture contracts")
class OfflineBootTests(unittest.TestCase):
    def run_fixture(self, filename):
        # Isolate the helpers' top-level imports. Only the synthetic SQLite
        # check needs a child (absolute sys.executable); keep QEMU off PATH.
        with tempfile.TemporaryDirectory() as work:
            subprocess.run(
                [sys.executable, "-I", "-B", "-m", "unittest", "discover",
                 "-s", str(HELPERS), "-p", filename, "-v"],
                cwd=work, env={"HOME": work, "TMPDIR": work, "PATH": os.devnull},
                stdin=subprocess.DEVNULL, check=True, timeout=90,
            )

    def test_startup_timeout_diagnostics(self):
        self.run_fixture("test_boot_timeout.py")

    def test_supplemental_startup_console_diagnostics(self):
        self.run_fixture("test_dusk_boot_console.py")
        self.run_fixture("test_dusk_boot_console_integration.py")
        self.run_fixture("test_dusk_boot_console_transport.py")

    def test_routine_pair_with_simulated_vm(self):
        if os.geteuid() == 0:
            self.skipTest("The pair verifier requires an unprivileged user")
        self.run_fixture("test_routine_pair.py")

from pathlib import Path
import os
from tempfile import TemporaryDirectory
from time import monotonic_ns, sleep
import unittest
from host_canary import HostCanary, Unproved


class Canary(unittest.TestCase):
    def test_live_three_phase_evidence(self):
        with TemporaryDirectory(prefix="dusk-agent-host-proof.") as box, HostCanary(Path(box),b"x"*64) as c:
            start=monotonic_ns()
            sleep(.16)
            end=monotonic_ns()
            sleep(.10)
            w=c.check(start,end)
            self.assertLessEqual(w.before_ns,start)
            self.assertGreaterEqual(w.after_ns,end)
            self.assertGreaterEqual(w.samples,1)

    def test_frame_without_host_overlap_refused(self):
        with TemporaryDirectory(prefix="dusk-agent-host-proof.") as box, HostCanary(Path(box),b"y"*64) as c:
            end=monotonic_ns()
            with self.assertRaises(Unproved):
                c.check(end-1,end)

    def test_edit_and_replace_refused_even_if_restored(self):
        for mode in ("edit","replace"):
            with self.subTest(mode=mode), TemporaryDirectory(prefix="dusk-agent-host-proof.") as box:
                target=Path(box)/"host-canary"
                with HostCanary(Path(box),b"x"*64) as c:
                    start=monotonic_ns()
                    if mode=="edit":
                        target.write_bytes(b"z"*64)
                        target.write_bytes(b"x"*64)
                    else:
                        other=target.with_name("replacement")
                        other.write_bytes(b"x"*64)
                        other.chmod(0o600)
                        os.replace(other,target)
                    sleep(.06)
                    with self.assertRaises(Unproved):
                        c.check(start,monotonic_ns())

    def test_unsafe_directory_and_existing_file_refused(self):
        with TemporaryDirectory(prefix="dusk-agent-host-proof.") as box:
            p=Path(box)
            p.chmod(0o755)
            with self.assertRaises(Unproved):
                HostCanary(p,b"y"*64)
            p.chmod(0o700)
            (p/"host-canary").touch()
            with self.assertRaises(Unproved):
                HostCanary(p,b"y"*64)


if __name__=="__main__":
    unittest.main()

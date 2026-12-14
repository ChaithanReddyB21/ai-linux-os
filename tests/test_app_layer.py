import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import unittest


class LayerTest(unittest.TestCase):
    def test_deterministic_layer_with_valid_mode_and_no_overwrite(self):
        script = Path(__file__).resolve().parents[1] / "os" / "export_layer.py"
        with tempfile.TemporaryDirectory() as scratch:
            first, second = (Path(scratch) / f"app{n}.tar" for n in (1, 2))
            def build(path):
                return subprocess.run([sys.executable, "-B", str(script), str(path)],
                                      capture_output=True, text=True, timeout=15, check=False)
            r1 = build(first)
            r2 = build(second)
            self.assertEqual(r1.returncode, 0, r1.stderr)
            self.assertEqual(r2.returncode, 0, r2.stderr)
            state = json.loads(r1.stdout)
            self.assertEqual(state["kind"], "application-layer")
            self.assertFalse(state["boot_verified"])
            self.assertEqual(first.read_bytes(), second.read_bytes())
            self.assertEqual(state["sha256"], hashlib.sha256(first.read_bytes()).hexdigest())
            self.assertNotEqual(build(first).returncode, 0)
            with tarfile.open(first, "r:") as layer:
                self.assertEqual(layer.getmember("usr/bin/ai-linux-os").mode, 0o755)
                self.assertTrue(layer.getmember("usr/lib/ai-linux-os/aios/provider.py").isfile())
                self.assertTrue(all(not m.name.startswith("/") and ".." not in m.name.split("/")
                                    for m in layer.getmembers()))
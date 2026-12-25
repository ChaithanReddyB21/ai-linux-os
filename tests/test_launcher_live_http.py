"""A synchronous browser controller must not starve the URL it was asked to open."""
import configparser
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tarfile
import tempfile
import time
import unittest


ROOT = Path(__file__).resolve().parents[1]

# This is a deterministic browser-controller fixture, not a graphical browser.
# It deliberately waits for both requests before reporting a successful dispatch.
CONTROLLER = r"""
import http.client, json, os, sys
from pathlib import Path
from urllib.parse import urlsplit

url = urlsplit(sys.argv[1])
receipt = Path(os.environ["DUSK_TEST_OPEN_RECEIPT"])
try:
    assert url.scheme == "http" and url.hostname == "127.0.0.1" and url.path == "/"
    assert not url.username and not url.password and not url.query and url.port >= 1024
    with_http = http.client.HTTPConnection("127.0.0.1", url.port, timeout=3)
    try:
        with_http.request("GET", "/")
        home = with_http.getresponse()
        assert home.status == 200 and "<title>Today · Workbench</title>" in home.read().decode()
        with_http.request("GET", "/api/status")
        status = with_http.getresponse()
        assert status.status == 200 and json.loads(status.read())["usage"]["api_enabled"] is False
    finally:
        with_http.close()
    data = ["served", url.fragment]
except Exception as e:
    data = ["failed", type(e).__name__]
pending = receipt.with_suffix(".pending")
pending.write_text(json.dumps(data))
pending.replace(receipt)
"""


@unittest.skipUnless(os.name == "posix", "exercises the Linux image payload")
class PackagedDesktopLaunch(unittest.TestCase):
    def test_each_registered_route_serves_its_synchronous_browser(self):
        with tempfile.TemporaryDirectory() as scratch:
            d = Path(scratch)
            archive = d / "app.tar"
            subprocess.run([sys.executable, "-B", str(ROOT / "os/export_layer.py"), str(archive)],
                           check=True, capture_output=True, timeout=20)
            with tarfile.open(archive) as tar:
                # Unpack only known regular files; no special files or links.
                for member in tar:
                    if not member.isfile() or not member.name.startswith("usr/"):
                        continue
                    parts = Path(member.name).parts
                    self.assertNotIn("..", parts)
                    path = d.joinpath(*parts)
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(tar.extractfile(member).read())

            menu = configparser.ConfigParser(interpolation=None)
            menu.read(d / "usr/share/applications/ai-linux-os.desktop")
            browser = d / "fixture-browser"
            browser.write_text("#!" + sys.executable + "\n" + CONTROLLER)
            browser.chmod(0o700)
            for section, fragment in (("Desktop Entry", ""), ("Desktop Action AgentDesk", "agent-desk")):
                with self.subTest(section=section):
                    binary, flag = menu[section]["Exec"].split()
                    self.assertEqual(binary, "/usr/bin/ai-linux-os")
                    receipt = d / ("receipt-" + section.replace(" ", "-"))
                    # Mirror the shipped launcher's execv from its package directory.
                    proc = subprocess.Popen(
                        [sys.executable, "-B", "-Es", "-m", "aios", flag],
                        cwd=d / "usr/lib/ai-linux-os", stdin=subprocess.DEVNULL,
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                        env={"PATH": os.defpath, "HOME": str(d), "LANG": "C.UTF-8",
                             "XDG_STATE_HOME": str(d / "state"),
                             "BROWSER": str(browser) + " %s", "DUSK_TEST_OPEN_RECEIPT": str(receipt)})
                    try:
                        deadline = time.monotonic() + 12
                        while not receipt.is_file() and time.monotonic() < deadline:
                            self.assertIsNone(proc.poll(), "packaged listener exited during desktop launch")
                            time.sleep(.02)
                        self.assertTrue(receipt.is_file(), "controller did not complete at all")
                        self.assertEqual(json.loads(receipt.read_text()), ["served", fragment])
                        self.assertIsNone(proc.poll())
                        proc.send_signal(signal.SIGINT)
                        self.assertEqual(proc.wait(timeout=5), 0)
                    finally:
                        if proc.poll() is None:
                            proc.kill()
                            proc.wait(timeout=5)
            self.assertFalse((d / "state/ai-linux-os/usage.sqlite3").exists())

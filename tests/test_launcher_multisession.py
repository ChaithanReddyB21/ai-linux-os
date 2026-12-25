"""Cold-start two real exported menu services against one synthetic user state.

This is a package/simultaneous-launch check, not an installed KDE or browser test.
"""
import concurrent.futures
import configparser
from contextlib import ExitStack
import http.client
import json
import os
from pathlib import Path
import selectors
import shutil
import signal
import subprocess
import sys
import tarfile
import tempfile
import unittest
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]


def start(payload, flag, env, stack):
    process = subprocess.Popen([sys.executable, "-B", "-Es", "-m", "aios", flag],
                               cwd=payload, env=env, stdout=subprocess.PIPE,
                               stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL)

    def cleanup():
        if process.poll() is None:
            process.kill()
        process.wait(timeout=5)
        process.stdout.close()

    stack.callback(cleanup)
    return process


def address(process):
    with selectors.DefaultSelector() as sel:
        sel.register(process.stdout, selectors.EVENT_READ)
        if not sel.select(timeout=12):
            raise AssertionError("No launch address before deadline")
    url = urlsplit(process.stdout.readline(256).decode().strip())
    if not (url.scheme == "http" and url.hostname == "127.0.0.1" and
            1024 <= url.port <= 65535 and url.path == "/" and not url.query):
        raise AssertionError("No valid loopback launch address")
    return url


def request(url, command=None, token=None):
    con = http.client.HTTPConnection("127.0.0.1", url.port, timeout=5)
    try:
        if command is None:
            con.request("GET", "/api/status")
        else:
            con.request("POST", "/api/command", body=json.dumps(command),
                        headers={"Origin": "http://" + url.netloc,
                                 "Content-Type": "application/json", "X-AIOS-CSRF": token})
        res = con.getresponse()
        return res.status, json.loads(res.read())
    finally:
        con.close()


@unittest.skipUnless(os.name == "posix", "Linux desktop menu package")
class ConcurrentMenuLaunches(unittest.TestCase):
    def test_shared_tasks_independent_lifetimes_and_permissions(self):
        with tempfile.TemporaryDirectory() as td, ExitStack() as apps:
            d = Path(td)
            layer = d / "app.tar"
            subprocess.run([sys.executable, "-B", str(ROOT / "os/export_layer.py"), str(layer)],
                           check=True, capture_output=True, timeout=30)
            with tarfile.open(layer) as tar:
                for m in tar:
                    if not m.isfile() or not m.name.startswith("usr/"):
                        continue
                    self.assertNotIn("..", Path(m.name).parts)
                    f = d / m.name
                    f.parent.mkdir(parents=True, exist_ok=True)
                    f.write_bytes(tar.extractfile(m).read())

            env = {"HOME": str(d), "XDG_STATE_HOME": str(d / "fresh"), "PATH": os.defpath,
                   "LANG": "C.UTF-8", "BROWSER": "/bin/true %s"}
            payload = d / "usr/lib/ai-linux-os"
            processes = []
            for name in ("ai-linux-os.desktop", "ai-linux-os-agent-desk.desktop"):
                entry = configparser.ConfigParser(interpolation=None)
                path = d / "usr/share/applications" / name
                validator = shutil.which("desktop-file-validate")
                if validator:
                    subprocess.run([validator, str(path)], check=True, capture_output=True, timeout=5)
                entry.read(path)
                binary, flag = entry["Desktop Entry"]["Exec"].split()
                self.assertEqual(binary, "/usr/bin/ai-linux-os")
                processes.append(start(payload, flag, env, apps))
            today, agent = urls = [address(p) for p in processes]
            self.assertNotEqual(today.port, agent.port)
            self.assertEqual([u.fragment for u in urls], ["", "agent-desk"])
            status = [request(u) for u in urls]
            self.assertEqual([s for s, _ in status], [200, 200])
            tokens = [body["command_token"] for _, body in status]
            self.assertTrue(tokens[0] != tokens[1], "distinct processes need independent tokens")
            def task(n):
                return {"command": "add-today", "title": f"Fixture {n}"}
            self.assertEqual(request(today, task(99), tokens[1])[0], 403)
            self.assertEqual([request(u)[1]["today"] for u in urls], [[], []])
            # While Today changes, Agent Desk remains available for reading.
            with concurrent.futures.ThreadPoolExecutor(max_workers=2) as workers:
                def read_during_writes():
                    for _ in range(8):
                        code, snapshot = request(agent)
                        self.assertEqual(code, 200)
                        self.assertTrue(snapshot["routines_available"])
                reads = workers.submit(read_during_writes)
                results = [request(today, task(n), tokens[0]) for n in range(8)]
                reads.result(timeout=10)
            self.assertTrue(all(code == 200 for code, _ in results))
            self.assertEqual(len({body["result"]["id"] for _, body in results}), 8)
            for u in urls:
                self.assertCountEqual([row["title"] for row in request(u)[1]["today"]],
                                      [task(n)["title"] for n in range(8)])
            processes[0].send_signal(signal.SIGINT)
            self.assertEqual(processes[0].wait(timeout=5), 0)
            self.assertIsNone(processes[1].poll(), "closing Today should not close Agent Desk")
            self.assertEqual(len(request(agent)[1]["today"]), 8)
            processes[1].send_signal(signal.SIGINT)
            self.assertEqual(processes[1].wait(timeout=5), 0)
            self.assertFalse((d / "fresh/ai-linux-os/usage.sqlite3").exists())

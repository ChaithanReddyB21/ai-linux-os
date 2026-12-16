"""Exercise the fixed desktop launch on loopback, without opening a real browser."""
import configparser
import contextlib
import http.client
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.parse import urlsplit

from aios import workbench
from aios.service import LocalService

ROOT = Path(__file__).resolve().parents[1]
ENTRY = ROOT / "desktop/plasma/ai-linux-os-command-center.desktop"
FLAG = "--open-command-center"


class CompactLaunchTests(unittest.TestCase):
    def test_fixed_desktop_entry(self):
        desktop = configparser.ConfigParser(interpolation=None)
        desktop.read(ENTRY, encoding="utf-8")
        self.assertEqual(desktop.sections(), ["Desktop Entry"])
        entry = desktop["Desktop Entry"]
        self.assertEqual(entry["Exec"], "/usr/bin/ai-linux-os " + FLAG)
        self.assertEqual(entry["TryExec"], "/usr/bin/ai-linux-os")
        self.assertFalse(entry.getboolean("Terminal"))
        self.assertEqual(entry["Icon"], ENTRY.stem)
        self.assertTrue(ENTRY.with_suffix(".svg").is_file())
        if shutil.which("desktop-file-validate"):
            subprocess.run(["desktop-file-validate", str(ENTRY)], check=True, timeout=5)

    def test_reject_mixed_modes_urls_and_commands_before_touching_state(self):
        for flags in ([FLAG, "--open"], [FLAG, "--open-agent-desk"], [FLAG, "status"],
                      [FLAG, "add-today", "private"], [FLAG, "run-due", "--quiet"],
                      [FLAG, "--port", "8100"], [FLAG + "=https://bad.invalid"], ["--open-com"]):
            with self.subTest(flags=flags), patch.object(sys, "argv", ["aios", *flags]), \
                    patch.object(workbench, "_private_compact_state") as state, \
                    patch("aios.service.LocalService") as service, \
                    contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as error:
                workbench.main()
            self.assertEqual(error.exception.code, 2)
            state.assert_not_called()
            service.assert_not_called()

    def test_non_linux_does_not_use_a_browser_fallback(self):
        with patch.object(sys, "platform", "win32"), patch.object(sys, "argv", ["aios", FLAG]), \
                patch.object(workbench, "_private_compact_state") as state, \
                patch.object(workbench.webbrowser, "open") as fallback, \
                contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as error:
            workbench.main()
        self.assertEqual(error.exception.code, 2)
        state.assert_not_called()
        fallback.assert_not_called()


@unittest.skipUnless(sys.platform == "linux", "Dusk ships the compact desktop entry on Linux")
class CompactSessionTests(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(tempfile.TemporaryDirectory())
        self.state = Path(temp).resolve() / "private"
        self.enterContext(patch.object(sys, "argv", ["aios", "--state-dir", str(self.state), FLAG]))
        self.out = self.enterContext(contextlib.redirect_stdout(io.StringIO()))
        self.err = self.enterContext(contextlib.redirect_stderr(io.StringIO()))
        self.browser = self.enterContext(patch.object(subprocess, "Popen"))
        self.fallback = self.enterContext(patch.object(workbench.webbrowser, "open"))

    def test_browser_refusal_and_missing_initial_connection_fail_closed(self):
        # A clean exit can just be Firefox delegating to an existing process.
        for outcome, reason in ((OSError("private"), "Could not launch"),
                                (Mock(poll=lambda: 1), "could not open"),
                                (Mock(poll=lambda: 0), "did not connect"),
                                (Mock(poll=lambda: None), "did not connect")):
            with self.subTest(reason=reason), patch.object(workbench, "_COMPACT_IDLE_SECONDS", 0):
                self.browser.side_effect = [outcome]
                self.err.seek(0)
                self.err.truncate()
                self.assertEqual(workbench.main(), 1)
                self.assertIn(reason, self.err.getvalue())
                self.assertNotIn("private", self.err.getvalue())
                self.assertEqual(self.out.getvalue(), "")
        self.assertEqual(self.browser.call_count, 4)
        self.fallback.assert_not_called()

    def test_private_state_rejects_links_shared_files_and_public_directory(self):
        self.state.mkdir(mode=0o700)
        outside = self.state.parent / "outside"
        outside.write_bytes(b"untouched")
        for name in ("routines.sqlite3", "usage.sqlite3", "routines.sqlite3-wal",
                     "usage.sqlite3-journal", "routines.sqlite3-shm"):
            with self.subTest(name=name):
                target = self.state / name
                target.symlink_to(outside)
                with self.assertRaises(SystemExit) as error:
                    workbench.main()
                self.assertEqual(error.exception.code, 1)
                target.unlink()
        linked = self.state / "routines.sqlite3"
        linked.hardlink_to(outside)
        with self.assertRaises(SystemExit):
            workbench.main()
        linked.unlink()
        self.state.chmod(0o755)
        with self.assertRaises(SystemExit):
            workbench.main()
        self.assertEqual(outside.read_bytes(), b"untouched")
        self.assertEqual(list(self.state.iterdir()), [])
        self.browser.assert_not_called()

    def test_compact_real_http_completion_then_idle_exit_without_routine_worker(self):
        state = LocalService(self.state)
        row = state.routines.add_today("Private task")
        jobs = []

        def visit(url):
            self.assertRegex(url, r"^http://127\.0\.0\.1:[1-9][0-9]*/#compact$")
            loc = urlsplit(url)
            with contextlib.closing(http.client.HTTPConnection(loc.hostname, loc.port, timeout=4)) as conn:
                conn.request("GET", "/")
                document = conn.getresponse()
                self.assertEqual(document.status, 200)
                self.assertIn(b"app.js", document.read())
                conn.request("GET", "/api/status")
                status = json.loads(conn.getresponse().read())
                self.assertEqual(status["today"][0]["title"], row["title"])
                payload = json.dumps({"command": "complete-today", "id": row["id"]})
                headers = {"Origin": f"http://{loc.netloc}", "Content-Type": "application/json"}
                for code in (403, 200):
                    conn.request("POST", "/api/command", payload, headers)
                    response = conn.getresponse()
                    response.read()
                    self.assertEqual(response.status, code)
                    headers["X-AIOS-CSRF"] = status["command_token"]
                conn.request("GET", "/api/status")
                self.assertTrue(json.loads(conn.getresponse().read())["today"][0]["done"])

        with ThreadPoolExecutor(max_workers=1) as pool, patch.object(LocalService, "tick") as tick, \
                patch.object(workbench, "_COMPACT_IDLE_SECONDS", 2), \
                patch.dict(os.environ, {"BROWSER": "ignore-me %s"}):
            def handoff(argv, **kwargs):
                self.assertEqual(argv[:-1], ["/usr/bin/firefox", "--width", "980", "--height",
                                             "680", "--new-window"])
                self.assertFalse(kwargs.get("shell"))
                jobs.append(pool.submit(visit, argv[-1]))
                return Mock(poll=lambda: 0)

            self.browser.side_effect = handoff
            result = workbench.main()
            jobs[0].result(timeout=5)
            self.assertEqual(result, 0)
            tick.assert_not_called()
        self.browser.assert_called_once()
        self.fallback.assert_not_called()
        self.assertEqual(self.out.getvalue() + self.err.getvalue(), "")
        self.assertTrue(LocalService(self.state).routines.today()[0]["done"])

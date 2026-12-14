"""Headless contracts for the optional KDE console script and launch routes."""
import configparser
import contextlib
import io
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from aios import workbench

ROOT = Path(__file__).resolve().parents[1]
WORKBENCH = ROOT / "os/ai-linux-os.desktop"
AGENT = ROOT / "desktop/plasma/ai-linux-os-agent-desk.desktop"


class PlasmaLayoutTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "JS checks need Node")
    def test_layout_console_contract(self):
        subprocess.run(["node", str(ROOT / "tests/plasma_layout_fixture.cjs")],
                       check=True, timeout=16)

    def test_launcher_targets_real_workbench_route(self):
        for path, group in [(WORKBENCH, "Desktop Action AgentDesk"), (AGENT, "Desktop Entry")]:
            config = configparser.ConfigParser(interpolation=None)
            config.read(path, encoding="utf-8")
            self.assertEqual(config[group]["Exec"], "/usr/bin/ai-linux-os --open-agent-desk")
            self.assertTrue(config["Desktop Entry"].getboolean("Terminal"))
            self.assertEqual(config["Desktop Entry"]["TryExec"], "/usr/bin/ai-linux-os")
        self.assertIn("'agent-desk':", (ROOT / "ui/app.js").read_text(encoding="utf-8"))
        if shutil.which("desktop-file-validate"):
            subprocess.run(["desktop-file-validate", str(WORKBENCH), str(AGENT)],
                           check=True, timeout=5)

    def test_local_launch_modes(self):
        for flags, suffix in [([], "/"), (["--open"], "/"), (["--open-agent-desk"], "/#agent-desk")]:
            with self.subTest(flags=flags), tempfile.TemporaryDirectory() as temp:
                output = io.StringIO()
                with patch.object(sys, "argv", ["aios", "--state-dir", temp, *flags]), \
                        patch.object(workbench.webbrowser, "open") as launch, \
                        patch.object(workbench.ThreadingHTTPServer, "serve_forever"), \
                        contextlib.redirect_stdout(output):
                    self.assertEqual(workbench.main(), 0)
                url = output.getvalue().strip()
                self.assertRegex(url, r"^http://127\.0\.0\.1:\d+" + suffix + "$")
                if flags:
                    launch.assert_called_once_with(url, new=1)
                else:
                    launch.assert_not_called()

    def test_reject_ambiguous_launch_mode(self):
        with patch.object(sys, "argv", ["aios", "--open", "--open-agent-desk"]), \
                patch.object(workbench.webbrowser, "open") as launch, \
                contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as error:
            workbench.main()
        self.assertEqual(error.exception.code, 2)
        launch.assert_not_called()

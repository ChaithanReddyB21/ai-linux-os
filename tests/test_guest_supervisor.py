"""No real QEMU, host desktop, devices or network. Temporary fixture disks only."""
from __future__ import annotations

import hashlib
import json
import os
import struct
import subprocess
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from threading import Event, Thread
from time import monotonic
from unittest.mock import MagicMock, patch

from aios import guest_supervisor as gs
from aios.agent_desk import AgentDesk


def header():
    data = bytearray(104)
    struct.pack_into(">4sIQIIQI", data, 0, b"QFI\xfb", 3, 0, 0, 16, 2**30, 0)
    struct.pack_into(">I", data, 100, 104)
    return data


def transcript():
    return [
        {"QMP": {"version": {}, "capabilities": []}},
        {"id": "qmp_capabilities", "return": {}},
        {"event": "RESUME"},
        {"id": "cont", "return": {}},
        {"id": "query-status", "return": {"status": "running", "running": True}},
    ]


class Monitor:
    def __init__(self):
        self.data = b"".join(json.dumps(row).encode() + b"\r\n" for row in transcript())
        self.commands = []
        self.waiting = Event()
        self.closed = False

    def settimeout(self, timeout):
        self.timeout = timeout

    def recv(self, _count):
        self.waiting.set()
        if self.data is None:
            Event().wait(0.01)
            raise TimeoutError
        chunk, self.data = self.data[:43], self.data[43:]
        return chunk

    def sendall(self, data):
        self.commands.append(json.loads(data)["execute"])

    def close(self):
        self.closed = True


class Child:
    def __init__(self):
        self.returncode = None
        self.stubborn = False
        self.unkillable = False
        self.actions = []

    def poll(self):
        return self.returncode

    def terminate(self):
        self.actions.append("term")
        if not self.stubborn:
            self.returncode = -15

    def kill(self):
        self.actions.append("kill")
        if not self.unkillable:
            self.returncode = -9

    def wait(self, timeout):
        if self.returncode is None:
            raise subprocess.TimeoutExpired("mock", timeout)
        return self.returncode


class HostPolicyTests(unittest.TestCase):
    def test_status_checks_are_metadata_only_and_do_not_enable_input(self):
        from aios.service import LocalService
        with tempfile.TemporaryDirectory() as temp:
            service = LocalService(Path(temp))
            with (patch.object(gs.sys, "platform", "linux"),
                  patch.object(gs.platform, "machine", return_value="x86_64"),
                  patch.object(gs, "_require_qemu"),
                  patch.object(os, "lstat", return_value=MagicMock(st_mode=gs.stat.S_IFCHR)),
                  patch.object(os, "open", side_effect=AssertionError("opened a device")),
                  patch.object(subprocess, "Popen", side_effect=AssertionError("ran a process"))):
                status = service.project_status()["agent"]
                self.assertEqual(status["host_checks"],
                                 {"linux_x64": True, "qemu": True, "kvm_device": True})
                self.assertTrue(status["guest_only"])
                self.assertFalse(status["backend_configured"])
                self.assertFalse(status["connected"])
                self.assertFalse(status["available"])
                self.assertEqual(status["owner"], "none")

    def test_checks_omit_errors_and_reject_a_link_instead_of_a_device(self):
        with (patch.object(gs.sys, "platform", "linux"),
              patch.object(gs.platform, "machine", return_value="x86_64"),
              patch.object(gs, "_QEMU") as binary,
              patch.object(os, "lstat", return_value=MagicMock(st_mode=gs.stat.S_IFLNK)) as probe):
            binary.resolve.side_effect = FileNotFoundError("private path")
            self.assertEqual(gs.host_checks(),
                             {"linux_x64": True, "qemu": False, "kvm_device": False})
            probe.side_effect = PermissionError("private path")
            self.assertFalse(gs.host_checks()["kvm_device"])

    def test_unsupported_host_skips_probes(self):
        with (patch.object(gs.sys, "platform", "win32"),
              patch.object(gs, "_require_qemu") as binary,
              patch.object(os, "lstat") as probe):
            self.assertEqual(gs.host_checks(),
                             {"linux_x64": False, "qemu": None, "kvm_device": None})
            binary.assert_not_called()
            probe.assert_not_called()

    def test_no_host_fallback(self):
        with patch.object(gs.sys, "platform", "win32"):
            with self.assertRaisesRegex(gs.GuestError, "Linux"):
                gs._require_host()
        self.assertFalse(AgentDesk().status()["available"])

    def test_root_refused_before_binary_probe(self):
        with (patch.object(gs.sys, "platform", "linux"),
              patch.object(gs.platform, "machine", return_value="x86_64"),
              patch.object(os, "getuid", return_value=0, create=True),
              patch.object(os, "geteuid", return_value=0, create=True),
              patch.object(os, "getgid", return_value=0, create=True),
              patch.object(os, "getegid", return_value=0, create=True)):
            with self.assertRaisesRegex(gs.GuestError, "root"):
                gs._require_host()

    def test_missing_qemu_fails_closed(self):
        with (patch.object(gs.sys, "platform", "linux"),
              patch.object(gs.platform, "machine", return_value="x86_64"),
              patch.object(os, "getuid", return_value=1000, create=True),
              patch.object(os, "geteuid", return_value=1000, create=True),
              patch.object(os, "getgid", return_value=1000, create=True),
              patch.object(os, "getegid", return_value=1000, create=True),
              patch.object(gs, "_QEMU") as binary):
            binary.resolve.side_effect = FileNotFoundError
            with self.assertRaisesRegex(gs.GuestError, "QEMU"):
                gs._require_host()

    def test_launch_uses_exact_devices_no_inherited_home_or_host_input(self):
        socket = object()
        folder = Path("private")
        with patch.object(gs.subprocess, "Popen") as popen:
            gs._spawn(folder, socket)
        args, kwargs = popen.call_args
        flags = args[0]
        self.assertEqual(flags[0], str(gs._QEMU))
        for key, value in (("-nic", "none"), ("-display", "none"), ("-serial", "none"),
                           ("-parallel", "none"), ("-monitor", "none"), ("-qmp", "stdio"),
                           ("-machine", "q35,accel=kvm"), ("-device", "virtio-vga")):
            self.assertEqual(flags[flags.index(key) + 1], value)
            self.assertEqual(flags.count(key), 1)
        for key in ("-no-user-config", "-nodefaults", "-no-reboot", "-S", "-sandbox"):
            self.assertIn(key, flags)
        for token in ("tcg", "-net", "-vnc", "-spice", "usb", "-fsdev", "-virtfs", "tcp:",
                      "-audiodev", "passthrough", "vfio", "input-linux", "-daemonize"):
            self.assertNotIn(token, " ".join(flags))
        self.assertEqual(flags.count("-drive"), 3)
        self.assertIs(kwargs["stdin"], socket)
        self.assertIs(kwargs["stdout"], socket)
        self.assertFalse(kwargs["shell"])
        self.assertTrue(kwargs["close_fds"])
        self.assertEqual(kwargs["umask"], 0o077)
        self.assertEqual(kwargs["env"], {"HOME": "private", "TMPDIR": "private", "LC_ALL": "C"})

    def test_disk_header_rejects_backing_files_external_data_and_encryption(self):
        with tempfile.TemporaryDirectory() as folder:
            disk = Path(folder) / "fixture.qcow2"
            for offset in (0, 7, 15, 19, 35, 79):
                with self.subTest(offset=offset):
                    data = header()
                    data[offset] ^= 4
                    disk.write_bytes(data)
                    with self.assertRaises(gs.GuestError):
                        gs._check_disk(disk)


class GuestSupervisorTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

        def pin(name, data):
            path = self.root / name
            path.write_bytes(data)
            return gs.PinnedFile(path, hashlib.sha256(data).hexdigest())

        self.config = gs.GuestConfig(pin("disk,if=host", header()), pin("firmware", b"code"),
                                     pin("nvram", b"vars"))
        self.monitor, self.child = Monitor(), Child()
        self.enterContext(patch.object(gs, "_require_host"))
        self.enterContext(patch.object(gs, "_SCRATCH", self.root))
        self.enterContext(patch.object(gs.socket, "AF_UNIX", 1, create=True))
        self.enterContext(patch.object(gs.socket, "socketpair",
                                       return_value=(self.monitor, MagicMock())))
        self.spawn = self.enterContext(patch.object(gs, "_spawn", return_value=self.child))
        self.guest = gs.GuestSupervisor(self.config)
        self.addCleanup(self.guest.stop)

    def test_one_shot_private_copies_and_cleanup(self):
        self.guest.start()
        self.assertEqual(self.monitor.commands, ["qmp_capabilities", "cont", "query-status"])
        folder = self.spawn.call_args.args[0]
        self.assertEqual(folder.parent, self.root)
        self.assertEqual({p.name for p in folder.iterdir()}, {"disk.qcow2", "code.fd", "vars.fd"})
        (folder / "disk.qcow2").write_bytes(b"changed by guest")
        self.assertEqual(self.config.disk.path.read_bytes(), header())
        self.assertTrue(self.guest.stop())
        self.assertTrue(self.guest.stop())
        self.assertEqual(self.child.actions, ["term"])
        self.assertTrue(self.monitor.closed)
        self.assertFalse(folder.exists())
        with self.assertRaises(gs.GuestError):
            self.guest.start()

    def test_digest_mismatch_and_missing_source_do_not_spawn(self):
        for pin in (replace(self.config.disk, sha256="f" * 64),
                    replace(self.config.disk, path=Path("relative")),
                    replace(self.config.disk, path=self.root / "absent"),
                    replace(self.config.disk, path=self.root)):
            with self.subTest(pin=pin):
                guest = gs.GuestSupervisor(replace(self.config, disk=pin))
                with self.assertRaises(gs.GuestError):
                    guest.start()
                self.assertTrue(guest.stop())
                self.spawn.assert_not_called()
                self.assertEqual(list(self.root.glob("aios-*")), [])

    def test_fail_before_launch(self):
        cancel = Event()
        cancel.set()
        with self.assertRaises(gs.GuestError):
            self.guest.start(cancelled=cancel)
        for timeout in (0, -1, True, float("nan"), float("inf"), 601):
            with self.assertRaises(gs.GuestError):
                self.guest.start(timeout_s=timeout)
        self.assertTrue(self.guest.stop())
        with self.assertRaises(gs.GuestError):
            self.guest.start()
        self.spawn.assert_not_called()

    def test_monitor_timeout_kills_stubborn_process(self):
        self.monitor.data = None
        self.child.stubborn = True
        with self.assertRaisesRegex(gs.GuestError, "timed out"):
            self.guest.start(timeout_s=0.3)
        self.assertTrue(self.guest.stop())
        self.assertEqual(self.child.actions, ["term", "kill"])
        self.assertFalse(self.monitor.commands)

    def test_cancel_during_launch(self):
        self.monitor.data = None
        cancel = Event()
        outcome = []

        def launch():
            try:
                self.guest.start(cancelled=cancel)
            except gs.GuestError:
                outcome.append("cancelled")

        task = Thread(target=launch, daemon=True)
        task.start()
        self.assertTrue(self.monitor.waiting.wait(2))
        cancel.set()
        task.join(2)
        self.assertTrue(self.guest.stop())
        self.assertEqual(outcome, ["cancelled"])
        self.assertEqual(self.child.actions, ["term"])
        self.assertEqual(self.monitor.commands, [])


    def test_bad_monitor_replies_never_signal_readiness(self):
        valid = self.monitor.data
        for data in (b"", b"not-json\n", b"{}\n", b"A" * 70000,
                     valid.replace(b'"id": "cont"', b'"id": "unexpected"'),
                     valid.replace(b'"running": true', b'"running": false')):
            self.monitor.data = data
            self.child.returncode = None
            guest = gs.GuestSupervisor(self.config)
            with self.assertRaises(gs.GuestError):
                guest.start()
            self.assertTrue(guest.stop())
            self.assertEqual(self.child.returncode, -15)

    def test_failed_reap_keeps_disk_and_reports_uncertainty(self):
        self.child.stubborn = self.child.unkillable = True
        self.guest.start()
        self.assertFalse(self.guest.stop())
        self.assertTrue(self.spawn.call_args.args[0].is_dir())

    def test_failed_spawn_does_not_leak_path_or_scratch(self):
        self.spawn.side_effect = OSError("private sensitive details")
        with self.assertRaises(gs.GuestError) as error:
            self.guest.start()
        self.assertNotIn("private", str(error.exception))
        self.assertTrue(self.guest.stop())
        self.assertTrue(self.monitor.closed)
        self.assertEqual(list(self.root.glob("aios-*")), [])

    def test_slow_spawn_cannot_late_resume_after_timeout(self):
        entered, release = Event(), Event()

        def delayed(*_):
            entered.set()
            release.wait(3)
            return self.child

        self.spawn.side_effect = delayed
        start = monotonic()
        try:
            with self.assertRaises(gs.GuestError):
                self.guest.start(timeout_s=0.3)
            self.assertTrue(entered.is_set())
            self.assertFalse(self.guest.stop(timeout_s=0.01))
            self.assertLess(monotonic() - start, 2)
        finally:
            release.set()
        self.assertTrue(self.guest.stop())
        self.assertEqual(self.child.actions, ["term"])
        self.assertFalse(self.monitor.commands)


if __name__ == "__main__":
    unittest.main()

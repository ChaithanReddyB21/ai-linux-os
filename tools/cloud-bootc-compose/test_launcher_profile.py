"""Private profile protocol and simulated adversarial evidence, not a Fedora boot."""
import base64
from contextlib import redirect_stdout
import io
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import ModuleType
import unittest
from unittest.mock import patch

import launcher_profile as profile

HERE = Path(__file__).resolve().parent
NONCE = "e" * 32


def fixture_module():
    mod = ModuleType("guest_fixture")
    original = (HERE / "launcher_observations.py").read_text() + "\n" + profile.BRIDGE_READER + "\n" + (HERE / "launcher_session.py.in").read_text()
    exec(compile(original.replace("DUSK_LAUNCH_NONCE", NONCE), "private-guest", "exec"), mod.__dict__)
    return mod


def unpack_unit(text):
    input_data = next(x.removeprefix("StandardInputData=") for x in text.splitlines() if x.startswith("StandardInputData="))
    wrapper = base64.b64decode(input_data).decode()
    import ast, zlib
    arg = ast.parse(wrapper).body[-1].value.args[0].args[0].args[0].args[0].value
    return zlib.decompress(base64.b85decode(arg)).decode()


class Tests(unittest.TestCase):
    def test_cli_preflight_real_isolated_process(self):
        result = subprocess.run([sys.executable, "-I", "-B", HERE / "launcher_profile.py", "--preflight"],
                                capture_output=True, text=True)
        self.assertEqual((result.returncode, result.stdout, result.stderr),
                         (0, "PASS STATIC_REGISTERED_LAUNCH_PROFILE NO_VM\n", ""))

    def test_cli_missing_stage_private_and_fails(self):
        result = subprocess.run([sys.executable, "-I", "-B", HERE / "launcher_profile.py",
                                 "--test-only", "/not/a/real/dusk.private-stage"], capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, b"BLOCKED LAUNCHER_HOST\n")
        self.assertFalse(result.stderr)

    def test_nested_source_compiles_actual_units(self):
        p = profile.profile()
        setup, observer = [p.make_unit(NONCE, which) for which in (True, False)]
        for unit in (setup, observer):
            self.assertIn("PrivateNetwork=yes\n", unit)
            self.assertIn("NoNewPrivileges=yes\n", unit)
        self.assertIn("InaccessiblePaths=-/home -/var/home -/root\n", observer)
        self.assertIn("RuntimeDirectory=dusk-launch-bridge", observer)
        setup_code = unpack_unit(setup)
        observer_code = unpack_unit(observer)
        for src in (setup_code, observer_code):
            compile(src, "embedded", "exec")
            self.assertNotIn("HOST_NONCE", src)
        self.assertIn("/run/dusk-kde-launcher-observe.py", setup_code)
        self.assertIn("OnlyShowIn=KDE", setup_code)
        self.assertIn("ready() == current and secure()", observer_code)
        self.assertLess(observer_code.index('emit("SESSION_STABLE")'), observer_code.index("dusk-launch-bridge"))
        self.assertLess(observer_code.index("dusk-launch-bridge"), observer_code.index('emit("DONE")'))
        self.assertGreater(len(setup_code), 1000)
        for acc in ("tcg", "kvm"):
            a = p.arguments(acc, NONCE)
            self.assertEqual(a[a.index("-nic") + 1], "none")
            self.assertNotIn("-netdev", a)

    def test_serial_requires_new_marker_and_redacts_untrusted_failure(self):
        p = profile.profile()
        def serial(seq):
            return "".join("DUSKDESK:" + NONCE + ":" + s + "\n" for s in seq).encode()
        self.assertEqual(p.markers(serial(p.STAGES), NONCE, True), list(p.STAGES))
        for seq in (p.STAGES[:-2], p.STAGES[:-2] + ("DONE",), p.STAGES + ("DONE",)):
            with self.assertRaises(p.Failure):
                p.markers(serial(seq), NONCE, True)
        for code in profile.GATES:
            with self.assertRaisesRegex(p.Failure, "^LAUNCHER_" + code + "$"):
                p.markers(serial((*p.STAGES[:-2], "REJECT_LAUNCHER_" + code)), NONCE)
        with self.assertRaises(p.Failure) as capture:
            p.markers(serial((*p.STAGES[:-2], "REJECT_LAUNCHER_private-tab-title")), NONCE)
        self.assertNotIn("private-tab-title", str(capture.exception))

    def test_stale_foreign_signal_or_symlink_does_not_authorize_dispatch(self):
        g = fixture_module()
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "go"
            self.assertFalse(g.consume(f, os.getuid()))
            f.write_text(NONCE)
            f.chmod(0o600)
            self.assertTrue(g.consume(f, os.getuid()))
            with self.assertRaises(g.Gate): g.consume(f, os.getuid() + 1)
            f.chmod(0o644)
            with self.assertRaises(g.Gate): g.consume(f, os.getuid())
            f.chmod(0o600)
            f.write_text("a" * 32)
            with self.assertRaises(g.Gate): g.consume(f, os.getuid())
            f.write_text(NONCE)
            alias = f.with_name("alias")
            alias.symlink_to(f)
            with self.assertRaises(g.Gate): g.consume(alias, os.getuid())

    def test_both_bridge_readers_wait_only_for_the_authentic_publisher(self):
        import time
        g = fixture_module()
        readback = {}
        exec(profile.BRIDGE_READER, readback)
        self.assertIn(profile.BRIDGE_READER, unpack_unit(profile.profile().make_unit(NONCE, False)))
        ready = "REGISTERED_LAUNCH_ACTIVE_DOCUMENT_AI_OFF"
        for typ in ("go", "receipt"):
            wanted = NONCE if typ == "go" else ready
            read = ((lambda p: g.consume(p, os.getuid())) if typ == "go" else
                    (lambda p: readback["bridge_bytes"](p, os.getuid(), 64)))
            for mode in ("published", "persistent", "foreign_link", "replaced"):
                with self.subTest(typ=typ, mode=mode), tempfile.TemporaryDirectory() as t:
                    p = Path(t) / (typ + "-" + NONCE)
                    pending = p.with_suffix(".pending") if mode != "foreign_link" else p.with_suffix(".foreign")
                    pending.write_text(wanted)
                    pending.chmod(0o600)
                    os.link(pending, p)
                    def advance(_):
                        if mode in ("published", "replaced"):
                            if mode == "replaced":
                                p.unlink()
                                p.write_text(wanted)
                                p.chmod(0o600)
                            pending.unlink()
                    with patch.object(time, "sleep", side_effect=advance), patch.object(
                            time, "monotonic", side_effect=(10., 10.1, 12.)):
                        if mode == "published":
                            self.assertEqual(read(p), True if typ == "go" else wanted.encode("ascii"))
                        else:
                            with self.assertRaises((ValueError, g.Gate)):
                                read(p)

    def test_visible_document_belongs_to_active_browser_window_not_history_only(self):
        g = fixture_module()
        class Node:
            def __init__(self, role, name, states, kids=(), pid=0):
                self.role, self.name, self.states, self.kids, self.pid = role, name, states, kids, pid
            def get_role(self): return self.role
            def get_name(self): return self.name
            def get_state_set(self): return self
            def get_child_count(self): return len(self.kids)
            def get_child_at_index(self, i): return self.kids[i]
            def get_process_id(self): return self.pid
            def contains(self, state): return state in self.states
        class Roles:
            FRAME, DOCUMENT_WEB = "frame", "document"
        class States:
            ACTIVE, VISIBLE, SHOWING = "active", "visible", "showing"
        doc = Node("document", g.TITLE, {"showing", "visible"})
        frame = Node("frame", "Firefox window", {"active", "showing", "visible"}, (doc,))
        app = Node("app", "", {}, (frame,), 722)
        desktop = Node("desktop", "", {}, (app,))
        at = type("At", (), {"get_desktop": staticmethod(lambda _: desktop), "Role": Roles, "StateType": States})
        self.assertTrue(g.active_document(at, 722))
        self.assertFalse(g.active_document(at, 123))
        for obj, attr, fake in [(doc, "name", "Unrelated tab"), (doc, "role", "label"),
                                (doc, "states", {"showing"}), (frame, "states", {"showing","visible"}),
                                (frame, "states", {"active","visible"}), (frame, "role", "tooltip")]:
            with patch.object(obj, attr, fake):
                self.assertFalse(g.active_document(at, 722))

    def test_phase_vocabulary_is_fixed_across_receipt_and_runner(self):
        # Match the independent host and guest allowlists before printing reason bytes.
        import ast, re
        g = fixture_module()
        self.assertEqual(profile.GATES, g.GATES + g.PHASES)
        observer = unpack_unit(profile.profile().make_unit(NONCE, False))
        tree = ast.parse(observer)
        self.assertIn(profile.GATES, [tuple(n.value for n in v.elts)
                      for v in ast.walk(tree) if isinstance(v, ast.Tuple)
                      and all(isinstance(n, ast.Constant) and isinstance(n.value, str) for n in v.elts)])
        sh = (HERE / "run_private_launcher_gate.sh").read_text().replace(chr(92) + chr(10), " ")
        reasons = re.search(r"for reason in ([A-Z_ \n]+); do", sh).group(1).split()
        self.assertEqual(reasons, [*profile.GATES, "HOST", "HOST_OR_DESKTOP"])

    def test_exception_phase_through_real_staged_guest_main(self):
        # Execute the actual nested autostart guest program as a module.
        # Only guest-specific dependencies + fixed guest paths use test fixtures.
        import ast, zlib
        from contextlib import ExitStack, redirect_stderr
        from types import SimpleNamespace as NS
        setup = unpack_unit(profile.profile().make_unit(NONCE, True))
        matches = [n.value for n in ast.walk(ast.parse(setup)) if isinstance(n, ast.Constant)
                   and isinstance(n.value, str) and len(n.value) > 3000 and n.value.isascii()]
        scripts = []
        for candidate in matches:
            try:
                script = zlib.decompress(base64.b85decode(candidate)).decode()
            except (ValueError, zlib.error, UnicodeError):
                continue
            if "def guest_main():" in script: scripts.append(script)
        self.assertEqual(len(scripts), 1)
        g = ModuleType("dusk_phase_test_guest")
        exec(compile(scripts[0], "embedded-kde-observer", "exec"), g.__dict__)
        secret = "private/path/client-name"
        for mode, expected, count in (
                ("home", "OBS_HOME", 0), ("isolation", "OBS_ISOLATION", 0),
                ("session", "OBS_SESSION", 0), ("fresh", "OBS_FRESH", 0),
                ("dispatch", "OBS_DISPATCH", 1), ("recheck", "OBS_RECHECK", 1),
                ("procs", "OBS_PROCS", 1), ("entry", "ENTRY", 0),
                ("positive", g.READY, 1), ("unknown", "GUEST", 0)):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as temp, ExitStack() as stack:
                root = Path(temp)
                bridge = root / "run/dusk-launch-bridge"
                bridge.mkdir(parents=True)
                user = NS(pw_name=g.ACCOUNT, pw_uid=1001, pw_dir="/var/home/duskkiosk")
                paths = {"/var/home":root / "var/home", "/var/home/duskkiosk":root / "var/home/duskkiosk",
                         "/sys/fs/selinux/enforce":root / "enforce", "/sys/class/net":root / "net",
                         "/run/ostree-booted":root / "ostree", "/run/dusk-launch-bridge":bridge}
                paths["/var/home/duskkiosk"].mkdir(parents=True)
                paths["/sys/fs/selinux/enforce"].write_text("1")
                (paths["/sys/class/net"] / "lo").mkdir(parents=True)
                paths["/run/ostree-booted"].touch()
                # Invalid home stays invalid; its error occurs before dispatch.
                if mode == "home": user.pw_dir = str(root / "missing")
                def local_path(arg):
                    return paths.get(str(arg), Path(arg))
                def swap(obj, attr, **kw):
                    return stack.enter_context(patch.object(obj, attr, **kw))
                real_stat = Path.stat
                def stat(self, *a, **kw):
                    if self == paths["/var/home/duskkiosk"]:
                        # Keep real mode and all other fields for Path.is_dir.
                        value = list(real_stat(self, *a, **kw))
                        value[4] = 1001
                        return os.stat_result(value)
                    return real_stat(self, *a, **kw)
                swap(g, "Path", side_effect=local_path)
                stack.enter_context(patch.object(Path, "stat", stat))
                swap(g.os, "getuid", return_value=1001)
                swap(g.os, "geteuid", return_value=1001)
                swap(g.pwd, "getpwuid", return_value=user)
                swap(g, "consume", return_value=True)
                if mode != "isolation":
                    ids = [("s", ()), RuntimeError(secret)] if mode=="recheck" else None
                    swap(g, "session", **({"side_effect":ids} if ids else
                        {"side_effect":subprocess.CalledProcessError(1, secret)} if mode=="session"
                        else {"return_value":("s", ())}))
                else:
                    fake = root / "caps"
                    fake.write_text("CapEff: 00000001")
                    paths["/proc/self/status"] = fake
                swap(g, "registered_entry", return_value=mode!="entry")
                if mode == "fresh": swap(g, "check_fresh", side_effect=PermissionError(secret))
                elif mode == "unknown": swap(g, "check_fresh", side_effect=g.ObservationFault(secret))
                else: swap(g, "check_fresh", return_value=None)
                run = swap(g.subprocess, "run", **({"side_effect":subprocess.TimeoutExpired(secret, 1)}
                           if mode=="dispatch" else {"return_value":NS(returncode=0)}))
                swap(g.time, "sleep", return_value=None)
                polls = None
                if mode == "procs": polls = swap(g, "own_procs", side_effect=PermissionError(secret))
                else: swap(g, "sample", return_value=("same",))
                stack.enter_context(patch.dict(sys.modules, {"gi":NS(require_version=lambda *_: None),
                    "gi.repository":NS(Atspi=NS(set_timeout=lambda *_:None))}))
                out, err = io.StringIO(), io.StringIO()
                old_mask = os.umask(0o077)
                try:
                    with redirect_stdout(out), redirect_stderr(err):
                        g.guest_main()
                finally:
                    os.umask(old_mask)
                self.assertEqual((bridge / ("receipt-" + NONCE)).read_bytes(), expected.encode())
                self.assertFalse((bridge / ("receipt-" + NONCE)).with_suffix(".pending").exists())
                self.assertEqual((out.getvalue(), err.getvalue(), run.call_count), ("", "", count))
                if polls: self.assertEqual(polls.call_count, 1)

    def test_pristine_state_must_have_no_agents_or_data(self):
        g = fixture_module()
        with tempfile.TemporaryDirectory() as d, patch.object(g, "own_procs", return_value=()):
            home = Path(d)
            self.assertIsNone(g.check_fresh(os.getuid(), home))
            for part in (".mozilla/firefox", ".config/mozilla/firefox", ".local/state/ai-linux-os"):
                item = home / part
                item.mkdir(parents=True)
                with self.assertRaisesRegex(g.Gate, "FRESH"): g.check_fresh(os.getuid(), home)
                item.rmdir()

    def test_dispatch_only_once_and_refuse_partial_or_changing_identity(self):
        g = fixture_module()
        from contextlib import ExitStack
        from types import SimpleNamespace
        class FakeClock:
            now = 0.
            def monotonic(self): return self.now
            def sleep(self, seconds): self.now += seconds
        for mode in ("success", "different", "denied", "only_once"):
            clock = FakeClock()
            calls = []
            samples = iter(["A", "B", "B"])
            def read_sample(*_):
                if mode == "only_once" and len(calls) == 1:
                    calls.append("first")
                    return "A"
                if mode == "only_once": raise g.Gate("DOCUMENT")
                return next(samples)
            launches = []
            def run(cmd, **kw):
                launches.append((cmd, kw))
                calls.append("dispatch")
                return SimpleNamespace(returncode=7 if mode=="denied" else 0)
            with ExitStack() as stack:
                def swap(obj, attr, **kw):
                    return stack.enter_context(patch.object(obj, attr, **kw))
                swap(g.Path, "is_dir", return_value=True)
                swap(g.Path, "stat", return_value=SimpleNamespace(st_uid=1001))
                swap(g.pwd, "getpwuid", return_value=SimpleNamespace(pw_name=g.ACCOUNT))
                swap(g, "consume", return_value=True)
                ids = iter(["same", "same", "different"])
                swap(g, "session", side_effect=(lambda *_: next(ids)) if mode == "different" else (lambda *_: ("same", ())))
                swap(g, "registered_entry", return_value=True)
                swap(g, "check_fresh", return_value=None)
                swap(g, "sample", side_effect=read_sample)
                swap(g.subprocess, "run", side_effect=run)
                swap(g.time, "monotonic", side_effect=clock.monotonic)
                swap(g.time, "sleep", side_effect=clock.sleep)
                stack.enter_context(patch.dict(sys.modules, {
                    "gi": SimpleNamespace(require_version=lambda *args: None),
                    "gi.repository": SimpleNamespace(Atspi=SimpleNamespace(set_timeout=lambda *args:None))}))
                action = lambda: g.observe(Path("/run/user/1001"), 1001, Path("/var/home/duskkiosk"))
                if mode == "success":
                    action()
                else:
                    with self.assertRaisesRegex(g.Gate, {"different":"CHANGED", "denied":"DISPATCH",
                                                        "only_once":"DOCUMENT"}[mode]): action()
                self.assertEqual(len(launches), 1)
                args, kw = launches[0]
                self.assertEqual(args, ("/usr/bin/kstart", "--application", "ai-linux-os"))
                self.assertNotIn("BROWSER", kw["env"])
                self.assertNotIn("shell", kw)

    def test_no_shadow_state_or_cross_session(self):
        g = fixture_module()
        home = Path("/var/home/duskkiosk")
        runtime = Path("/run/user/1001")
        env = b"WAYLAND_DISPLAY=wayland-0\0XDG_RUNTIME_DIR=/run/user/1001\0DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/1001/bus\0HOME=/home/duskkiosk\0"
        self.assertTrue(g.scope_entries(env, runtime, "wayland-0", home))
        self.assertTrue(g.scope_entries(env + b"XDG_STATE_HOME=/var/home/duskkiosk/.local/state\0", runtime, "wayland-0", home))
        for bad in (b"XDG_STATE_HOME=/tmp/hidden\0", b"XDG_DATA_HOME=/tmp/overrides\0",
                    b"XDG_CONFIG_HOME=/tmp/override\0", b"HOME=/tmp/other\0", b"XDG_RUNTIME_DIR=/run/user/1001\0"):
            self.assertFalse(g.scope_entries(env + bad, runtime, "wayland-0", home))
        self.assertFalse(g.scope_entries(env, runtime, "wayland-1", home))
        self.assertFalse(g.scope_entries(env, Path("/run/user/1002"), "wayland-0", home))

    def test_direct_local_process_listener_attribution_not_native_dispatch(self):
        # This runs the genuine Workbench CLI in a test home on the editing
        # machine. Its PID/FD/listener and API must agree; it is NOT KDE evidence.
        import time
        g = fixture_module()
        repo = HERE.parents[1]
        with tempfile.TemporaryDirectory() as d:
            home = Path(d)
            env = {"HOME": d, "PATH": "/usr/bin", "XDG_STATE_HOME": str(home / "state"),
                   "BROWSER": "/bin/false", "LANG": "C.UTF-8", "PYTHONUNBUFFERED": "1"}
            tick = time.clock_gettime_ns(time.CLOCK_BOOTTIME) * os.sysconf("SC_CLK_TCK") // 10**9
            time.sleep(2 / os.sysconf("SC_CLK_TCK"))
            # -E ignores unbuffered env; poll its FD table rather than stdout.
            worker = subprocess.Popen(list(x.decode() for x in g.WORKBENCH_ARGS.split(b"\0")[:-1]),
                          executable="/usr/bin/python3", cwd=repo, env=env,
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL)
            with patch.object(g, "PACKAGE", repo):
                try:
                    until = time.monotonic() + 8
                    probe = None
                    while worker.poll() is None and time.monotonic() < until:
                        probe = g.package_listener(Path("/proc") / str(worker.pid), os.getuid(), tick)
                        if probe: break
                        time.sleep(.06)
                    self.assertIsNotNone(probe)
                    start, port = probe
                    self.assertTrue(g.loopback_ready(port))
                    self.assertEqual(g.package_listener(Path("/proc")/str(worker.pid), os.getuid(), tick), probe)
                    self.assertIsNone(g.package_listener(Path("/proc")/str(worker.pid), os.getuid(), start))
                    self.assertTrue((home/"state/ai-linux-os/routines.sqlite3").is_file())
                    self.assertFalse((home/"state/ai-linux-os/usage.sqlite3").exists())
                finally:
                    worker.terminate()
                    worker.wait(timeout=5)

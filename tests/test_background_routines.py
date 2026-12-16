"""Status-only tests. No session bus or actual systemd command is used."""
from __future__ import annotations

from contextlib import closing, contextmanager
import errno
import hashlib
import http.client
import io
import json
import os
from pathlib import Path
import stat
import subprocess
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from aios import background_routines as bg
from aios.service import LocalService
from aios.workbench import make_server


def timer(enable="disabled", active="inactive", **overrides):
    fields = {"LoadState": "loaded", "FragmentPath": "/usr/lib/systemd/user/dusk-routine.timer",
              "DropInPaths": "", "Unit": "dusk-routine.service", "UnitFileState": enable,
              "ActiveState": active, "SubState": "waiting" if active == "active" else "dead"}
    fields.update(overrides)
    return "".join(f"{k}={v}\n" for k, v in fields.items()).encode()


def service(**overrides):
    fields = {"LoadState": "loaded","FragmentPath": "/usr/lib/systemd/user/dusk-routine.service",
              "DropInPaths": "", "Type": "oneshot", "Restart": "no",
              "TriggeredBy": "dusk-routine.timer", "Result": "success", "ActiveState": "inactive"}
    fields.update(overrides)
    return "".join(f"{k}={v}\n" for k,v in fields.items()).encode()


def session(**overrides):
    fields = {"User": str(os.geteuid()),"Class": "user", "Remote": "no", "Active": "yes"}
    fields.update(overrides)
    return "".join(f"{k}={v}\n" for k,v in fields.items()).encode()


def conditions(state, *, negate=False, trigger=False):
    return json.dumps({"type": "a(sbbsi)", "data": [
        ["ConditionUser", False, True, "root", 1],
        ["ConditionPathExists", trigger, negate, str(state / bg._MARKER), 1],
    ]}).encode()


@unittest.skipUnless(os.name == "posix", "private path fixtures need POSIX ownership")
class BackgroundRoutinesTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve(strict=True)
        self.state = self.root / "Work bench state"
        self.marker = self.state / bg._MARKER
        self.env = {"PATH": "/usr/bin:/bin", "LC_ALL": "C",
                    "DBUS_SESSION_BUS_ADDRESS": "unix:path=/synthetic/user/bus"}
        self.commands = []
        self.replies = [timer()]
        self.runner = self.make_patch("aios.background_routines.subprocess.run", side_effect=self.fake_run)
        self.bus = self.make_patch("aios.background_routines._bus_environment", return_value=self.env)
        self.make_patch("aios.background_routines.sys.platform", "linux")
        self.make_patch("aios.background_routines._pinned_service_file", return_value=True)
        self.session_env = patch.dict(os.environ, {"XDG_SESSION_ID": "c42"})
        self.session_env.start()
        self.addCleanup(self.session_env.stop)

    def make_patch(self, *args, **kwargs):
        p = patch(*args, **kwargs)
        self.addCleanup(p.stop)
        return p.start()

    def fake_run(self, argv, **kwargs):
        self.commands.append(argv)
        if argv[0] == "/usr/bin/loginctl":
            self.assertEqual(argv[1:5], ("--no-pager","--all","show-session","c42"))
            self.assertEqual(set(argv[5:]), {"--property="+key for key in bg._SESSION_FIELDS})
        else:
            self.assertIn(argv, (bg._TIMER_QUERY, bg._SERVICE_QUERY, bg._CONDITION_QUERY))
        self.assertNotIn("start", argv)
        self.assertNotIn("enable", argv)
        self.assertEqual(kwargs["env"], self.env)
        self.assertGreater(kwargs["timeout"], 0)
        self.assertLessEqual(kwargs["timeout"], bg._PROBE_BUDGET_SECONDS)
        self.assertTrue(kwargs["check"])
        self.assertEqual(kwargs["stderr"], subprocess.DEVNULL)
        if not self.replies:
            raise AssertionError("unexpected command")
        body = self.replies.pop(0)
        if isinstance(body, BaseException):
            raise body
        return subprocess.CompletedProcess(argv, 0, stdout=body)

    def result(self):
        return bg.background_routines_status(self.state)

    def consent(self):
        self.state.mkdir(mode=0o700)
        self.marker.touch(mode=0o600)

    def unavailable(self):
        self.assertEqual(self.result(), {"state": "unavailable"})

    def test_off_does_not_create_missing_state(self):
        self.assertEqual(self.result(), {"state": "off"})
        self.assertFalse(self.state.exists())
        self.assertEqual(self.commands, [bg._TIMER_QUERY])

    def test_on_checks_actual_consent_path_and_preserves_state(self):
        self.consent()
        self.marker.write_bytes(b"private marker contents not needed")
        previous = self.marker.stat()
        self.replies = [timer("enabled", "active"), service(), conditions(self.state), session()]
        self.assertEqual(self.result(), {"state": "on"})
        self.assertEqual(self.commands, [bg._TIMER_QUERY, bg._SERVICE_QUERY, bg._CONDITION_QUERY, self.commands[3]])
        self.assertEqual(list(self.state.iterdir()), [self.marker])
        self.assertEqual(self.marker.stat().st_mtime_ns, previous.st_mtime_ns)
        self.assertEqual(self.marker.stat().st_atime_ns, previous.st_atime_ns)

    def test_canonical_candidate_publishes_the_expected_nontriggering_conditions(self):
        source = (Path(__file__).resolve().parents[1] /
                  "desktop/systemd/dusk-routine.timer").read_text()
        expected = "%S/ai-linux-os/" + bg._MARKER
        self.assertIn("ConditionUser=!root", source.splitlines())
        self.assertIn("ConditionPathExists=" + expected, source.splitlines())
        self.assertIn("Unit=dusk-routine.service", source.splitlines())
        # The unit parser resolves %S before advertising a runtime ConditionPathExists.
        # The isolated status fixture uses a disposable stand-in for that path.
        self.assertTrue(bg._timer_matches_state(conditions(self.state).decode(), self.state))

    def test_enabling_or_active_without_consent_is_unavailable(self):
        for enable, active in (("enabled", "inactive"), ("enabled", "active"),
                               ("disabled", "active"), ("masked", "inactive"),
                               ("disabled", "failed")):
            with self.subTest(enable=enable, active=active):
                self.replies = [timer(enable, active)]
                self.unavailable()

    def test_consent_without_active_enabled_timer_is_unavailable(self):
        self.consent()
        for enable, active in (("disabled", "inactive"), ("enabled", "inactive"),
                               ("disabled", "active"), ("enabled-runtime", "active"),
                               ("enabled", "failed")):
            with self.subTest(enable=enable, active=active):
                self.replies = [timer(enable, active)]
                self.unavailable()
        self.assertNotIn(bg._CONDITION_QUERY, self.commands)

    def test_active_elapsed_unknown_or_missing_substate_is_not_on(self):
        self.consent()
        for substate in ("elapsed", "dead", "unknown", "", "WAITING", None):
            with self.subTest(substate=substate):
                raw = timer("enabled", "active", SubState=substate)
                if substate is None:
                    raw = raw.replace(b"SubState=None\n", b"")
                self.replies = [raw]
                self.unavailable()
        self.assertEqual(self.commands, [bg._TIMER_QUERY] * 6)

    def test_failed_or_wrongly_triggered_service_is_not_on(self):
        self.consent()
        for invalid in ({"TriggeredBy": ""}, {"TriggeredBy": "other.timer"},
                        {"TriggeredBy": "dusk-routine.timer other.timer"},
                        {"Result": "exit-code"}, {"Result": "timeout"},
                        {"ActiveState": "failed"}, {"ActiveState": "deactivating"}):
            with self.subTest(invalid=invalid):
                self.replies = [timer("enabled", "active"), service(**invalid)]
                self.unavailable()
        self.assertNotIn(bg._CONDITION_QUERY, self.commands)

    def test_running_timer_with_activating_oneshot_is_on(self):
        self.consent()
        self.replies = [timer("enabled", "active", SubState="running"),
                        service(ActiveState="activating"), conditions(self.state), session()]
        self.assertEqual(self.result(), {"state": "on"})
        self.assertEqual(len(self.commands), 4)

    def test_off_requires_consistent_dead_timer(self):
        self.replies = [timer(SubState="waiting")]
        self.unavailable()
        self.assertFalse(self.state.exists())
        self.assertEqual(self.commands, [bg._TIMER_QUERY])

    def test_custom_state_or_alteration_in_timer_condition_cannot_show_on(self):
        self.consent()
        for body in (conditions(self.root / "someone else's state"),
                     conditions(self.state, negate=True), conditions(self.state, trigger=True),
                     b'{"type":"a(sbbsi)","data":[]}',
                     b'{"type":"a(sbbsi)","type":"a(sbbsi)","data":[]}'):
            with self.subTest(body=body):
                self.replies = [timer("enabled", "active"), service(), body, session()]
                self.unavailable()

    def test_revoking_during_read_never_reports_on(self):
        self.consent()
        def run_with_revoke(argv, **kwargs):
            result = self.fake_run(argv, **kwargs)
            if argv == bg._CONDITION_QUERY:
                self.marker.unlink()
            return result
        self.runner.side_effect = run_with_revoke
        self.replies = [timer("enabled", "active"), service(), conditions(self.state), session()]
        self.unavailable()

    def test_incorrect_management_scope_or_uninstalled_timer(self):
        for payload in (timer(LoadState="not-found"), timer(FragmentPath="/tmp/untrusted.timer"),
                        timer(DropInPaths="/tmp/override.conf"), timer(Unit="other.service"),
                        timer()+b"Unit=ignored\n", b"\xff", b"x"*4097):
            with self.subTest(payload=payload[:44]):
                self.replies = [payload]
                self.unavailable()

    def test_missing_bus_does_not_run_any_commands(self):
        self.bus.side_effect = FileNotFoundError("/private/user/runtime")
        self.unavailable()
        self.runner.assert_not_called()

    def test_timeout_error_and_missing_binary_never_leak_details(self):
        for error in (
            subprocess.TimeoutExpired(["private argv"], 2, output=b"private output"),
            subprocess.CalledProcessError(1, ["private argv"], stderr=b"private stderr"),
            FileNotFoundError("/private/command"),
        ):
            with self.subTest(cls=type(error)):
                self.replies = [error]
                self.unavailable()

    def test_unprivate_state_and_linked_marker_fail_before_commands(self):
        self.consent()
        self.state.chmod(0o755)
        self.unavailable()
        self.state.chmod(0o700)
        self.marker.chmod(0o622)
        self.unavailable()
        self.marker.chmod(0o600)
        alias = self.root / "external file"
        alias.hardlink_to(self.marker)
        self.unavailable()
        self.marker.unlink()
        self.marker.symlink_to(alias)
        self.unavailable()
        self.runner.assert_not_called()

    def test_state_alias_is_not_trusted(self):
        self.consent()
        alias = self.root / "aliased state"
        alias.symlink_to(self.state, target_is_directory=True)
        self.assertEqual(bg.background_routines_status(alias), {"state": "unavailable"})
        self.runner.assert_not_called()

    def test_service_is_loaded_and_exact_but_may_be_inactive_oneshot(self):
        self.consent()
        self.replies = [timer("enabled","active"), service(LoadState="not-found")]
        self.unavailable()
        self.replies = [timer("enabled","active"), service(DropInPaths="/private/override")]
        self.unavailable()
        with patch.object(bg, "_pinned_service_file",return_value=False):
            self.replies = [timer("enabled","active")]
            self.unavailable()

    def test_missing_invalid_remote_inactive_or_wrong_owner_login_never_means_on(self):
        self.consent()
        for env in ("", "bad/session", "x"*25):
            with self.subTest(env=env), patch.dict(os.environ, {"XDG_SESSION_ID":env}):
                self.unavailable()
        self.runner.assert_not_called()
        for bad in (session(Remote="yes"),session(Active="no"),session(Class="manager"),
                    session(User=str(os.geteuid()+1))):
            with self.subTest(bad=bad):
                self.replies = [timer("enabled","active"),service(),conditions(self.state),bad]
                self.unavailable()

    def test_nondefault_uses_no_subprocess(self):
        self.consent()
        self.assertEqual(bg.background_routines_status(
            self.state,expected_state_dir=self.root/"default"), {"state":"unavailable"})
        self.bus.assert_not_called()
        self.runner.assert_not_called()

    def test_shared_budget_cannot_start_second_subprocess_after_first_spent_it(self):
        self.consent()
        self.replies = [timer("enabled","active")]
        with patch.object(bg.time, "monotonic", side_effect=[100.0,100.1,100.3]):
            self.unavailable()
        self.assertEqual(self.commands, [bg._TIMER_QUERY])
        self.assertAlmostEqual(self.runner.call_args.kwargs["timeout"],0.15, places=6)

    def test_non_linux_and_root_do_not_use_user_manager(self):
        with patch.object(bg.sys, "platform", "win32"):
            self.unavailable()
        with patch("aios.background_routines.os.geteuid", return_value=0):
            self.unavailable()
        self.bus.assert_not_called()
        self.runner.assert_not_called()

    def test_workbench_get_follows_manager_without_cache_or_activation(self):
        # Use the normal state resolver and real status provider on one server.
        # Only this test's private directory and the manager fixtures change.
        state_env = patch.dict(os.environ, {"XDG_STATE_HOME": str(self.root)})
        state_env.start()
        self.addCleanup(state_env.stop)
        ui = self.root / "ui"
        ui.mkdir()
        state = self.root / "ai-linux-os"
        marker = state / bg._MARKER
        with patch("aios.service._available", side_effect=lambda key: key == "routines"):
            app = LocalService(state)
        with make_server(ui, app.project_status, command=app.command,
                         background_status=app.background_routines_status) as server:
            thread = threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True)
            thread.start()
            try:
                def get(host=None):
                    with closing(http.client.HTTPConnection(
                            "127.0.0.1", server.server_port, timeout=3)) as client:
                        client.request("GET", "/api/status", headers={"Host": host} if host else {})
                        response = client.getresponse()
                        self.assertEqual(response.getheader("Cache-Control"), "no-store")
                        return response.status, response.read()

                login = ("/usr/bin/loginctl", "--no-pager", "--all", "show-session", "c42",
                         *("--property=" + key for key in bg._SESSION_FIELDS))
                queries = [bg._TIMER_QUERY, bg._SERVICE_QUERY, bg._CONDITION_QUERY, login]

                def check(expected, *snapshots):
                    self.replies = list(snapshots)
                    self.commands.clear()
                    code, body = get()
                    self.assertEqual(code, 200)
                    data = json.loads(body)
                    self.assertEqual(data["background_routines"], {"state": expected})
                    self.assertEqual(data["today"], [])
                    self.assertNotIn(str(state).encode(), body)
                    self.assertEqual(self.commands, queries[:len(snapshots)])
                    self.assertEqual(self.replies, [])

                self.assertEqual(get("invalid.example")[0], 403)
                self.runner.assert_not_called()
                waiting = timer("enabled", "active")
                check("off", timer())
                check("unavailable", waiting)  # No opt-in.
                self.assertFalse(marker.exists())
                marker.touch(mode=0o600)
                check("on", waiting, service(), conditions(state), session())
                check("unavailable", timer("enabled", "active", SubState="elapsed"))
                check("unavailable", waiting, service(Result="exit-code"))
                check("unavailable", waiting, service(), conditions(state), session(Remote="yes"))
                check("unavailable", subprocess.TimeoutExpired("systemctl", 0.25))
                check("on", waiting, service(), conditions(state), session())
                with patch.dict(os.environ, {"XDG_STATE_HOME": str(ui)}):
                    check("unavailable")  # Nondefault store: no manager probe.
                marker.unlink()
                check("unavailable", waiting)
                check("off", timer())
                self.assertFalse(marker.exists())
            finally:
                server.shutdown()
                thread.join(timeout=3)
                self.assertFalse(thread.is_alive())

    def test_local_service_method_is_not_project_status(self):
        # Optional feature stores are not initialized for this status-only smoke test.
        with patch("aios.service._available", return_value=False):
            service = LocalService(self.state)
        self.assertNotIn("background_routines", service.project_status())
        self.runner.assert_not_called()
        with patch("aios.workbench.default_state_dir", return_value=self.state):
            self.assertEqual(service.background_routines_status(), {"state": "off"})
        self.assertEqual(list(self.state.iterdir()), [])
        self.assertNotIn("background_routines", service.project_status())
        self.assertEqual(len(self.commands), 1)


@unittest.skipUnless(os.name == "posix", "private path fixtures need POSIX ownership")
class FedoraDropInStatusTest(unittest.TestCase):
    # A tiny stand-in for the official payload. The product retains its exact
    # Fedora package hash; only the fixture substitutes its own known digest.
    body = b"[Service]\nTimeoutStopFailureMode=abort\n"
    path = Path("/usr/lib/systemd/user/service.d/10-timeout-abort.conf")
    state = Path("/synthetic/home/.local/state/ai-linux-os")
    env = {"PATH": "/usr/bin:/bin", "LC_ALL": "C"}

    def setUp(self):
        self.replies = [timer("enabled", "active"), service(DropInPaths=str(self.path)),
                        conditions(self.state), session(User="1000")]
        self.start_patch(patch.object(bg.sys, "platform", "linux"))
        self.start_patch(patch.dict(os.environ, {"XDG_SESSION_ID": "c42"}))
        self.start_patch(patch.object(bg.os, "geteuid", return_value=1000))
        self.start_patch(patch.object(bg, "_canonical", side_effect=lambda path: path))
        self.consent = self.start_patch(patch.object(bg, "_consent", return_value=True))
        self.start_patch(patch.object(bg, "_bus_environment", return_value=self.env))
        self.start_patch(patch.object(bg, "_pinned_service_file", return_value=True))
        self.runner = self.start_patch(patch.object(bg.subprocess, "run", side_effect=self.respond))

    def start_patch(self, fixture):
        self.addCleanup(fixture.stop)
        return fixture.start()

    def respond(self, argv, **kwargs):
        self.assertEqual(kwargs["env"], self.env)
        self.assertGreater(kwargs["timeout"], 0)
        self.assertLessEqual(kwargs["timeout"], 0.25)
        self.assertIn(argv[0], ("/usr/bin/systemctl", "/usr/bin/busctl", "/usr/bin/loginctl"))
        self.assertTrue({"show", "get-property", "show-session"}.intersection(argv))
        return subprocess.CompletedProcess(argv, 0, stdout=self.replies.pop(0))

    def result(self):
        return bg.background_routines_status(self.state, expected_state_dir=self.state)

    @contextmanager
    def vendor_file(self, *, body=None, uid=0, mode=stat.S_IFREG | 0o644, nlink=1,
                    alias=None, open_error=None):
        payload = self.body if body is None else body

        class MemoryFile(io.BytesIO):
            def fileno(self):
                return 17

        with (patch.object(Path, "resolve", return_value=alias or self.path) as resolve,
              patch.object(bg.os, "open", return_value=17, side_effect=open_error) as opened,
              patch.object(bg.os, "fdopen", return_value=MemoryFile(payload)),
              patch.object(bg.os, "fstat", return_value=SimpleNamespace(
                  st_uid=uid, st_mode=mode, st_nlink=nlink, st_size=len(payload))),
              patch.object(bg, "_FEDORA_STOP_DROPIN_SHA256", hashlib.sha256(self.body).hexdigest())):
            yield resolve, opened

    def test_exact_reported_fedora_path_is_read_only_and_can_show_on(self):
        self.assertEqual(bg._FEDORA_STOP_DROPIN, self.path)
        self.assertEqual(bg._FEDORA_STOP_DROPIN_SHA256,
                         "65ada61f9dc2af8c0cf87c3c71fe0eea50a664c07d451cb478238aed64f1cf41")
        with self.vendor_file() as (resolve, opened):
            self.assertEqual(self.result(), {"state": "on"})
        resolve.assert_called_once_with(strict=True)
        opened.assert_called_once_with(self.path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        self.assertEqual(self.runner.call_count, 4)

    def test_empty_list_still_works_and_unexpected_paths_are_not_opened(self):
        for dropin, expected in (("", "on"), ("/etc/systemd/user/service.d/10-timeout-abort.conf", "unavailable"),
                                 (f"{self.path} /tmp/local.conf", "unavailable"),
                                 (f"{self.path} {self.path}", "unavailable")):
            with self.subTest(dropin=dropin), self.vendor_file() as (resolve, opened):
                self.replies = [timer("enabled", "active"), service(DropInPaths=dropin),
                                conditions(self.state), session(User="1000")]
                self.assertEqual(self.result(), {"state": expected})
                resolve.assert_not_called()
                opened.assert_not_called()

    def test_untrusted_bytes_or_file_metadata_cannot_show_on(self):
        for props in ({"body": self.body + b"# unexpected\n"}, {"uid": 1000}, {"nlink": 2},
                      {"mode": stat.S_IFREG | 0o666}, {"mode": stat.S_IFDIR | 0o644},
                      {"alias": Path("/untrusted/link-target")},
                      {"open_error": OSError(errno.ELOOP, "no symlinks")},
                      {"open_error": FileNotFoundError("/private/package")}):
            with self.subTest(props=props), self.vendor_file(**props) as (_, opened):
                self.replies = [timer("enabled", "active"), service(DropInPaths=str(self.path))]
                self.assertEqual(self.result(), {"state": "unavailable"})
                if "alias" in props:
                    opened.assert_not_called()

    def test_oneshot_and_timer_policy_remain_strict(self):
        with self.vendor_file() as (_, opened):
            self.replies = [timer("enabled", "active"), service(DropInPaths=str(self.path), Type="simple")]
            self.assertEqual(self.result(), {"state": "unavailable"})
            self.replies = [timer("enabled", "active", DropInPaths=str(self.path))]
            self.assertEqual(self.result(), {"state": "unavailable"})
            opened.assert_not_called()

    def test_vendor_does_not_bypass_login_or_final_consent(self):
        with self.vendor_file():
            self.replies[-1] = session(User="1000", Remote="yes")
            self.assertEqual(self.result(), {"state": "unavailable"})
        with self.vendor_file():
            self.consent.side_effect = [True, False]
            self.replies = [timer("enabled", "active"), service(DropInPaths=str(self.path)),
                            conditions(self.state), session(User="1000")]
            self.assertEqual(self.result(), {"state": "unavailable"})

    def test_vendor_check_cannot_refresh_the_shared_budget(self):
        with self.vendor_file(), patch.object(bg.time, "monotonic",
                                              side_effect=[100.0, 100.01, 100.02, 100.03, 100.04, 100.251]):
            self.assertEqual(self.result(), {"state": "unavailable"})
        self.assertEqual(self.runner.call_count, 2)



if __name__ == "__main__":
    unittest.main()

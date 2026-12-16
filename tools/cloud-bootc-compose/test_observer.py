"""Contract tests for the disposable Dusk desktop observer. No actual logins."""
import contextlib
import io
import re
import stat
import types
import unittest
import plasma as p

NONCE = 'c' * 32

def serial(tag, values, nonce=NONCE):
    return ''.join(tag + ':' + nonce + ':' + item + '\r\n' for item in values).encode()

class Observer(unittest.TestCase):
    def test_graphite_is_guarded_and_scoped_to_disposable_home(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        import hashlib
        import os
        from unittest.mock import patch
        src = p.SETUP[p.SETUP.index("def seed_dusk():"):p.SETUP.index("# Fedora Plasma Welcome")]
        self.assertLess(p.SETUP.index('"NEW_LOCKED_USER"'), p.SETUP.index(src))
        for case in ("fresh", "existing", "dangling", "wrong_user", "missing", "unsafe",
                     "wrong_desktop", "wrong_icon", "linked_icon", "unsafe_desktop",
                     "hardlinked_icon", "shadow_desktop", "wrong_style", "linked_style"):
            with self.subTest(case=case), TemporaryDirectory() as tmp:
                root = Path(tmp)
                home = root / "home/duskkiosk"
                cfg = home / ".config"
                cfg.mkdir(parents=True, mode=0o700)
                rc = cfg / "plasmarc"
                unrelated = root / "untouched"
                if case == "existing":
                    rc.write_bytes(b"[Theme]\nname=original\n")
                if case == "dangling":
                    rc.symlink_to(unrelated)
                style = root / "usr/share/plasma/desktoptheme/dusk-night"
                style.mkdir(parents=True)
                fixed_style = b"style"
                adapted = src
                digest_style = hashlib.sha256(fixed_style).hexdigest()
                for name in ("colors", "metadata.json", "plasmarc"):
                    path = style / name
                    path.write_bytes(b"bad" if case == "wrong_style" and name == "colors" else fixed_style)
                    adapted, count = re.subn(r'(\("' + re.escape(name) + r'", ")[0-9a-f]{64}(?="\))',
                                              r'\g<1>' + digest_style, adapted)
                    self.assertEqual(count, 1)
                if case == "linked_style":
                    sample = (style / "colors").rename(style / "colors-local")
                    (style / "colors").symlink_to(sample.name)
                if case == "missing":
                    (style / "colors").unlink()
                if case == "unsafe":
                    (style / "metadata.json").chmod(0o666)
                # The existing asset digest and ownership guards stay intact.
                # CI only fetches verifier sources, so fixture bytes are local.
                assets = root / "usr/share/ai-linux-os/dusk"
                assets.mkdir(parents=True)
                for name, raw in (("layout.js", b'})("preview");\n'), ("Dusk.png", b"fixture")):
                    (assets / name).write_bytes(raw)
                    adapted, count = re.subn(r'(asset\("' + re.escape(name) + r'", ")[0-9a-f]{64}',
                                              r'\g<1>' + hashlib.sha256(raw).hexdigest(), adapted)
                    self.assertEqual(count, 1)
                for loc, sample, digest, bad in (
                    ("usr/share/applications/ai-linux-os-agent-desk.desktop", b"d" * 364,
                     "b0f94ae7e7ce12381a64b2ac1832b02573417c05fdfed87a5396f5fdfaf2462e", "wrong_desktop"),
                    ("usr/share/icons/hicolor/scalable/apps/ai-linux-os.svg", b"i" * 580,
                     "539948f11d4f0a75efba7b29c7dd39e67d846caca179dc26dace0cb56493cb4d", "wrong_icon"),
                ):
                    installed = root / loc
                    installed.parent.mkdir(parents=True)
                    installed.write_bytes(sample if case != bad else b"x" * len(sample))
                    adapted = adapted.replace(digest, hashlib.sha256(sample).hexdigest(), 1)
                    if case == "linked_icon" and bad == "wrong_icon":
                        target = installed.rename(installed.with_name("other.svg"))
                        installed.symlink_to(target)
                    if case == "unsafe_desktop" and bad == "wrong_desktop":
                        installed.chmod(0o666)
                    if case == "hardlinked_icon" and bad == "wrong_icon":
                        (installed.parent / "duplicate.svg").hardlink_to(installed)
                if case == "shadow_desktop":
                    shadow = home / ".local/share/applications/ai-linux-os-agent-desk.desktop"
                    shadow.parent.mkdir(parents=True)
                    shadow.write_bytes(b"local override")
                old_stat = Path.stat
                def stat_as_guest(path, *args, **kwargs):
                    st = old_stat(path, *args, **kwargs)
                    if path.is_relative_to(root / "usr"):
                        values = list(st)
                        values[4] = 0
                        return os.stat_result(values)
                    return st
                calls = []
                def require(ok, label):
                    if not ok:
                        raise p.Failure(label)
                u = types.SimpleNamespace(pw_uid=os.getuid(), pw_gid=os.getgid(),
                                          pw_dir="/home/duskkiosk")
                ns = dict(P=lambda path: root / path.lstrip("/"), stat=stat, os=os,
                          subprocess=p.subprocess, hashlib=hashlib, u=u, require_fixture=require,
                          read=lambda *args: calls.append(args),
                          user="other" if case == "wrong_user" else "duskkiosk")
                with patch.object(Path, "stat", stat_as_guest):
                    if case in ("fresh", "hardlinked_icon"):
                        exec(compile(adapted, "<dusk>", "exec"), ns)
                        self.assertEqual(rc.read_bytes(), b"[Theme]\nname=dusk-night\n")
                        self.assertEqual(stat.S_IMODE(rc.stat().st_mode), 0o600)
                        self.assertEqual(len(calls), 1)
                        self.assertEqual(calls[0][0], "/usr/sbin/restorecon")
                        self.assertIn(str(rc), calls[0])
                        self.assertEqual((cfg / "kdeglobals").read_bytes(),
                                         b"[KDE]\nLookAndFeelPackage=org.dusk.fixture\n")
                    else:
                        with self.assertRaisesRegex(p.Failure, "^DUSK_LAYOUT$"):
                            exec(compile(adapted, "<dusk>", "exec"), ns)
                        if case != "shadow_desktop":
                            self.assertFalse((home / ".local").exists())
                        else:
                            self.assertEqual(shadow.read_bytes(), b"local override")
                        self.assertEqual(calls, [])
                        if case == "existing":
                            self.assertEqual(rc.read_bytes(), b"[Theme]\nname=original\n")
                        elif case == "dangling":
                            self.assertTrue(rc.is_symlink())
                            self.assertFalse(unrelated.exists())
                        else:
                            self.assertFalse(os.path.lexists(rc))

    def test_fresh_welcome_seed_is_private_and_exclusive(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        import os
        src = p.SETUP[p.SETUP.index('def seed_welcome():'):p.SETUP.index('updated = config.replace')]
        self.assertLess(p.SETUP.index('"NEW_LOCKED_USER"'),p.SETUP.index(src))
        self.assertLess(p.SETUP.index(src),p.SETUP.index('emit("FIXTURE_READY")'))
        for case in ('new', 'skel', 'wrong-home', 'bad-mode', 'file', 'link', 'directory-link', 'relabel', 'lock-file', 'lock-link', 'wallet-file', 'wallet-link'):
            with self.subTest(case=case), TemporaryDirectory() as root:
                home = Path(root, 'var/home/duskkiosk')
                home.mkdir(parents=True, mode=0o700)
                directory = home / '.config'
                welcome = directory / 'plasma-welcomerc'
                lock = directory / 'kscreenlockerrc'
                wallet = directory / 'kwalletrc'
                target = Path(root, 'other')
                target.mkdir()
                if case == 'directory-link':
                    directory.symlink_to(target)
                elif case != 'new':
                    directory.mkdir(mode=0o700)
                if case == 'link': welcome.symlink_to(target/'untouched')
                if case == 'file': welcome.write_bytes(b'untouched')
                if case == 'lock-link': lock.symlink_to(target/'untouched')
                if case == 'lock-file': lock.write_bytes(b'untouched')
                if case == 'wallet-link': wallet.symlink_to(target/'untouched')
                if case == 'wallet-file': wallet.write_bytes(b'untouched')
                if case == 'bad-mode': directory.chmod(0o777)
                def require(ok, reason):
                    if not ok: raise p.Failure(reason)
                calls = []
                def read(*args):
                    calls.append(args)
                    if case == 'relabel': raise PermissionError('PRIVATE')
                u = types.SimpleNamespace(pw_uid=os.getuid(),pw_gid=os.getgid(),
                                          pw_dir='/other' if case == 'wrong-home' else '/var/home/duskkiosk')
                ns = dict(os=os, stat=stat, user='duskkiosk', u=u, read=read, subprocess=p.subprocess,
                          P=lambda path: Path(root, path.lstrip('/')), require_fixture=require)
                if case in ('new','skel'):
                    exec(compile(src, '<seed>', 'exec'), ns)
                    self.assertEqual(calls, [('/usr/sbin/restorecon', str(directory), str(path))
                                             for path in (welcome, lock, wallet)])
                    self.assertEqual(stat.S_IMODE(wallet.stat().st_mode), 0o600)
                    self.assertEqual(wallet.read_bytes(), b'[Wallet]\nEnabled=false\n')
                    self.assertEqual(stat.S_IMODE(lock.stat().st_mode), 0o600)
                    self.assertEqual(lock.read_bytes(), b'[Daemon]\nAutolock=true\nTimeout=25\n')
                    self.assertEqual(stat.S_IMODE(welcome.stat().st_mode),0o600)
                    self.assertEqual(welcome.read_bytes(), b'[General]\nLastSeenVersion=6.8.0\nShowUpdatePage=false\nLiveEnvironment=false\n')
                else:
                    with self.assertRaisesRegex(p.Failure,'^WELCOME_CONFIG$'):
                        exec(compile(src, '<seed>', 'exec'), ns)
                    self.assertEqual(list(target.iterdir()), [])
                    if case == 'wallet-file': self.assertEqual(wallet.read_bytes(), b'untouched')
                    if case == 'lock-file': self.assertEqual(lock.read_bytes(), b'untouched')
                    if case == 'file': self.assertEqual(welcome.read_bytes(), b'untouched')

    def test_welcome_absence_is_account_scoped(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        import os
        ns = self.startup(None)
        with TemporaryDirectory() as root:
            ns['P'] = lambda name: Path(root)
            proc = Path(root, '31')
            proc.mkdir()
            ns['u'].pw_uid = os.getuid()
            self.assertTrue(ns['no_welcome']()) # exited during the scan
            (proc/'comm').write_text('plasmashell\n')
            self.assertTrue(ns['no_welcome']())
            (proc/'comm').write_text('plasma-welcome\n')
            self.assertFalse(ns['no_welcome']())
            ns['u'].pw_uid += 1
            self.assertTrue(ns['no_welcome']())

    def test_scope(self):
        unit = p.make_unit(NONCE, False)
        for option in ['ProtectSystem=strict', 'ProtectHome=read-only',
                       'InaccessiblePaths=-/home -/var/home -/root',
                       'User=duskkiosk', 'CapabilityBoundingSet=',
                       'NoNewPrivileges=yes', 'PrivateNetwork=yes']:
            self.assertIn(option, unit.splitlines())
        self.assertNotIn('ProtectHome=yes', unit)

    def test_diagnostic_order_privacy(self):
        success = serial('DUSKDESK', p.STAGES)
        for seq in [p.PROBES[1:], p.PROBES[::-1], p.PROBES + p.PROBES,
                    ('USER_SESSION', 'SECRET_PATH'), ('SECRET_PATH',)]:
            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout), self.assertRaises(p.Failure) as error:
                p.markers(success + serial('DUSKPROBE', seq), NONCE, True)
            self.assertNotIn('SECRET_PATH', str(error.exception) + stdout.getvalue())
        self.assertEqual(p.markers(success + serial('DUSKPROBE', ['SECRET_PATH'], 'f'*32), NONCE, True), list(p.STAGES))

    def test_diagnostics_never_substitute_for_success(self):
        for i, name in enumerate(p.PROBES):
            diag = serial('DUSKPROBE', p.PROBES[:i])
            success = serial('DUSKDESK', p.STAGES[:9])
            rejected = serial('DUSKDESK', ['REJECT_' + name])
            with contextlib.redirect_stdout(io.StringIO()):
                with self.assertRaisesRegex(p.Failure, '^NOT_READY_' + name + '$'):
                    p.markers(success + diag + rejected, NONCE, True)
                with self.assertRaises(p.Failure):
                    p.markers(success + diag, NONCE, True)

    def test_success_has_unchanged_stdout(self):
        success = serial('DUSKDESK', p.STAGES) + serial('DUSKPROBE', p.PROBES)
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(p.markers(success, NONCE, True), list(p.STAGES))
        self.assertEqual(out.getvalue(), '')

    def test_reject_is_contextual(self):
        for i, stage in enumerate(p.STAGES):
            if stage != 'PLM_LOCAL_WAYLAND':
                with self.assertRaisesRegex(p.Failure, '^NO_' + stage + '$'):
                    p.markers(serial('DUSKDESK', p.STAGES[:i] + ('REJECT_KWIN',)), NONCE, True)

    def test_retries_prove_new_evidence(self):
        # Execute exactly the guest readiness logic with substitute I/O only.
        src = p.OBSERVE[p.OBSERVE.index('highest = 0'):p.OBSERVE.index('expiry = time.monotonic')]
        failure = None
        class Runtime:
            def __init__(self, kind='RUNTIME'):
                self.kind = kind
            def __truediv__(self, leaf):
                assert leaf == 'bus'
                return Runtime('SESSION_BUS')
            def lstat(self):
                if failure == self.kind:
                    raise PermissionError('PRIVATE')
                return types.SimpleNamespace(st_mode=stat.S_IFDIR if self.kind == 'RUNTIME' else stat.S_IFSOCK, st_uid=1000)

        def read(cmd, op, *args):
            if op == 'list-sessions':
                return '' if failure == 'USER_SESSION' else '2 1000 duskkiosk seat0'
            assert op == 'show-session'
            props = dict(User=1000, Name='duskkiosk', Type='wayland', Class='user',
                         Seat='seat0', Active='yes', Remote='no', State='active',
                         LockedHint='no',Service='plasmalogin-autologin')
            if failure == 'LOCAL_SEAT':
                props['LockedHint'] = 'yes'
            elif failure == 'PLM_SERVICE':
                props['Service'] = 'wrong'
            return '\n'.join(f'{k}={v}' for k,v in props.items())

        ns = dict(probes=p.PROBES, nonce=NONCE, runtime=Runtime(), stat=stat,
                  subprocess=p.subprocess, re=re, read=read, user='duskkiosk', u=types.SimpleNamespace(pw_uid=1000))
        exec(compile(src, '<observer>', 'exec'), ns)
        ns['live'] = lambda name, path, exe: failure != ('KWIN' if exe == 'kwin_wayland' else 'SHELL')
        ns['no_welcome'] = lambda: failure != 'WELCOME_ABSENT'
        ns['wayland'] = lambda: failure != 'WAYLAND_SOCKET'
        ns['has_output'] = lambda: failure != 'KWIN_OUTPUT'
        ns['shell_layout'] = lambda: failure != 'SHELL_LAYOUT'
        queries = {ns[k + '_QUERY']: k for k in ('DUSK_PANELS', 'DUSK_WALLPAPER', 'DUSK_THEME')}
        queries[ns['DUSK_DOCK_QUERY']] = 'DUSK_DOCK_IDENTITY'
        ns['dusk_query'] = lambda script: failure != queries[script]
        result = io.StringIO()
        with contextlib.redirect_stdout(result):
            for failure in p.PROBES[:-1]:
                for _ in range(2):
                    self.assertIsNone(ns['ready']())
                    self.assertEqual(ns['waiting'], failure)
            failure = None
            self.assertEqual(ns['ready'](), '2')
            failure = 'RUNTIME'
            self.assertIsNone(ns['ready']())
            self.assertEqual(ns['waiting'], failure)
            failure = None
            self.assertEqual(ns['ready'](), '2')
            self.assertEqual(ns['ready'](), '2')
            ns['reached']('REPEATED_SESSION')
        self.assertEqual(result.getvalue().splitlines(), serial('DUSKPROBE', p.PROBES).decode().splitlines())


    def startup(self, read):
        src = p.OBSERVE[p.OBSERVE.index('highest = 0'):p.OBSERVE.index('expiry = time.monotonic')]
        def absent(path):
            raise FileNotFoundError(path)
        ns = dict(probes=p.PROBES, nonce=NONCE, stat=stat, subprocess=p.subprocess, P=absent,
                  re=re, read=read, user='duskkiosk', u=types.SimpleNamespace(pw_uid=1000))
        exec(compile(src, '<observer>', 'exec'), ns)
        return ns

    def test_timeout_classifies_seat_without_unsafe_data(self):
        base = dict(User="1000", Name="duskkiosk", Type="wayland", Class="user", Seat="seat0",
                    Active="yes", Remote="no", State="active", LockedHint="no",
                    Service="plasmalogin-autologin")
        def read(cmd, op, *args):
            if op == "list-sessions":
                return "2 1000 duskkiosk seat0\n3 1000 duskkiosk -"
            vals = props if args[0]=="2" else dict(base, Class="manager", Type="unspecified", Seat="")
            return "\n".join(k+"="+v for k,v in vals.items())
        ns = self.startup(read)
        with contextlib.redirect_stdout(io.StringIO()) as text:
            for key in tuple(base)[:-1]:
                props = dict(base, **{key:"PRIVATE"})
                self.assertIsNone(ns['ready']())
                self.assertEqual(ns['timeout_reason'](), "LOCAL_SEAT_" + key.upper())
            props = dict(base, LockedHint="yes")
            self.assertIsNone(ns['ready']())
            self.assertEqual(ns['timeout_reason'](), "LOCAL_SEAT_LOCKED")
            del props["LockedHint"]
            self.assertIsNone(ns['ready']())
            self.assertEqual(ns['timeout_reason'](), "LOCAL_SEAT_MISSING")
            props = dict(base, Service="PRIVATE")
            self.assertIsNone(ns['ready']())
            self.assertEqual(ns['timeout_reason'](), "PLM_SERVICE")
        self.assertNotIn("PRIVATE",text.getvalue())

    def test_highest_probe_cannot_be_claimed_by_guest_text(self):
        head = serial("DUSKDESK", p.STAGES[:p.STAGES.index("PLM_LOCAL_WAYLAND")])
        for reason in p.SEAT_MISMATCHES:
            reject = serial("DUSKDESK", ("REJECT_LOCAL_SEAT_" + reason,))
            for i in range(len(p.PROBES)+1):
                obs = serial("DUSKPROBE", p.PROBES[:i])
                last = p.PROBES[i-1] if i else "NONE"
                expected = "^NOT_READY_LOCAL_SEAT_" + reason + "_AFTER_" + last + "$"
                with self.assertRaisesRegex(p.Failure, expected):
                    p.markers(head + obs + reject, NONCE, True)
            with self.assertRaisesRegex(p.Failure, "^INVALID_PROBES$"):
                p.markers(head + serial("DUSKPROBE", ["PRIVATE"]) + reject, NONCE, True)
            with self.assertRaisesRegex(p.Failure, "^NO_BEGIN$"):
                p.markers(reject, NONCE, True)
        for label in ("PRIVATE", "LOCKED_AFTER_SHELL", "LOCKED PRIVATE"):
            reject = serial("DUSKDESK", ("REJECT_LOCAL_SEAT_" + label,))
            with self.assertRaisesRegex(p.Failure, "^NO_PLM_LOCAL_WAYLAND$"):
                p.markers(head + reject, NONCE, True)

    def test_kwin_output(self):
        def read(*args):
            self.assertIn('--auto-start=no', args)
            self.assertEqual(args[-4:], ('org.kde.KWin','/KWin','org.kde.KWin','activeOutputName'))
            return reply
        ns = self.startup(read)
        for reply in ['s "Virtual-1"', 's "Virtual-2"']:
            self.assertTrue(ns['has_output']())
        for reply in ['', 's ""', 's "Placeholder-1"', 's "placeholder"', 's "PRIVATE PATH"',
                      's "Virtual-1" trailing', 'u 0', 's "Virtual-1"\\ns "UNKNOWN"']:
            self.assertFalse(ns['has_output']())

    def test_shell_layout_query(self):
        def read(*args):
            self.assertIn('--auto-start=no', args)
            self.assertEqual(args[-6:-1], ('org.kde.plasmashell','/PlasmaShell','org.kde.PlasmaShell',
                                          'evaluateScript','s'))
            self.assertEqual(args[-1], ns['LAYOUT_QUERY'])
            return reply
        ns = self.startup(read)
        for token in ['desktops()', 'screen === 0', 'org.kde.image', 'screenCount === 1',
                      'panelIds.length > 0']:
            self.assertIn(token, ns['LAYOUT_QUERY'])
        for reply in ['', 's ""', 's "WAIT"', 's "READY" trailing', 'u 1', 'b true',
                      's "READY PRIVATE"', 's "READY"\\ns "UNKNOWN"']:
            self.assertFalse(ns['shell_layout']())
        reply = 's "READY"'
        self.assertTrue(ns['shell_layout']())

    def test_dusk_probes_are_fixed_and_read_only(self):
        def read(*args):
            self.assertIn('--auto-start=no', args)
            self.assertEqual(args[-6:-1], ('org.kde.plasmashell','/PlasmaShell','org.kde.PlasmaShell',
                                          'evaluateScript','s'))
            self.assertEqual(args[-1], script)
            return reply
        ns = self.startup(read)
        self.assertIn('widgetById', ns['DUSK_PANELS_QUERY'])
        self.assertIn('readConfig("Image", "")', ns['DUSK_WALLPAPER_QUERY'])
        self.assertEqual(ns['DUSK_THEME_QUERY'],
                         'print(typeof theme === "string" && theme === "dusk-night" ? "READY" : "WAIT");')
        self.assertIn('readConfig("launchers", "")', ns['DUSK_DOCK_QUERY'])
        for key in ('DUSK_PANELS_QUERY', 'DUSK_WALLPAPER_QUERY', 'DUSK_THEME_QUERY', 'DUSK_DOCK_QUERY'):
            script = ns[key]
            for write in ('writeConfig(', 'remove(', 'addWidget(', 'new Panel('):
                self.assertNotIn(write, script)
            for reply in ['s "WAIT"', '', 's "READY" trailing', 'b true', 's "READY"\\ns "PRIVATE"']:
                self.assertFalse(ns['dusk_query'](script))
            reply = 's "READY"'
            self.assertTrue(ns['dusk_query'](script))

    def test_graphite_markers_require_stable_session_not_a_diagnostic(self):
        theme = "PLASMASHELL_THEME_DUSK_NIGHT"
        dock = "PLASMASHELL_DOCK_LAUNCHER_IDENTITY"
        self.assertEqual(p.STAGES[-4:], ("SESSION_STABLE", theme, dock, "DONE"))
        for key in (theme, dock):
            before, after = p.STAGES[:p.STAGES.index(key)], p.STAGES[p.STAGES.index(key)+1:]
            prefix = serial("DUSKDESK", before) + serial("DUSKPROBE", p.PROBES)
            for wrong in (b"", serial("DUSKDESK", [key], "a" * 32),
                          serial("DUSKDESK", [key + " PRIVATE"])):
                with self.assertRaisesRegex(p.Failure, "^NO_" + key + "$"):
                    p.markers(prefix + wrong + serial("DUSKDESK", after), NONCE, True)
            with self.assertRaises(p.Failure):
                p.markers(prefix + serial("DUSKDESK", (key,key) + after), NONCE, True)

    def test_theme_loss_during_stability_never_emits_theme_marker(self):
        # Exercise the actual observer poll loop with synthetic session results.
        tail = p.OBSERVE[p.OBSERVE.index('expiry = time.monotonic'):]
        for loss in (None, 2, 3, 4, 5):
            events = []
            samples = iter(None if i == loss else '2' for i in range(6))
            def check(ok, label):
                if not ok: raise p.Failure(label)
                events.append(label)
            ns = dict(time=types.SimpleNamespace(monotonic=lambda: 0, sleep=lambda n: None),
                      ready=lambda: next(samples), check=check, emit=events.append,
                      secure=lambda: True, reached=lambda s: None, nonce=NONCE,
                      can_graphical=lambda: "YES", drm_state=lambda: "ON")
            with contextlib.redirect_stdout(io.StringIO()):
                if loss is None:
                    exec(compile(tail, '<poll>', 'exec'), ns)
                    self.assertEqual(events, list(p.STAGES[p.STAGES.index("PLM_LOCAL_WAYLAND"):]))
                else:
                    with self.assertRaisesRegex(p.Failure, "^SESSION_STABLE$"):
                        exec(compile(tail, '<poll>', 'exec'), ns)
                    self.assertNotIn("PLASMASHELL_THEME_DUSK_NIGHT", events)
                    self.assertNotIn("PLASMASHELL_DOCK_LAUNCHER_IDENTITY", events)

    def test_type11_credentials_are_bounded(self):
        from unittest.mock import patch
        for accelerator in ("tcg", "kvm"):
            args = p.arguments(accelerator, NONCE)
            fields = [args[i+1] for i, arg in enumerate(args) if arg == "-smbios"]
            self.assertEqual(len(fields), 3)
            self.assertLessEqual(6 + sum(len(f)-len("type=11,value=")+1 for f in fields), 65535-8192)
        with patch.object(p, "OBSERVE", "x" * 40000):
            with self.assertRaisesRegex(p.Failure, "^FIRMWARE_SIZE$"):
                p.arguments("tcg", NONCE)

    def test_login_client_and_loss(self):
        def read(cmd, op, *args):
            if op == 'list-sessions':
                if mode == 'list-error': raise PermissionError('PRIVATE')
                if mode == 'empty': return ''
                return '2 1000 duskkiosk seat0'
            if op == 'show-session': raise p.subprocess.TimeoutExpired('PRIVATE', 1)
            raise AssertionError('unexpected unit lookup')
        ns = self.startup(read)
        with contextlib.redirect_stdout(io.StringIO()) as output:
            for mode,label in [('list-error','LOGINCTL_LIST'), ('show-error','LOGINCTL_SHOW'),
                               ('empty','USER_ROW_LOST')]:
                self.assertIsNone(ns['ready']())
                self.assertEqual(ns['timeout_reason'](), label)
        self.assertNotIn('PRIVATE', output.getvalue())

    def test_startup_states_are_bounded_and_fail_closed(self):
        cases = {'ACTIVE':'active','INACTIVE':'inactive','FAILED':'failed','MISSING':'not-found',
                 'MASKED':'masked','PENDING':'activating','UNKNOWN':'PRIVATE'}
        def read(cmd, op, *args):
            if op == 'list-sessions': return '1 999 unrelated seat0'
            if op == 'show-seat': return 'yes'
            self.assertEqual((cmd, op, *args[:-1]), ('/usr/bin/systemctl', '--system', '--no-pager',
                                                    'show', '--property=LoadState,ActiveState'))
            key = {'graphical.target': graphics, 'plasmalogin.service': plm}[args[-1]]
            load = cases[key] if key in ('MASKED','MISSING') else 'loaded'
            return 'LoadState=' + load + '\nActiveState=' + cases[key]
        for graphics in cases:
            for plm in cases:
                ns = self.startup(read)
                self.assertIsNone(ns['ready']())
                label = 'NO_SESSION_GRAPHICS_' + graphics + '_PLM_' + plm + '_CANGRAPHICAL_YES_NOLOGIN_NO_GREETER_UNSEEN'
                self.assertEqual(ns['timeout_reason'](), label)
                self.assertIn(label, p.STARTUP)
        ns = self.startup(lambda *args: (_ for _ in ()).throw(PermissionError('PRIVATE')))
        self.assertEqual(ns['timeout_reason'](), 'NO_SESSION_GRAPHICS_UNKNOWN_PLM_UNKNOWN_CANGRAPHICAL_UNKNOWN_NOLOGIN_NO_GREETER_UNSEEN')

    def test_seat_and_nologin_hints(self):
        def read(cmd, op, *args):
            if op == 'list-sessions': return '3 900 unrelated seat0 500 greeter tty1 no'
            if op == 'show-seat':
                self.assertEqual(args, ('seat0', '--no-pager', '--property=CanGraphical', '--value'))
                return seat
            return 'LoadState=loaded\nActiveState=active'
        def path(p):
            self.assertIn(p, ('/run/nologin', '/etc/nologin'))
            if p == present: return types.SimpleNamespace(stat=lambda: None)
            if present == 'UNKNOWN': raise PermissionError('PRIVATE')
            raise FileNotFoundError(p)
        ns = self.startup(read)
        ns['P'] = path
        for seat, cg in [('yes','YES'), ('no','NO'), ('PRIVATE','UNKNOWN')]:
            for present, block in [('/run/nologin','YES'), ('/etc/nologin','YES'),
                                   (None,'NO'), ('UNKNOWN','UNKNOWN')]:
                self.assertIsNone(ns['ready']())
                self.assertEqual(ns['timeout_reason'](), 'NO_SESSION_GRAPHICS_ACTIVE_PLM_ACTIVE_CANGRAPHICAL_' +
                                 cg + '_NOLOGIN_' + block + '_GREETER_SEEN')

    def test_startup_diagnostics_are_contextual(self):
        idx = p.STAGES.index('PLM_LOCAL_WAYLAND')
        for label in p.STARTUP:
            row = ('REJECT_' + label,)
            with self.assertRaisesRegex(p.Failure, '^NOT_READY_' + label + '$'):
                p.markers(serial('DUSKDESK', p.STAGES[:idx] + row), NONCE, True)
            with self.assertRaisesRegex(p.Failure, '^NO_BEGIN$'):
                p.markers(serial('DUSKDESK', row), NONCE, True)
        raw = p.STAGES[:idx] + ('REJECT_NO_SESSION_GRAPHICS_ACTIVE_PLM_PRIVATE',)
        with self.assertRaisesRegex(p.Failure, '^NO_PLM_LOCAL_WAYLAND$'):
            p.markers(serial('DUSKDESK', raw), NONCE, True)

    def test_fixed_display_states(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        src = p.OBSERVE[p.OBSERVE.index('def drm_state():'):p.OBSERVE.index('def nologin():')]
        with TemporaryDirectory() as root:
            ns = dict(P=lambda key: Path(root), re=re)
            exec(compile(src, '<drm>', 'exec'), ns)
            status = ns['drm_state']
            self.assertEqual(status(), 'NONE')
            port = Path(root, 'card3-Virtual-1')
            port.mkdir()
            self.assertEqual(status(), 'UNKNOWN')
            (port/'status').write_text('disconnected\n')
            self.assertEqual(status(), 'DISCONNECTED')
            (port/'status').write_text('connected\n')
            (port/'enabled').write_text('disabled\n')
            self.assertEqual(status(), 'DISABLED')
            (port/'enabled').write_text('enabled\n')
            self.assertEqual(status(), 'ENABLED')
            for power, result in [('On','ON'),('Off','OFF'),('Standby','OFF'),
                                  ('Suspend','OFF'),('PRIVATE','ENABLED')]:
                (port/'dpms').write_text(power + '\n')
                self.assertEqual(status(), result)
            Path(root, 'card3-Virtual-2').mkdir()
            self.assertEqual(status(), 'MULTIPLE')

    def test_display_labels_do_not_replace_proof(self):
        for seat in ('YES','NO','UNKNOWN'):
            for drm in ('NONE','MULTIPLE','DISCONNECTED','DISABLED','ENABLED','ON','OFF','UNKNOWN'):
                hint = serial('DUSKDISPLAY', (seat + ':' + drm,))
                self.assertEqual(p.blank_label(hint,NONCE),'BLANK_FRAME_SEAT_' + seat + '_DRM_' + drm)
                with self.assertRaisesRegex(p.Failure,'^NO_BEGIN$'):
                    p.markers(hint,NONCE,True)
                success = serial('DUSKDESK', p.STAGES) + hint
                with contextlib.redirect_stdout(io.StringIO()) as out:
                    self.assertEqual(p.markers(success, NONCE, True), list(p.STAGES))
                self.assertEqual(out.getvalue(), '')
        for bad in (b'',hint*2,serial('DUSKDISPLAY',['YES:PRIVATE']),
                    serial('DUSKDISPLAY',['YES:ON'],'d'*32)):
            self.assertEqual(p.blank_label(bad,NONCE), 'BLANK_FRAME')

if __name__ == '__main__':
    unittest.main()

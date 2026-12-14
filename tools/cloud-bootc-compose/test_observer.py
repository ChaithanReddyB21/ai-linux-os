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
        ns['wayland'] = lambda: failure != 'WAYLAND_SOCKET'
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

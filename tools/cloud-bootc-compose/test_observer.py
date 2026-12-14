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

if __name__ == '__main__':
    unittest.main()

"""Host-side QMP contract with a deterministic fake transport. No guest, no screenshot proof."""
import io
import json
from contextlib import redirect_stdout, redirect_stderr
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import plasma as p


NONCE = "b" * 32
HEAD = b"P6\n800 540\n255\n"
N = 800 * 540 * 3
BLANK = HEAD + b"\0" * N
A = HEAD + (bytes(range(256)) * (1 + N // 256))[:N]
B = HEAD + (bytes(reversed(range(256))) * (1 + N // 256))[:N]
PREFIX = "DUSKDESK:" + NONCE + ":"
READY = p.STAGES.index("FRAME_READY")
SENSITIVE = "UNTRUSTED_TEXT"


def wire(stages):
    return "".join(PREFIX + key + "\r\n" for key in stages).encode()


class Monitor:
    """Inject replies on stdin writes; serial and delayed QMP events advance on wait()."""
    def __init__(self, folder, frames, case):
        self.work = folder
        self.case = case
        self.frames = frames
        self.t = 0
        self.ready = 6
        self.stable = 186
        self.end = 194
        self.shots = []
        self.captures = []
        self.wire = []
        self.pending = []
        self.returncode = None
        self.stdin = self

    def popen(self, args, *, cwd, stdin, stdout, stderr):
        if cwd != self.work or stdin != subprocess.PIPE:
            raise AssertionError("unexpected monitor launch")
        if "virtio-vga,id=dusk-screen" not in args:
            raise AssertionError("display device must match the QMP selector")
        self.out = stdout
        self.err = stderr
        self.event({"QMP": {"capabilities": [], "version": {"qemu": {
                    "major": 10, "minor": 0, "micro": 13}, "package": ""}}})
        self.serial = self.work / "serial"
        self.serial.write_bytes(b"")
        self.advance(0)
        return self

    def event(self, row):
        self.out.write(json.dumps(row).encode() + b"\r\n")
        self.out.flush()

    def reply(self, row):
        self.event(row)

    def write(self, data):
        for line in data.splitlines():
            if not line.strip():
                continue
            cmd = json.loads(line)
            cid = cmd["id"]
            self.wire.append(cid)
            ack = {"return": {}, "id": cid}
            if cmd["execute"] == "cont":
                self.event({"event": "RESUME"})
            if cmd["execute"] != "screendump":
                if self.case == 'dup_control' and cid == 'cont':
                    self.reply(ack)
                if self.case != 'no_control' or cid != 'cont':
                    self.reply(ack)
                continue
            self.shots.append(self.t)
            i = len(self.shots) - 1
            self.captures.append(cmd["arguments"])
            path = self.work / cmd["arguments"]["filename"]
            if path.parent != self.work or path.exists():
                raise AssertionError("capture escaped work folder or reused a file")
            if i >= 4:
                raise AssertionError("unbounded requests")
            if self.case != 'missing' or i != 0:
                path.write_bytes(self.frames[i])
                path.chmod(0o600)
            if i == 0:
                if self.case == "mode":
                    path.chmod(0o644)
                if self.case == "link":
                    (self.work / "also").hardlink_to(path)
                if self.case == "symlink":
                    target = path.rename(self.work / "target")
                    path.symlink_to(target)
                if self.case == "corrupt":
                    self.event({"event": "BLOCK_IMAGE_CORRUPTED", "data": {"message": SENSITIVE}})
                if self.case == "error":
                    self.event({"error": {"class": "GenericError", "desc": SENSITIVE}, "id": cid})
                if self.case == "stderr":
                    self.err.write(SENSITIVE.encode())
                    self.err.flush()
                if self.case == "missing_ack":
                    continue
                if self.case == "duplicate":
                    self.reply(ack)
                if self.case == "unknown_ack":
                    self.reply({"id": "bogus", "return": {}})
                if self.case == "wrong_ack":
                    ack["id"] = "screendump-99"
                if self.case == "wrong_value":
                    ack["return"] = {"other": SENSITIVE}
                if self.case == "null_return":
                    ack["return"] = None
                if self.case == "delay":
                    self.pending.append((self.t + 8, ack))
                    continue
                if self.case == "ack_after_exit":
                    self.pending.append((float("inf"), ack))
                    continue
            if i == 3 and self.case == "ack_after_stable":
                self.pending.append((self.stable + 2, ack))
                continue
            self.reply(ack)
        return len(data)

    def advance(self, dt):
        self.t += dt
        for due, ack in self.pending[:]:
            if due <= self.t:
                self.reply(ack)
                self.pending.remove((due, ack))
        # Noisy serial, then a split FRAME_READY line, then complete readiness.
        raw = b"firmware: " + wire(["FRAME_READY"]) + wire(["FRAME_READY"]).replace(
            NONCE.encode(), b"a"*32)
        if self.t >= 2:
            raw += wire(p.STAGES[:READY])
            if self.case != "never":
                raw += wire(["FRAME_READY"])[:-2]
                if self.t >= self.ready:
                    raw += b"\r\n"
        if self.t >= self.stable and self.case not in ("never", "lost"):
            raw += wire(p.STAGES[READY+1:])
        if self.case == "oversized":
            raw += b"x" * 65536
        self.serial.write_bytes(raw)
        if self.t >= self.end and self.returncode is None:
            self.event({"event":"SHUTDOWN","data":{"guest":True, "reason":"guest-shutdown"}})
            for _, ack in self.pending:
                self.reply(ack)
            self.pending.clear()
            self.returncode = 0

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        if self.poll() is None:
            self.advance(timeout or 1)
        if self.poll() is None:
            raise subprocess.TimeoutExpired("QMP", timeout)
        return self.returncode

    def flush(self):
        pass

    def close(self):
        pass

    def terminate(self):
        self.returncode = -15

    kill = terminate


class QMPContract(unittest.TestCase):
    def execute(self, frames=(A, A, A, B), case="normal"):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            monitor = self.monitor = Monitor(work, frames, case)
            self.out, self.err = io.StringIO(), io.StringIO()
            with (patch.object(p.subprocess, "Popen", monitor.popen),
                  patch.object(p.time, "monotonic", lambda: monitor.t),
                  patch.object(p.time, "sleep", monitor.advance),
                  redirect_stdout(self.out), redirect_stderr(self.err)):
                frame = p.run_guest(work, NONCE)
                p.frame_check(frame)
                return frame

    def rejected(self, case="normal", frames=(A, A, A, B)):
        with self.assertRaises(p.Failure) as failure:
            self.execute(frames, case)
        self.assertNotIn(SENSITIVE, str(failure.exception) + self.out.getvalue()+self.err.getvalue())
        return str(failure.exception)

    def test_four_distinct_ids_only_after_complete_readiness(self):
        frame = self.execute()
        self.assertTrue(frame == B)
        self.assertEqual(self.monitor.wire,
                         ["qmp_capabilities", "cont", "screendump-1", "screendump-2", "screendump-3", "screendump-4"])
        self.assertEqual(self.monitor.captures, [dict(filename=f'desktop-{i}.ppm', device='dusk-screen', head=0)
                                              for i in range(1,5)])
        for t, offset in zip(self.monitor.shots, (0, 45, 95, 145), strict=True):
            self.assertGreaterEqual(t, self.monitor.ready + offset)
            self.assertLessEqual(t, self.monitor.ready + offset + 5)
            self.assertLess(t, self.monitor.stable)

    def test_delayed_ack_in_window(self):
        self.assertTrue(self.execute(case="delay") == B)

    def test_latest_eligible_and_all_blank(self):
        for frames, expected in [((BLANK, BLANK, BLANK, A), A), ((BLANK, A, A, B), B),
                                 ((A, BLANK, BLANK, BLANK), A), ((A, B, BLANK, BLANK), B)]:
            self.assertTrue(self.execute(frames) == expected)
        self.assertEqual(self.rejected(frames=(BLANK,) * 4), "BLANK_FRAME")

    def test_absent_readiness_never_triggers_capture(self):
        self.rejected("never")
        self.assertFalse(self.monitor.shots)

    def test_invalid_session_or_oversized_serial(self):
        for case in ("oversized", "lost"):
            with self.subTest(case=case):
                self.rejected(case)

    def test_invalid_qmp_cannot_be_rescued_by_a_valid_later_image(self):
        for case in ("duplicate", "unknown_ack", "missing_ack", "wrong_ack", "wrong_value",
                     "null_return", "dup_control", "no_control", "error", "corrupt", "stderr",
                     "ack_after_exit", "ack_after_stable"):
            with self.subTest(case=case):
                self.rejected(case)

    def test_every_capture_must_be_private_and_regular(self):
        for case in ("mode", "link", "symlink", "missing"):
            with self.subTest(case=case):
                self.rejected(case)

    def test_colourful_window_on_empty_background_is_not_a_desktop(self):
        window = bytearray(BLANK)
        for y in range(120, 420):
            i = len(HEAD) + 3*(800*y + 180)
            window[i:i+3*440] = A[i:i+3*440]
        centred = bytes(window)
        self.assertEqual(p.frame_check(centred)[:2], (800, 540))
        self.assertEqual(self.rejected(frames=(centred,) * 4), "FLAT_SURROUND")
        self.assertEqual(self.rejected(frames=(BLANK, centred, BLANK, BLANK)), "FLAT_SURROUND")
        self.assertTrue(self.execute((BLANK, centred, A, centred)) == A)
        self.assertTrue(self.execute((centred, B, A, B)) == B)

    def test_a_single_detailed_strip_is_not_enough(self):
        frame = bytearray(BLANK)
        # Small patches on opposite sides of the screen.
        for x in (20, 740):
            for y in range(100, 124):
                i = len(HEAD) + 3*(800*y + x)
                frame[i:i+3*40] = A[i:i+3*40]
            self.assertEqual(p.peripheral_detail(bytes(frame), 800, 540), x == 740)

    def test_invalid_frame_is_never_retryable(self):
        for invalid in (A[:-1], A + b"x", b"P3\n800 540\n255\n" + A[len(HEAD):],
                        b"P6\n640 480\n255\n" + b"z" * (640 * 480 * 3)):
            for i in range(4):
                frames = [A, B, B, B]
                frames[i] = invalid
                with self.subTest(index=i, length=len(invalid)):
                    self.rejected(frames=frames)


if __name__ == "__main__":
    unittest.main()

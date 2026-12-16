"""Offline QMP + UART fixture tests; QEMU and real guest media not required."""
import base64
import json
import unittest

import boot
import dusk_boot_console as probe


STAGE = "FIRST_DEADLINE_RESUMED_SERIAL_DATA"
K = b"[    0.000000] Linux version 7.1.4-200.fc45.x86_64 (mock@builder) #1 SMP\n"
I = b"[    2.800000] systemd[1]: Running in initrd.\r\n"
S = b"[    9.001000] systemd[1]: Switching root.\n"
P = b"systemd[1]: dusk-check.service: Failed with result 'exit-code'.\n"


def response(data):
    return json.dumps({"id": probe.REQUEST, "return": base64.b64encode(data).decode("ascii")}
                      ).encode() + b"\n"


class BootConsole(unittest.TestCase):
    def test_explicit_enabled_first_uart_only(self):
        # Compare with the exact existing QEMU launch shape in both phases.
        for accel in ("tcg", "kvm"):
            for phase in (1, 2):
                stock = boot.vm_args(accel, "a" * 32, phase)
                self.assertEqual(probe.enabled_args(stock), stock)
                self.assertEqual(probe.enabled_args(stock, enabled="yes"), stock)
                changed = probe.enabled_args(stock, enabled=True)
                i = stock.index("-serial")
                self.assertEqual(changed, stock[:i] + ["-chardev",
                    "ringbuf,id=dusk_boot_console,size=65536", "-serial",
                    "chardev:dusk_boot_console"] + stock[i + 2:])
                self.assertEqual(stock[i + 1:i + 4], ["null", "-serial", "file:serial"])
        for bad in (["-serial"], ["-serial", "file:serial", "-serial", "null"],
                    ["-serial", "null", "-serial", "file:serial", "-chardev",
                     "ringbuf,id=dusk_boot_console,size=65536"],
                    ["-serial", "null", "-serial", "file:private"]):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                probe.enabled_args(bad, enabled=True)

    def test_stop_state_always_trumps_supplemental_observer(self):
        for stage in (None, {}, "PASS PRIVATE_ROUTINE_TWO_COLD_BOOTS",
                      "FIRST_RECEIPT", "FIRST_DEADLINE_STOPPED", "SECOND_DEADLINE",
                      "FIRST_DEADLINE_MONITOR_ERROR", "FIRST_DEADLINE_DISK_EVENT",
                      "FIRST_DEADLINE_EARLY_PYTHON_ENTRY"):
            self.assertIsNone(probe.failure_request(stage, enabled=True))
            self.assertIsNone(probe.failure_milestone(stage, response(K + I + S + P),
                                                      enabled=True))
        self.assertIsNone(probe.failure_milestone(STAGE, response(K)))
        self.assertEqual(probe.failure_request(STAGE, enabled=True), {
            "execute": "ringbuf-read", "arguments": {
                "device": "dusk_boot_console", "size": 65536, "format": "base64"},
            "id": "dusk-uart0"})

    def check(self, data, expected, stage=STAGE):
        self.assertEqual(probe.failure_milestone(stage, response(data),
                                                enabled=True), expected)

    def test_meaningful_progress_is_specific_not_a_pass(self):
        for stage in probe.RESUMED_FAILURES:
            for i, witness in enumerate((K, K + I, K + I + S, K + I + S + P)):
                self.check(witness, probe.EVIDENCE[i], stage)
        self.check(b"firmware text\n" + K + I, "INITRD_CONSOLE")
        self.check(K + I + S + b"unrelated text with PRIVATE identifier\n"
                   + P, "PROBE_UNIT_FAILURE_REPORTED")

    def test_silence_or_non_marker_not_firmware_failure(self):
        for bad in (b"", b"OVMF Boot0001\n", b"kernel panic somewhere\n", I, S, P,
                    b"prefix " + K, K[:-1], K.replace(b"\n", b"\r"),
                    K.replace(b"\n", b"\r\r\n"), K.replace(b" Linux", b"\x1b[31mLinux")):
            self.check(bad, None)

    def test_torn_spoofed_reordered_and_duplicate_rows(self):
        cases = (
            (K + S + I, "INITRD_CONSOLE"),
            (K + P + I, "INITRD_CONSOLE"),
            (K + I[:-1] + b"\x00\n", "KERNEL_CONSOLE"),
            (K + I[:-2] + b"\r\r\n", "KERNEL_CONSOLE"),
            (K + I.replace(b"initrd.", b"initrd. private"), "KERNEL_CONSOLE"),
            (K + I + S + P.replace(b"dusk-check", b"other-service"), "SWITCH_ROOT_REQUESTED"),
            (K + I + S + P[:-1], "SWITCH_ROOT_REQUESTED"),
        )
        for payload, expected in cases:
            with self.subTest(expected=expected, length=len(payload)):
                self.check(payload, expected)
        for duplicate in (K + K, K + I + I, K + I + S + S, K + I + S + K):
            self.check(duplicate, None)

    def test_ring_wrap_cannot_turn_suffix_into_a_record(self):
        self.check(K.ljust(probe.SIZE, b"\n"), None)
        self.check((b"\n" + K).ljust(probe.SIZE, b"\n"), "KERNEL_CONSOLE")
        self.check((b"\n" + K).ljust(probe.SIZE + 1, b"\n"), None)

    def test_only_complete_exact_bounded_correlated_qmp_reply(self):
        sample = response(K)
        self.assertIsNone(probe.failure_milestone(STAGE, sample[:-1], enabled=True))
        for bad in (
            sample.replace(b"dusk-uart0", b"another-id"), sample + sample,
            sample.replace(b'"return"', b'"return": "", "return"'),
            sample.replace(b'"return"', b'"return": "", "event"'),
            b'{"error": {"desc": "private"}, "id": "dusk-uart0"}\n',
            b'{"id": "dusk-uart0", "return": "Yf=="}\n',
            b'{"id": "dusk-uart0", "return": "YQ==="}\n',
            b'{"id": "dusk-uart0", "return": "YQ==\r"}\n',
            b'{"id": "dusk-uart0", "return": 1}\n',
            b"\xff\n", b"[" * 3000 + b"\n",
            b" " * probe.REPLY_LIMIT + sample,
        ):
            with self.subTest(length=len(bad)):
                self.assertIsNone(probe.failure_milestone(STAGE, bad, enabled=True))
        self.assertEqual(probe.failure_milestone(STAGE, sample[:-1] + b"\r\n",
                                                enabled=True), "KERNEL_CONSOLE")


if __name__ == "__main__":
    unittest.main()

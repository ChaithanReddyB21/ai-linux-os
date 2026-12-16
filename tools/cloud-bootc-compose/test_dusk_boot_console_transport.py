import dusk_boot_console as probe
import dusk_boot_console_transport as transport

import base64
import json
import os
import socket
from threading import Thread
import time
import unittest

STAGE = "FIRST_DEADLINE_RESUMED_SERIAL_DATA"
QMP = b'{"QMP":{"version":{"qemu":{"major":10,"minor":0,"micro":13},"package":""},"capabilities":["oob"]}}\r\n'
VALID = b"[    0.000000] Linux version 7.1.4-200.fc45.x86_64 (test@builder) #1 SMP\n"
ACK = json.dumps({"id": transport.CAPABILITY_ID, "return": {}}).encode() + b"\r\n"
ARGS = ["qemu-system-x86_64","-serial","null","-serial","file:serial","-qmp","stdio","-nic","none"]


def answer(value):
    return json.dumps({"id": probe.REQUEST, "return": base64.b64encode(value).decode("ascii")}).encode()+b"\r\n"


class MonitorTests(unittest.TestCase):
    def check_peer(self, greeting=QMP, ack=ACK, response=answer(VALID), expect=None, count=2,
                   open_time=.0, fragmented=False, budget=.20):
        prior = transport.BUDGET
        transport.BUDGET = budget
        observed = []
        self.addCleanup(setattr,transport,"BUDGET",prior)
        def waiting(ch):
            try:
                with ch, ch.makefile("rb") as incoming:
                    ch.settimeout(1)
                    if greeting:
                        ch.sendall(greeting)
                    elif open_time:
                        time.sleep(open_time)
                        return
                    for reply in (ack,response):
                        command = incoming.readline()
                        if not command:
                            return
                        observed.append(json.loads(command))
                        if reply:
                            if fragmented:
                                for i in range(0,len(reply),7):
                                    ch.sendall(reply[i:i+7])
                            else:
                                ch.sendall(reply)
                    if open_time:
                        time.sleep(open_time)
            except (BrokenPipeError, ConnectionResetError, TimeoutError):
                pass
        with transport.ConsoleMonitor(parser=probe) as monitor:
            argv = monitor.augment_args(ARGS)
            fd, = monitor.pass_fds
            self.assertFalse(os.get_inheritable(fd))
            self.assertEqual(argv[:-4],probe.enabled_args(ARGS,enabled=True))
            self.assertEqual(argv[-4:],["-chardev",f"socket,id={transport.CHANNEL},fd={fd}","-mon",
                                        f"chardev={transport.CHANNEL},mode=control"])
            peer = socket.socket(fileno=os.dup(fd))
            agent=Thread(target=waiting,args=(peer,))
            agent.start()
            monitor.parent_after_launch()
            with self.assertRaises(OSError):
                os.fstat(fd)
            self.assertIsNone(monitor.read_failed_console("FIRST_DEADLINE_STOPPED"))
            started=time.monotonic()
            self.assertEqual(monitor.read_failed_console(STAGE),expect)
            self.assertLess(time.monotonic()-started,budget+.1)
            self.assertIsNone(monitor.read_failed_console(STAGE))
            self.assertEqual(monitor._buffer,bytearray())
            self.assertIsNotNone(monitor._parent)
            parentfd=monitor._parent.fileno()
        self.assertIsNone(monitor._parent)
        with self.assertRaises(OSError):
            os.fstat(parentfd)
        agent.join(1)
        self.assertFalse(agent.is_alive())
        self.assertEqual(observed, [
            {"execute":"qmp_capabilities","id":transport.CAPABILITY_ID},
            probe.failure_request(STAGE,enabled=True)][:count])

    def test_authentic_split_success_and_fail_closed(self):
        self.check_peer(expect="KERNEL_CONSOLE",fragmented=True)
        self.check_peer(response=answer(VALID)+answer(VALID))
        self.check_peer(response=answer(VALID)+b"x")
        self.check_peer(response=answer(VALID)[:-2])
        self.check_peer(response=b'{"id":"dusk-uart0","id":"dusk-uart0","return":""}\n')
        self.check_peer(response=answer(b""))
        self.check_peer(response=b" "*probe.REPLY_LIMIT+answer(VALID))
        self.check_peer(response=answer(VALID).replace(b"dusk-uart0",b"bogus"))

    def test_incomplete_no_data_deadline_and_malformed_handshake(self):
        self.check_peer(greeting=b"",count=0,open_time=.07,budget=.02)
        self.check_peer(greeting=QMP[:-1],count=0,open_time=0)
        self.check_peer(greeting=b'{"QMP":{}}\n',count=0)
        self.check_peer(greeting=QMP+QMP,count=0)
        self.check_peer(ack=ACK.replace(b'dusk-uart0-capabilities',b'other'),count=1)
        self.check_peer(ack=ACK+ACK,count=1)
        self.check_peer(response=answer(VALID)[:-1],open_time=.07,budget=.02)
        self.check_peer(response=b"",open_time=.07,budget=.02)

    def test_context_closes_both_when_unlaunched_or_arguments_bad(self):
        with transport.ConsoleMonitor(parser=probe) as monitor:
            with self.assertRaises(ValueError):
                monitor.augment_args(ARGS+["-qmp","stdio"])
            monitor.augment_args(ARGS)
            fd, = monitor.pass_fds
            recvfd=monitor._parent.fileno()
            self.assertIsNone(monitor.read_failed_console(STAGE))
        for n in (fd,recvfd):
            with self.assertRaises(OSError):
                os.fstat(n)


if __name__ == "__main__":
    unittest.main()

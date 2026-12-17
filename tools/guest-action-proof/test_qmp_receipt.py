import json
import unittest

from qmp_receipt import Receipts, Refused

HELLO={"QMP":{"version":{"qemu":{"major":9,"minor":2,"micro":1},"package":""},"capabilities":["oob"]}}
STAMP={"seconds":1,"microseconds":2}
R="a"*32
G="b"*32
CAPS=f"dusk-ui-open-{R}",f"dusk-fixture-{G}-1",f"dusk-fixture-{G}-2","dusk-tab-once",f"dusk-ui-after-{R}"


def line(obj):
    return json.dumps(obj).encode()+b"\r\n"


def start():
    q=Receipts()
    q.feed(line(HELLO))
    q.expect("qmp_capabilities")
    q.feed(line({"id":"qmp_capabilities","return":{}}))
    q.expect("cont")
    q.feed(line({"event":"RESUME","timestamp":STAMP})+line({"id":"cont","return":{}}))
    return q


class PrivateQmp(unittest.TestCase):
    def test_exact_full_order_chunking_and_shutdown(self):
        q=start()
        for i in CAPS:
            q.expect(i)
            raw=line({"id":i,"return":{}})
            self.assertEqual(q.feed(raw[:7]),())
            self.assertEqual(q.feed(raw[7:]),(("ack",i),))
        self.assertFalse(q.complete())
        q.feed(line({"event":"SHUTDOWN","timestamp":STAMP,"data":{"guest":True,"reason":"guest-shutdown"}}))
        self.assertTrue(q.complete())

    def test_wrong_ack_error_duplicate_nested_private_data_fail_closed(self):
        for raw in (b'{"id":"wrong","return":{}}\n', b'{"id":"wrong","error":{"desc":"opaque"}}\n',
                    b'{"id":"one","id":"two","return":{}}\n',
                    b'{"return":{"secret":"1","secret":"2"},"id":"one"}\n', b'{"return":NaN,"id":"one"}\n'):
            q=start()
            q.expect(CAPS[0])
            with self.assertRaisesRegex(Refused,"^BLOCKED PRIVATE_TAB_QMP$"):
                q.feed(raw)
            self.assertFalse(q.complete())
            with self.assertRaises(Refused):
                q.feed(line({"id":CAPS[0],"return":{}}))

    def test_cross_gate_wrong_post_nonce_or_repeated_tab_refused(self):
        for index,bad in ((2,f"dusk-fixture-{R}-2"),(4,f"dusk-ui-after-{G}"),(4,"dusk-tab-once")):
            q=start()
            for name in CAPS[:index]:
                q.expect(name)
                q.feed(line({"id":name,"return":{}}))
            with self.assertRaises(Refused):
                q.expect(bad)

    def test_bounds_and_out_of_phase_events(self):
        for b in (b"x"*8193,b"\n",line({"event":"SHUTDOWN","timestamp":STAMP,
                    "data":{"guest":True,"reason":"guest-shutdown"}}),line({"event":"STOP","timestamp":STAMP})):
            q=start()
            with self.assertRaises(Refused):
                q.feed(b)
        q=Receipts()
        self.assertEqual(q.feed(b"{"*8192),())
        with self.assertRaises(Refused):
            q.feed(b"x")

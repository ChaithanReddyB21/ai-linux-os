"""Offline fixture tests only; no Wayland compositor runs."""
import array, importlib.util, os, socket, struct, unittest
from pathlib import Path
spec=importlib.util.spec_from_file_location("tab_ui",Path(__file__).with_name("dusk_tab_ui.py"))
u=importlib.util.module_from_spec(spec)
spec.loader.exec_module(u)
NONCE="c"*32

class Fake:
    def __init__(self):
        self.sent=[]
        self.contents=[]
    def send(self, obj, op, *vals, data=b"", fd=None):
        self.sent.append((obj,op,vals,data))
        if fd is not None:
            self.contents.append(os.pread(fd,vals[1],0))

def move(ui,obj,op,*args):
    ui.event(obj,op,u.ints(*args))

class Fixture(unittest.TestCase):
    def setUp(self):
        self.wire=Fake()
        self.labels=[]
        self.ui=u.UI(self.wire,NONCE, lambda label, *, flush:self.labels.append(label))
    def boot(self):
        x=self.ui
        x.begin()
        for i,name in enumerate(x.IDS,37):
            x.event(x.REG,0,u.ints(i)+u.wstring(name)+u.ints(17))
        move(x,x.SYNC,0,0)
        move(x,x.SHM,0,1)
        move(x,x.SEAT,0,3)
        move(x,x.TOP,0,0,0,0)
        move(x,x.XDG_SURFACE,0,19)
    def ready(self):
        self.boot()
        x=self.ui
        move(x,x.FIRST_FRAME,0,99)
        self.assertFalse(self.labels)
        move(x,x.KEYBOARD,1,21,x.SURFACE,0)
        self.assertFalse(self.labels)
        move(x,x.KEYBOARD,4,22,0,0,16,0)
        self.assertEqual(self.labels,[f"DUSK-AGENT-UI:{NONCE}:READY"])
    def test_focus_enter_requires_fresh_modifiers(self):
        self.boot()
        x=self.ui
        move(x,x.FIRST_FRAME,0,99)
        move(x,x.KEYBOARD,4,20,0,0,16,0)
        self.assertFalse(self.labels)
        move(x,x.KEYBOARD,1,21,x.SURFACE,0)
        self.assertFalse(self.labels)
        move(x,x.KEYBOARD,4,22,1,0,16,0)
        self.assertFalse(self.labels)
        move(x,x.KEYBOARD,4,23,0,0,16,0)
        self.assertEqual(self.labels,[f"DUSK-AGENT-UI:{NONCE}:READY"])

    def test_replay(self):
        self.ready()
        x=self.ui
        self.assertEqual(self.wire.contents,[u.draw(0)+u.draw(1)])
        self.assertEqual(self.wire.sent[:2],[(1,1,(2,),b""),(1,0,(3,),b"")])
        move(x,x.KEYBOARD,3,23,1,u.TAB,1)
        move(x,x.KEYBOARD,3,24,2,u.TAB,0)
        self.assertEqual(len(self.labels),1)
        self.assertEqual(self.wire.sent[-4:],[
            (x.SURFACE,1,(x.BUF1,0,0),b""),(x.SURFACE,2,(0,0,u.WIDTH,u.HEIGHT),b""),
            (x.SURFACE,3,(x.NEXT_FRAME,),b""),(x.SURFACE,6,(),b"")])
        move(x,x.NEXT_FRAME,0,111)
        self.assertEqual(self.labels,[f"DUSK-AGENT-UI:{NONCE}:READY",f"DUSK-AGENT-UI:{NONCE}:TABBED"])
        self.assertTrue(x.finished)
        with self.assertRaises(u.Reject):move(x,x.NEXT_FRAME,0,111)
    def test_host_witness_anchors(self):
        def p(data,x,y):
            return struct.unpack_from("=I",data,4*(y*u.WIDTH+x))[0]&0xFFFFFF
        a,b=u.draw(0),u.draw(1)
        self.assertEqual(p(a,23,15),0xFFBB61)
        self.assertEqual((p(a,90,44),p(b,90,44)),(0x56E3BA,0xCEDAEE))
        self.assertEqual((p(a,269,44),p(b,269,44)),(0xCEDAEE,0x56E3BA))
        self.assertEqual((p(a,90,53),p(a,4,4),p(a,0,0)),(0x29374F,0x142238,0xF2F3FA))
    def test_wrong_input(self):
        for key,action in [(29,1),(u.TAB,0),(u.TAB,2)]:
            with self.subTest(key=key,action=action):
                self.setUp()
                self.ready()
                with self.assertRaises(u.Reject):move(self.ui,11,3,31,1,key,action)
                self.assertEqual(len(self.labels),1)
    def test_duplicate_press(self):
        self.ready()
        move(self.ui,11,3,31,1,u.TAB,1)
        with self.assertRaises(u.Reject):move(self.ui,11,3,32,2,u.TAB,1)
    def test_modifier_focus_and_capability(self):
        for obj,op,data in ((11,4,(25,1,0,0,0)),(11,2,(26,8)),(6,0,(1,))):
            self.setUp(); self.ready()
            with self.assertRaises(u.Reject):move(self.ui,obj,op,*data)
    def test_pre_ready_keys_and_spurious_frames(self):
        self.boot()
        for obj,op,data in ((11,3,(0,0,u.TAB,1)),(16,0,(42,)),(8,1,())):
            with self.assertRaises(u.Reject):move(self.ui,obj,op,*data)
        self.assertEqual([],self.labels)
    def test_protocol_fault_resize_and_close(self):
        self.boot()
        for obj,op,data in ((1,0,(19,37)),(10,0,(361,128,0)),(10,1,()),(99,0,())):
            with self.assertRaises(u.Reject):move(self.ui,obj,op,*data)
    def test_message_fragment_and_discard_fd(self):
        a,b=socket.socketpair()
        with a,b:
            msg=u.packet(11,0,u.ints(1,100))
            fd=os.memfd_create("test-unread-attachment",os.MFD_CLOEXEC)
            try:
                b.sendall(msg[:4])
                b.sendmsg([msg[4:]],[(socket.SOL_SOCKET,socket.SCM_RIGHTS,array.array("i",[fd]))])
                before=set(os.listdir("/proc/self/fd"))
                self.assertEqual(u.Wire(a).read(u.time.monotonic()+1),(11,0,u.ints(1,100)))
                self.assertEqual(before,set(os.listdir("/proc/self/fd")))
            finally:
                os.close(fd)

class HostRefusal(unittest.TestCase):
    def test_refuses_default_run_before_connecting(self):
        from unittest.mock import patch
        import dusk_tab_ui as ui
        with patch.object(ui, "connect") as attempt:
            with self.assertRaises(ui.Reject):
                ui.main(["a" * 32])
            with self.assertRaises(ui.Reject), patch.object(ui, "check_guest_ready", side_effect=ui.Reject):
                ui.main(["--test-only", "a" * 32])
            attempt.assert_not_called()


if __name__=="__main__":
    unittest.main()


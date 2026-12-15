"""Guest marker tests using only temp dirs, fake loginctl, and an AF_UNIX socket fixture."""
import importlib.util
import os, stat, sys, tempfile, types, unittest
from pathlib import Path
from unittest.mock import patch
p=Path(__file__).with_name("guest_tab_seat.py")
spec=importlib.util.spec_from_file_location("guest_tab_seat",p)
g=importlib.util.module_from_spec(spec)
sys.modules[spec.name]=g
spec.loader.exec_module(g)
N="d"*32; B="1bf0610e-40f1-4c6d-a039-4496260ad538"

class Seat(unittest.TestCase):
    def setUp(self):
        self.uid=os.getuid()
        self.__tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.__tmp.cleanup)
        self.root=Path(self.__tmp.name).resolve()
        self.rt=self.root/str(self.uid)
        self.rt.mkdir(mode=0o700)
        (self.rt/"wayland-7").write_bytes(b"mock")
        self.socket_inodes={"wayland-7": 123456}
        real=Path.lstat
        def lstat(path):
            info=real(path)
            if path.parent==self.rt and path.name in self.socket_inodes and not stat.S_ISLNK(info.st_mode):
                return types.SimpleNamespace(st_mode=stat.S_IFSOCK|0o700,st_uid=info.st_uid,
                    st_dev=info.st_dev,st_ino=self.socket_inodes[path.name])
            return info
        self.enterContext(patch.object(Path,"lstat",lstat))
        self.settings={"User":str(self.uid),"Name":"duskkiosk","Type":"wayland","Class":"user",
                       "Seat":"seat0","Active":"yes","Remote":"no","State":"active",
                       "LockedHint":"no","Service":"plasmalogin-autologin","Leader":"87"}
    def runfake(self, first,*args):
        self.assertEqual(first,"/usr/bin/loginctl")
        if args[0]=="list-sessions":
            return getattr(self,"sessions",f"c1 {self.uid} duskkiosk seat0 tty1\n")
        self.assertEqual(args[0],"show-session")
        return "\n".join(k+"="+v for k,v in self.settings.items())
    def active(self):
        return g.active_peer(self.uid,self.runfake,self.root)
    def test_named_wayland_and_exact_readers(self):
        q=self.active()
        s=(self.rt/"wayland-7").lstat()
        self.assertEqual(q,g.Peer(self.uid,"c1",87,s.st_dev,s.st_ino,"wayland-7"))
        self.assertEqual(q.marker(N,B),
            f"DUSK_AGENT_SEAT_V1:{N}:{B}:{self.uid}:c1:87:{s.st_dev}:{s.st_ino}:wayland-7\n".encode())
        self.assertEqual(g.legacy(N,B,self.uid),f"DUSK_AGENT_GUEST_V1:{N}:{B}:{self.uid}\n".encode())
    def test_foreign_or_inactive_session(self):
        for k,v in [("Remote","yes"),("Type","x11"),("LockedHint","yes"),("State","closing"),
                    ("Name","someone-else"),("Service","plasmalogin")]:
            with self.subTest(k=k),patch.dict(self.settings,{k:v}):
                self.assertIsNone(self.active())
    def test_multiple_seats_or_wayland_sockets(self):
        self.sessions=f"c1 {self.uid} duskkiosk seats tty1\nc2 {self.uid} duskkiosk seat0 tty1\n"
        with self.assertRaisesRegex(g.Blocked,"MULTIPLE_LOCAL_SEATS"):self.active()
        del self.sessions
        (self.rt/"wayland-8").write_bytes(b"mock")
        self.socket_inodes["wayland-8"]=234567
        with self.assertRaisesRegex(g.Blocked,"MULTIPLE_WAYLAND_SOCKETS"):self.active()
    def test_replaced_socket_detectable_and_symlink_refused(self):
        p=self.rt/"wayland-7"
        before=self.active()
        p.unlink()
        p.write_bytes(b"new stub")
        self.socket_inodes["wayland-7"]+=1
        self.assertNotEqual(before,self.active())
        p.unlink()
        p.symlink_to(self.rt/"not-the-socket")
        with self.assertRaisesRegex(g.Blocked,"WAYLAND_SOCKET"):self.active()
    def test_requires_two_identical_samples(self):
        b=self.active()
        pa=[]
        rows=iter([b,None,b,b])
        self.assertEqual(g.wait_for_peer(self.uid,lambda _:next(rows),lambda:0,pa.append),b)
        self.assertEqual(pa,[2,2,2])
    def test_exclusive_marker_mode_and_no_links(self):
        p=self.root/"guest-ready"
        g.exclusive(p,g.legacy(N,B,self.uid))
        self.assertEqual(g.restricted_read(p,256,self.uid,0o644),g.legacy(N,B,self.uid))
        with self.assertRaises(FileExistsError):g.exclusive(p,b"bad")
        (self.root/"hardlink").hardlink_to(p)
        with self.assertRaisesRegex(g.Blocked,"PINNED_FILE"):g.restricted_read(p,256,self.uid)
        self.assertTrue(g.restricted_read(p,256,self.uid,single_link=False))
    def test_launch_refuses_before_cgroup_or_input(self):
        with patch.object(g,"cgroup",side_effect=AssertionError):
            with self.assertRaisesRegex(g.Blocked,"TEST_ONLY"):g.launch([],b"ignore")
    def test_strict_property_rows(self):
        for s in ("User=1000\nUser=1000","Bogus=1000\nName=duskkiosk","User=1000\nName"):
            with self.subTest(s=s),self.assertRaises(g.Blocked):g.properties(s,("User","Name"))

if __name__=="__main__":
    unittest.main()


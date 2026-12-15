"""Offline stock-picker integration tests; no VM or image artifact."""
from contextlib import redirect_stdout,redirect_stderr
import hashlib
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from types import ModuleType
import unittest
from unittest.mock import patch
import glyph_overlay as g

H=b"P6\n800 540\n255\n"
N=800*540*3
BLANK=H+b"\0"*N
def painted(i):
    return H+((bytes(range(i,255))+bytes(range(i)))*(N//255+1))[:N]
FRAMES=tuple(painted(i) for i in range(4))
SHA="b"*64
SVG=Path("ai-linux-os.svg").read_bytes()


def plasma_fixture(rows,root_life,case):
    p=ModuleType("private_plasma_test")
    p.__file__=str(Path("plasma.py").resolve())
    exec(compile(Path(p.__file__).read_bytes(),"<test pinned helper>","exec"),vars(p))
    p.base.digest=lambda disk: SHA
    def verify(disk,output=None):
        assert output is None
        with TemporaryDirectory() as work:
            work=Path(work)
            root_life.append(work)
            for i, val in enumerate(rows,1):
                f=work/f"desktop-{i}.ppm"
                if val is not None:
                    f.write_bytes(val)
                    f.chmod(0o600)
            frame=p.pick_frame(work)
            width,height,h=p.frame_check(frame)
            if case=="base_changed":
                p.base.digest=lambda disk:"f"*64
            if case=="stock_failure":
                raise p.Failure("PRIVATE")
            if case=="stderr":
                print("PRIVATE",file=g.sys.stderr)
            if case=="bad_receipt":
                print("PRIVATE "+SHA)
            if case=="overflow":
                print("x"*1025)
            for marker in g.LABELS:
                print(marker)
            print(f"PASS QMP_FRAME {width}x{height} SHA256 {h}")
    p.verify=verify
    return p


class Seam(unittest.TestCase):
    def run_case(self,rows=FRAMES,case="",result=True,summarizer=None,want=True,compared=True,sample=None):
        seen,root_life,paired=[],[],[]
        p=plasma_fixture(rows,root_life,case)
        functions=(p.pick_frame,p.peripheral_detail,p.frame_check)
        def summarize(svg,frame):
            self.assertEqual(hashlib.sha256(svg).hexdigest(),g.SVG)
            seen.append(frame[len(H)])
            delta=frame[len(H)]
            return (800,540,delta,5,delta+12,25) if summarizer is None else summarizer(delta)
        def compare(a,b):
            paired.append((a[2],b[2]))
            if result=="chatter":
                print("PRIVATE")
                return True
            if result=="exception":
                raise RuntimeError("PRIVATE")
            if result=="systemexit":
                raise SystemExit("PRIVATE")
            return result
        o,e=StringIO(),StringIO()
        with redirect_stdout(o),redirect_stderr(e):
            if want is None:
                with self.assertRaises((g.Closed,p.Failure)):
                    g.verify(p,summarize,compare,SVG,Path("not-a-real-vm"),SHA)
            else:
                self.assertIs(g.verify(p,summarize,compare,SVG,Path("not-a-real-vm"),SHA),want)
        self.assertEqual(o.getvalue()+e.getvalue(),"")
        self.assertEqual((p.pick_frame,p.peripheral_detail,p.frame_check),functions)
        self.assertEqual(bool(paired),compared)
        if sample is not None:
            self.assertEqual(paired,[sample])
        self.assertTrue(all(not q.exists() for q in root_life))
        return seen

    def test_final_pair_no_other_pair_and_static_pixels_allowed(self):
        self.run_case(sample=(2,3))
        self.run_case(rows=(BLANK,*FRAMES[:3]),sample=(1,2))
        self.run_case(rows=(BLANK,*((FRAMES[0],)*3)),sample=(0,0))
        self.run_case(rows=(*FRAMES[:3],BLANK),sample=(1,2))

    def test_nonadjacent_and_single_never_compare(self):
        self.run_case(rows=(FRAMES[0],BLANK,BLANK,FRAMES[1]),want=False,compared=False)
        self.run_case(rows=(BLANK,BLANK,BLANK,FRAMES[1]),want=False,compared=False)

    def test_stock_missing_or_malformed_candidate_aborts(self):
        self.run_case(rows=(None,*FRAMES[:3]),want=None,compared=False)
        self.run_case(rows=(b"",*FRAMES[:3]),want=None,compared=False)
        self.run_case(rows=(BLANK,)*4,want=None,compared=False)

    def test_bad_result_or_any_output_fail_closed_no_older_fallback(self):
        for invalid in (False,"chatter","exception","systemexit",1,object()):
            self.run_case(result=invalid,want=False,sample=(2,3))
        for bad_summary in (None,(800,540,2,2,9999,4),bytearray(b"PRIVATE"),
                            (800,540,True,2,3,4),[800,540,0,0,24,24]):
            self.run_case(summarizer=lambda d:(800,540,0,0,24,24) if d!=3 else bad_summary,
                          want=False,compared=False)

    def test_good_glyph_does_not_override_stock_failure(self):
        for cause in ("base_changed","stock_failure","stderr","bad_receipt","overflow"):
            self.run_case(case=cause,want=None,sample=(2,3))

    def test_higher_resolution_still_stock_checked_but_no_glyph_processing(self):
        b=bytes(range(256))
        n=1921*720*3
        frame=b"P6\n1921 720\n255\n"+(b*(n//256+1))[:n]
        self.assertEqual(self.run_case(rows=(frame,)*4,want=False,compared=False),[])

    def test_unreviewed_comparator_cannot_stage(self):
        with patch.object(g,"COMPARATOR",None),self.assertRaises(g.Closed):
            g.prepare()

    def test_reviewed_detector_composes_with_stock_selection(self):
        from pathlib import Path
        import runpy
        fixtures=runpy.run_path(str(Path("test_dock_graphic.py").resolve()))
        def candidate(x):
            picture=bytearray(fixtures["icon"](36,x=x))
            for y in range(540):
                for n in (*range(16,56),*range(744,784)):
                    start=len(H)+3*(y*800+n)
                    picture[start:start+3]=bytes(((n+y)%201,(n-y)%211,(n*2+y)%203))
            return bytes(picture)
        earlier,later=candidate(383),candidate(384)
        _,summarize,agree,svg=g.prepare()
        self.assertTrue(agree(summarize(svg,earlier),summarize(svg,later)))
        p=plasma_fixture((earlier,earlier,earlier,later),[],"")
        self.assertIs(g.verify(p,summarize,agree,svg,Path("not-a-real-vm"),SHA),True)
        p=plasma_fixture((earlier,earlier,earlier,candidate(390)),[],"")
        self.assertIs(g.verify(p,summarize,agree,svg,Path("not-a-real-vm"),SHA),False)

    def test_cli_emits_two_exact_lines_only_after_stock_pass(self):
        with (patch.object(g.os,"getuid",return_value=1000),
              patch.object(g.os,"geteuid",return_value=1000),
              patch.object(g.shutil,"disk_usage",return_value=type("Space",(),{"free":9*1024**3})()),
              patch.object(g,"prepare",return_value=()),
              patch.object(g,"stage",return_value=Path("synthetic")),
              patch.object(g.os,"umask"),patch.object(g,"verify") as verifier):
            for v in (True,False):
                verifier.return_value=v
                out,err=StringIO(),StringIO()
                with redirect_stdout(out),redirect_stderr(err):
                    self.assertIsNone(g.main(["--test-only","synthetic",SHA]))
                expected=("PASS DUSK_GRAPHITE_STOCK_READY\n"+
                          ("PASS DUSK_DOCK_GLYPH_RENDERED\n" if v else "BLOCKED DUSK_DOCK_GLYPH_NO_MATCH\n"))
                self.assertEqual(out.getvalue(),expected)
                self.assertFalse(err.getvalue())
            verifier.side_effect=g.Closed()
            out=StringIO()
            with redirect_stdout(out),self.assertRaises(g.Closed):
                g.main(["--test-only","synthetic",SHA])
            self.assertFalse(out.getvalue())


if __name__=="__main__": unittest.main()


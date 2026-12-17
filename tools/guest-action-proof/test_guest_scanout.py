import unittest
from dusk_tab_ui import draw
from guest_scanout import classify,transitioned

W,H=800,540


def composite(items):
    raw=bytearray(b"\x24\x28\x32"*(W*H))
    for x,y,state in items:
        surface=draw(state)
        for row in range(128):
            src=memoryview(surface)[row*1440:(row+1)*1440]
            rgb=bytearray(1080)
            rgb[0::3]=src[2::4]
            rgb[1::3]=src[1::4]
            rgb[2::3]=src[0::4]
            offset=(y+row)*W*3+x*3
            raw[offset:offset+1080]=rgb
    return b"P6\n800 540\n255\n"+raw


class Scanout(unittest.TestCase):
    def test_real_fixture_bytes_and_fresh_transition(self):
        a=classify(composite([(220,150,0)]))
        b=classify(composite([(220,150,1)]))
        self.assertEqual((a.left,a.top,a.state),(220,150,"READY"))
        self.assertTrue(transitioned(a,b))
        self.assertFalse(transitioned(a,a))
        self.assertFalse(transitioned(b,a))

    def test_duplicate_and_wrong_position_are_distinct(self):
        self.assertIsNone(classify(composite([(15,30,0),(400,260,0)])))
        a=classify(composite([(220,150,0)]))
        b=classify(composite([(221,150,1)]))
        self.assertFalse(transitioned(a,b))

    def test_malformed_or_without_fixture(self):
        normal=composite([(220,150,0)])
        for frame in (normal[:-1],normal+b'X',composite([]),normal.replace(b"255\n",b"256\n",1)):
            with self.subTest(length=len(frame)):
                self.assertIsNone(classify(frame))

    def test_amer_anchor_without_two_state_ui_never_qualifies(self):
        blob=composite([]).replace(b"\x24\x28\x32"*13,b"\xff\xbb\x61"*13,1)
        self.assertIsNone(classify(blob))

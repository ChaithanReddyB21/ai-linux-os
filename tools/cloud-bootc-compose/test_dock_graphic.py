"""In-memory P6 tests; no screenshot creation, viewing, export or upload."""
from functools import lru_cache
from math import hypot
import os
import re
import tarfile
import unittest
from xml.etree import ElementTree

import glyph_detector as d

# Exact installed LF fixture. Independently compare to the existing package
# layer if supplied. No archive is created by these tests.
SVG = b'''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 36 36" fill="none">
  <rect width="36" height="36" rx="10" fill="#4356BA"/>
  <path d="M5 13h5l5 14h-5ZM12 9h5l6 18h-5Z" fill="#fff"/>
  <path d="M24 9h6l-5 14-3-8Z" fill="#FFD293"/>
</svg>
'''
W, H = 800, 540
NEUTRAL = (34, 36, 45)


def svg_color(value):
    s = value[1:]
    if len(s) == 3:
        s = ''.join(c*2 for c in s)
    return tuple(bytes.fromhex(s))


def polygons(path):
    """Simple independent fixture renderer, only for the pinned SVG grammar."""
    tokens = iter(re.findall(r'[MhlZ]|-?\d+', path))
    output = []
    shape = []
    point = None
    for k in tokens:
        if k == 'M':
            assert not shape
            point = int(next(tokens)), int(next(tokens))
            shape.append(point)
        elif k == 'h':
            point = point[0]+int(next(tokens)), point[1]
            shape.append(point)
        elif k == 'Z':
            output.append(tuple(shape))
            shape = []
        else:
            x = int(next(tokens)) if k == 'l' else int(k)
            point = point[0]+x, point[1]+int(next(tokens))
            shape.append(point)
    assert not shape
    return output


def paint_inside(x, y, points):
    # Even-odd crossing test (independent of detector's handpicked landmarks).
    inside = False
    last = points[-1]
    for cur in points:
        if (last[1] > y) != (cur[1] > y):
            at_y = last[0] + (cur[0]-last[0])*(y-last[1])/(cur[1]-last[1])
            if x < at_y:
                inside = not inside
        last = cur
    return inside


def load_svg(svg):
    root = ElementTree.fromstring(svg)
    assert root.get('viewBox') == '0 0 36 36'
    rect, *groups = root
    assert rect.get('width') == rect.get('height') == '36'
    radius = int(rect.get('rx'))
    return radius, svg_color(rect.get('fill')), tuple(
        (svg_color(node.get('fill')), points)
        for node in groups for points in polygons(node.get('d')))


@lru_cache(maxsize=32)
def badge(size, mode, shades, bg, supersample):
    radius, blue, strokes = load_svg(SVG)

    def raster_point(x, y):
        dx = x - min(max(x, radius), 36-radius)
        dy = y - min(max(y, radius), 36-radius)
        if hypot(dx,dy) >= radius:
            return bg
        color = blue
        for index, (ink, points) in enumerate(strokes):
            if mode in ('plain', 'generic') or (mode == 'no_gold' and index == 2) \
                    or (mode == 'one_white' and index == 0):
                continue
            if mode == 'shift_gold' and index == 2:
                points = tuple((u-9,v) for u,v in points)
            if paint_inside(x,y,points):
                color = ink
        if mode == 'generic' and (9 < x < 25 and 10 < y < 24):
            color = (235,238,239)
        return tuple(min(255, max(0, v+d)) for v,d in zip(color,shades))

    rows = []
    offsets = ((.25,.25),(.25,.75),(.75,.25),(.75,.75)) if supersample else ((.5,.5),)
    for y in range(size):
        row = bytearray()
        for x in range(size):
            points = [raster_point((x+u)*36/size,(y+v)*36/size) for u,v in offsets]
            row.extend(round(sum(p[k] for p in points)/len(points)) for k in range(3))
        rows.append(bytes(row))
    return tuple(rows)


def frame(*items, w=W, h=H, bg=NEUTRAL, shades=(0,0,0), multisample=True):
    pix = bytearray(bytes(bg)*(w*h))
    for x,y,size,mode in items:
        assert 0 <= x <= w-size and 0 <= y <= h-size
        for i, row in enumerate(badge(size,mode,shades,bg,multisample)):
            p = 3*((y+i)*w+x)
            pix[p:p+len(row)] = row
    return f'P6\n{w} {h}\n255\n'.encode()+pix


def icon(n, *, x=383, y=None, **kw):
    return frame((x,H-11-n if y is None else y,n,'good'),**kw)


class DockGraphic(unittest.TestCase):
    def test_exact_installed_svg_bytes(self):
        self.assertTrue(d.validate_svg(SVG))
        self.assertFalse(d.validate_svg(SVG.replace(b'\n',b'\r\n')))
        self.assertFalse(d.validate_svg(SVG.replace(b'#4356BA',b'#4356BB')))
        self.assertFalse(d.validate_svg(bytearray(SVG)))
        path = os.environ.get('DUSK_APP_LAYER')
        if path:
            with tarfile.open(path, mode='r:') as tar:
                member = tar.extractfile('usr/share/icons/hicolor/scalable/apps/ai-linux-os.svg')
                self.assertIsNotNone(member)
                actual = member.read(1025)
                self.assertEqual(actual, SVG)
                self.assertTrue(d.validate_svg(actual))

    def test_streaming_summary_agreement_and_no_pixel_retention(self):
        earlier=d.summarize(SVG,icon(36))
        later=d.summarize(SVG,icon(36,x=384))
        self.assertIs(type(earlier),tuple)
        self.assertEqual(earlier[:2],(W,H))
        self.assertTrue(all(type(v) is int for v in earlier))
        self.assertEqual(len(earlier),6)
        self.assertTrue(d.agree(earlier,later))
        self.assertFalse(d.agree(earlier,d.summarize(SVG,icon(36,x=390))))
        self.assertFalse(d.agree(earlier,None))
        self.assertFalse(d.agree(earlier,list(later)))
        self.assertFalse(d.agree(earlier,(*later[:5],True)))
        self.assertFalse(d.agree(earlier,(*later[:5],H-1)))
        self.assertIsNone(d.summarize(SVG,b'P6\n'))

    def test_bounded_roi_for_large_scale_one_viewport(self):
        w,h=4096,1200
        left, top, width, height=d._roi(w,h)
        self.assertEqual((left,top,width,height),(1280,1008,1536,192))
        inside=frame((2030,1130,36,'good'),w=w,h=h)
        self.assertTrue(d.agree(d.summarize(SVG,inside),d.summarize(SVG,inside)))
        for x,y in ((1240,1130),(2030,978),(2800,1130)):
            with self.subTest(x=x,y=y):
                self.assertIsNone(d.summarize(SVG,frame((x,y,36,'good'),w=w,h=h)))

    def test_eligible_badge_at_supported_scales(self):
        for n in (24,28,32,36,44,50,56,64):
            with self.subTest(size=n):
                self.assertTrue(d.validate_pair(SVG,icon(n),icon(n,x=384)))

    def test_moderate_tint_and_separate_frame_content(self):
        a=icon(36)
        b=icon(36,bg=(47,43,54),shades=(10,-8,3))
        self.assertTrue(d.validate_pair(SVG,a,b))

    def test_byte_identical_independent_captures_may_pass(self):
        a=icon(32)
        self.assertTrue(d.validate_pair(SVG,a,a))

    def test_blank_or_badge_disappears(self):
        good=icon(36)
        self.assertFalse(d.validate_pair(SVG,frame(),frame()))
        self.assertFalse(d.validate_pair(SVG,good,frame()))
        self.assertFalse(d.validate_pair(SVG,frame(),good))

    def test_mismatching_or_missing_glyphs(self):
        first=icon(36)
        for mode in ('plain','no_gold','one_white','shift_gold','generic'):
            with self.subTest(mode=mode):
                self.assertFalse(d.validate_pair(SVG,first,frame((383,H-47,36,mode))))

    def test_position_and_scale_must_remain_stable(self):
        self.assertFalse(d.validate_pair(SVG,icon(36),icon(36,x=387)))
        self.assertFalse(d.validate_pair(SVG,icon(36),icon(40)))
        self.assertFalse(d.validate_pair(SVG,icon(36),icon(36,y=H-52)))

    def test_outside_or_touching_roi(self):
        for second in (icon(36,y=345),icon(36,x=18),icon(36,x=W//5),
                       icon(36,y=H-36),icon(36,y=H*82//100)):
            self.assertFalse(d.validate_pair(SVG,icon(36),second))

    def test_badge_outside_expected_size(self):
        self.assertFalse(d.validate_pair(SVG,icon(23),icon(23)))
        self.assertFalse(d.validate_pair(SVG,icon(65),icon(65)))

    def test_ambiguous_duplicate_candidates(self):
        duplicate=frame((383,H-47,36,'good'),(425,H-47,36,'good'))
        self.assertFalse(d.validate_pair(SVG,icon(36),duplicate))
        self.assertFalse(d.validate_pair(SVG,duplicate,icon(36)))

    def test_plain_blue_aborts_safely(self):
        blue=frame(bg=(67,86,186))
        self.assertFalse(d.validate_pair(SVG,blue,blue))

    def test_malformed_frames_and_resolution_change(self):
        good=icon(36)
        for bad in (b'',good[:-1],good+b'x',good.replace(b'P6\n',b'P3\n',1),
                    good.replace(b'\n255\n',b'\n256\n',1),b'P6\n4097 540\n255\n',
                    good.replace(b'800 540',b'0800 540',1),bytearray(good),
                    frame((383,H-47,36,'good'),w=W+8)):
            self.assertFalse(d.validate_pair(SVG,good,bad))
        self.assertFalse(d.validate_pair(b'',good,good))


if __name__ == '__main__':
    unittest.main()

